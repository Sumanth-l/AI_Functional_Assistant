"""Provider adapters for local Ollama and OpenAI-compatible embeddings."""
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
import math
import random
import re
import threading
import time
from email.utils import parsedate_to_datetime

import requests
from flask import current_app
from sqlalchemy import delete, insert, select

from ..extensions import db
from ..models import EmbeddingRequestEvent


class ModelProviderError(RuntimeError):
    def __init__(self, message, *, rate_limited=False, quota_scope="unknown", retry_after=None, permanent=False):
        super().__init__(message)
        self.rate_limited = rate_limited
        self.quota_scope = quota_scope
        self.retry_after = retry_after
        self.permanent = permanent


TRANSIENT_HTTP_STATUSES = {408, 429, 500, 502, 503, 504}
_TOKEN_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*|\d+|[^\w\s]", re.UNICODE)
_REQUEST_SEMAPHORES = {}
_SEMAPHORE_LOCK = threading.Lock()
_LOCAL_REQUEST_LOCK = threading.Lock()
_ADVISORY_LOCK_KEY = 174263851
_OLLAMA_STATUS_CACHE = {}
_OLLAMA_STATUS_CACHE_LOCK = threading.Lock()


def estimate_embedding_tokens(text):
    """Rough local token estimate; avoids extra quota-consuming token-count calls."""
    value = str(text or "")
    lexical = len(_TOKEN_PATTERN.findall(value))
    byte_bound = math.ceil(len(value.encode("utf-8")) / 3)
    return max(1, lexical, byte_bound)


def embedding_input_limit():
    return max(1, int(current_app.config.get("RAG_EMBEDDING_MAX_INPUT_TOKENS", 1800)))


def embedding_batch_ranges(texts, *, max_items=None, max_tokens=None, max_input_tokens=None):
    """Return stable slices bounded by per-input, item-count, and batch-token limits."""
    if max_items is None:
        if current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama":
            max_items = int(current_app.config.get("OLLAMA_EMBEDDING_BATCH_SIZE", 4))
        else:
            max_items = int(current_app.config.get("RAG_EMBEDDING_BATCH_SIZE", 16))
    max_tokens = max_tokens or int(current_app.config.get("RAG_EMBEDDING_MAX_BATCH_TOKENS", 12000))
    max_input_tokens = min(max_input_tokens or embedding_input_limit(), embedding_input_limit())
    inputs_per_minute = max(0, int(current_app.config.get("RAG_EMBEDDING_INPUTS_PER_MINUTE", 0)))
    tokens_per_minute = max(0, int(current_app.config.get("RAG_EMBEDDING_TOKENS_PER_MINUTE", 0)))
    max_items = min(max_items, 100)
    if inputs_per_minute:
        max_items = min(max_items, inputs_per_minute)
    if tokens_per_minute:
        max_tokens = min(max_tokens, tokens_per_minute)
    if max_items < 1 or max_tokens < 1:
        raise ModelProviderError("Embedding batch size and token limits must be positive.", permanent=True)
    ranges, start, total = [], 0, 0
    for index, text in enumerate(texts):
        amount = estimate_embedding_tokens(text)
        if amount > max_input_tokens:
            raise ModelProviderError(
                f"An embedding input exceeds the safe {max_input_tokens}-token limit; the source chunk must be split before indexing.",
                permanent=True,
            )
        if amount > max_tokens:
            raise ModelProviderError("One embedding input exceeds the configured batch-token budget.", permanent=True)
        if index > start and (index - start >= max_items or total + amount > max_tokens):
            ranges.append((start, index))
            start, total = index, 0
        total += amount
    if start < len(texts):
        ranges.append((start, len(texts)))
    return ranges


def embedding_request_timeout_seconds():
    if current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama":
        return max(1, int(current_app.config.get("OLLAMA_EMBEDDING_TIMEOUT_SECONDS", 60)))
    return max(1, int(current_app.config.get("RAG_EMBEDDING_TIMEOUT_SECONDS", 90)))


def embedding_request_max_retries():
    if current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama":
        return max(0, int(current_app.config.get("OLLAMA_EMBEDDING_MAX_RETRIES", 1)))
    return max(0, int(current_app.config.get("RAG_EMBEDDING_MAX_RETRIES", 3)))


def embedding_worker_lease_seconds():
    """Cover the full provider timeout and retry/backoff window before lease reclaim."""
    retries = embedding_request_max_retries()
    timeout = embedding_request_timeout_seconds()
    base = max(0.1, float(current_app.config.get("RAG_EMBEDDING_RETRY_BASE_SECONDS", 2)))
    cap = max(base, float(current_app.config.get("RAG_EMBEDDING_RETRY_MAX_SECONDS", 60)))
    retry_wait = sum(min(cap, base * (2 ** attempt)) for attempt in range(retries))
    return max(120, int(timeout * (retries + 1) + retry_wait + 30))


@contextmanager
def _request_slot(item_count, token_count):
    """Serialize provider calls across PostgreSQL-backed workers and apply optional local quotas."""
    concurrency = max(1, min(8, int(current_app.config.get("RAG_EMBEDDING_MAX_CONCURRENT_REQUESTS", 1))))
    with _SEMAPHORE_LOCK:
        semaphore = _REQUEST_SEMAPHORES.setdefault(concurrency, threading.BoundedSemaphore(concurrency))
    lock_wait = max(1, int(current_app.config.get("RAG_EMBEDDING_LOCK_WAIT_SECONDS", 30)))
    if not semaphore.acquire(timeout=lock_wait):
        raise ModelProviderError("Another local embedding request is still running. The build can be resumed after it finishes.",
            rate_limited=True, quota_scope="local_worker_busy", retry_after=lock_wait)
    connection = None
    locked = False
    local_locked = False
    try:
        connection = db.engine.connect()
        if db.engine.dialect.name == "postgresql":
            deadline = time.monotonic() + lock_wait
            while True:
                acquired = connection.exec_driver_sql(
                    "SELECT pg_try_advisory_xact_lock(%s)", (_ADVISORY_LOCK_KEY,)
                ).scalar()
                if acquired:
                    locked = True
                    break
                if time.monotonic() >= deadline:
                    raise ModelProviderError(
                        "Another embedding worker still holds the database request lock. The index was paused safely; retry after that request releases it.",
                        rate_limited=True, quota_scope="database_worker_busy", retry_after=lock_wait,
                    )
                time.sleep(min(0.25, max(0.01, deadline - time.monotonic())))
        else:
            if not _LOCAL_REQUEST_LOCK.acquire(timeout=lock_wait):
                raise ModelProviderError("Another local embedding request is still running. The build can be resumed after it finishes.",
                    rate_limited=True, quota_scope="local_worker_busy", retry_after=lock_wait)
            local_locked = True

        min_interval = max(0.0, float(current_app.config.get("RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS", 0.25)))
        requests_per_minute = max(0, int(current_app.config.get("RAG_EMBEDDING_INPUTS_PER_MINUTE", 0)))
        tokens_per_minute = max(0, int(current_app.config.get("RAG_EMBEDDING_TOKENS_PER_MINUTE", 0)))
        wait_seconds = min_interval
        if requests_per_minute:
            if item_count > requests_per_minute:
                raise ModelProviderError("Configured embedding batch size exceeds RAG_EMBEDDING_INPUTS_PER_MINUTE.", permanent=True)
            wait_seconds = max(wait_seconds, 60.0 * item_count / requests_per_minute)
        if tokens_per_minute:
            if token_count > tokens_per_minute:
                raise ModelProviderError("Configured embedding batch token count exceeds RAG_EMBEDDING_TOKENS_PER_MINUTE.", permanent=True)
            wait_seconds = max(wait_seconds, 60.0 * token_count / tokens_per_minute)
        if wait_seconds:
            time.sleep(wait_seconds)

        if requests_per_minute or tokens_per_minute:
            now = datetime.now(timezone.utc)
            window_start = now - timedelta(seconds=60)
            event_table = EmbeddingRequestEvent.__table__
            base_query = select(event_table.c.created_at, event_table.c.item_count,
                event_table.c.token_count).where(
                event_table.c.provider == current_app.config.get("RAG_EMBEDDING_PROVIDER", "unknown"),
                event_table.c.model == current_app.config.get("RAG_EMBEDDING_MODEL", "unknown"),
                event_table.c.created_at >= window_start,
            ).order_by(event_table.c.created_at)
            while True:
                events = connection.execute(base_query).all()
                requests_used = sum(event.item_count for event in events)
                tokens_used = sum(event.token_count for event in events)
                request_over = bool(requests_per_minute and requests_used + item_count > requests_per_minute)
                token_over = bool(tokens_per_minute and tokens_used + token_count > tokens_per_minute)
                if not request_over and not token_over:
                    connection.execute(insert(event_table).values(
                        provider=current_app.config.get("RAG_EMBEDDING_PROVIDER", "unknown"),
                        model=current_app.config.get("RAG_EMBEDDING_MODEL", "unknown"),
                        item_count=item_count, token_count=token_count, created_at=now,
                    ))
                    connection.execute(delete(event_table).where(
                        event_table.c.created_at < now - timedelta(days=1)))
                    connection.commit()
                    break
                if not events:
                    raise ModelProviderError("The configured embedding quota is lower than one batch.", permanent=True)
                oldest = events[0].created_at
                if oldest.tzinfo is None:
                    oldest = oldest.replace(tzinfo=timezone.utc)
                time.sleep(max(0.1, min(60.0, (oldest + timedelta(seconds=60) - now).total_seconds())))
                now = datetime.now(timezone.utc)
                window_start = now - timedelta(seconds=60)
                base_query = select(event_table.c.created_at, event_table.c.item_count,
                    event_table.c.token_count).where(
                    event_table.c.provider == current_app.config.get("RAG_EMBEDDING_PROVIDER", "unknown"),
                    event_table.c.model == current_app.config.get("RAG_EMBEDDING_MODEL", "unknown"),
                    event_table.c.created_at >= window_start,
                ).order_by(event_table.c.created_at)
        yield
    finally:
        try:
            if connection is not None:
                # The transaction-scoped advisory lock is released by commit/rollback
                # before the connection returns to a transaction-pooled Neon backend.
                if locked:
                    connection.commit()
                connection.close()
        finally:
            if local_locked:
                _LOCAL_REQUEST_LOCK.release()
            semaphore.release()


def embedding_is_configured():
    provider = current_app.config.get("RAG_EMBEDDING_PROVIDER", "openai_compatible")
    if provider == "ollama":
        return bool(current_app.config.get("OLLAMA_BASE_URL") and current_app.config.get("RAG_EMBEDDING_MODEL"))
    if provider == "cloudflare":
        return bool(current_app.config.get("CLOUDFLARE_ACCOUNT_ID")
            and current_app.config.get("CLOUDFLARE_API_TOKEN")
            and current_app.config.get("RAG_EMBEDDING_MODEL") == "@cf/qwen/qwen3-embedding-0.6b"
            and int(current_app.config.get("RAG_EMBEDDING_DIMENSIONS", 0)) == 1024)
    if provider == "openai_compatible":
        return bool(current_app.config.get("RAG_EMBEDDING_BASE_URL"))
    return False


def ollama_connection_status(force_refresh=False):
    """Check Ollama and the configured embedding model without returning credentials."""
    base_url = current_app.config.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    model = current_app.config.get("RAG_EMBEDDING_MODEL", "")
    answer_model = current_app.config.get("OLLAMA_CHAT_MODEL", "qwen3:4b")
    cache_key = (base_url, model, answer_model)
    now = time.monotonic()
    with _OLLAMA_STATUS_CACHE_LOCK:
        cached = _OLLAMA_STATUS_CACHE.get(cache_key)
        if not force_refresh and cached and now - cached[0] < 5:
            return dict(cached[1])
    result = {"connected": False, "model_available": False, "answer_model_available": False,
              "model": model, "answer_model": answer_model,
              "message": "Ollama is unavailable at the configured local endpoint."}
    timeout = min(5, max(1, int(current_app.config.get("RAG_EMBEDDING_TIMEOUT_SECONDS", 5))))
    try:
        response = requests.get(f"{base_url}/api/tags", timeout=timeout)
        if response.status_code >= 500:
            result["message"] = "Ollama returned a server error while checking local models."
        elif not response.ok:
            result["message"] = f"Ollama model status check failed (HTTP {response.status_code})."
        else:
            data = response.json()
            names = {item.get("name") or item.get("model") for item in data.get("models", [])
                     if isinstance(item, dict)}
            result["connected"] = True
            result["model_available"] = model in names
            result["answer_model_available"] = answer_model in names
            missing = [name for name, available in ((model, result["model_available"]),
                (answer_model, result["answer_model_available"])) if not available]
            result["message"] = (None if not missing else
                "Ollama is running, but required model(s) are not installed: " + ", ".join(missing) +
                ". Run " + "; ".join(f"`ollama pull {name}`" for name in missing) + " on the Ollama host.")
    except requests.Timeout:
        result["message"] = "Ollama did not respond before the connection check timed out."
    except requests.RequestException:
        result["message"] = "Ollama could not be reached. Start Ollama and confirm OLLAMA_BASE_URL."
    except (ValueError, TypeError, AttributeError):
        result["message"] = "Ollama returned an invalid model list."
    with _OLLAMA_STATUS_CACHE_LOCK:
        _OLLAMA_STATUS_CACHE[cache_key] = (time.monotonic(), dict(result))
    return result


def _compatible_headers():
    headers = {"Content-Type": "application/json"}
    api_key = current_app.config.get("RAG_EMBEDDING_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _compatible_input(text, input_type):
    return text


def _retry_delay(response, attempt):
    cap = max(0.1, float(current_app.config.get("RAG_EMBEDDING_RETRY_MAX_SECONDS", 60)))
    retry_after = response.headers.get("Retry-After") if response is not None else None
    if retry_after:
        try:
            return min(3600.0, max(0.0, float(retry_after)))
        except ValueError:
            try:
                parsed = parsedate_to_datetime(retry_after)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return min(3600.0, max(0.0, (parsed - datetime.now(timezone.utc)).total_seconds()))
            except (TypeError, ValueError, OverflowError):
                pass

    if response is not None:
        try:
            payload = response.json()
            details = payload.get("error", {}).get("details", [])
            for detail in details:
                retry_delay = detail.get("retryDelay") if isinstance(detail, dict) else None
                if retry_delay:
                    match = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)s\s*", retry_delay)
                    if match:
                        return min(3600.0, max(0.0, float(match.group(1))))
            message = payload.get("error", {}).get("message", "")
            match = re.search(r"retry(?:ing)? in\s+([0-9]+(?:\.[0-9]+)?)s", message, re.IGNORECASE)
            if match:
                return min(3600.0, max(0.0, float(match.group(1))))
        except (ValueError, TypeError, AttributeError):
            pass

    base = max(0.1, float(current_app.config.get("RAG_EMBEDDING_RETRY_BASE_SECONDS", 2)))
    upper = min(cap, base * (2 ** attempt))
    return random.uniform(upper * 0.5, upper)


def _http_error_message(status, provider):
    if status == 400:
        return f"{provider} rejected the embedding request (HTTP 400). Check the model, task type, dimensions, and input size."
    if status == 401:
        return f"{provider} rejected the configured API credentials (HTTP 401). Check the backend environment configuration."
    if status == 403:
        return f"{provider} denied the embedding request (HTTP 403). Check project access and model availability."
    if status == 404:
        return f"{provider} could not find the requested endpoint or model (HTTP 404)."
    return f"{provider} embedding request failed (HTTP {status})."


def _post_json(url, headers, body, *, item_count=1, token_count=1, on_retry=None,
        timeout_override=None, retries_override=None):
    retries = embedding_request_max_retries() if retries_override is None else max(0, int(retries_override))
    timeout = embedding_request_timeout_seconds() if timeout_override is None else max(1, int(timeout_override))
    provider_name = {
        "ollama": "Ollama",
        "cloudflare": "Cloudflare Workers AI",
    }.get(current_app.config.get("RAG_EMBEDDING_PROVIDER"), "Embedding provider")
    for attempt in range(retries + 1):
        response = None
        request_started = time.monotonic()
        try:
            with _request_slot(item_count, token_count):
                response = requests.post(url, headers=headers, json=body, timeout=timeout)
                current_app.logger.info(
                    "Embedding request completed provider=%s model=%s items=%s attempt=%s status=%s elapsed_seconds=%.2f",
                    provider_name, current_app.config.get("RAG_EMBEDDING_MODEL", "configured"),
                    item_count, attempt + 1, response.status_code, time.monotonic() - request_started,
                )
                # Keep the shared PostgreSQL advisory lock during a 429 cooldown
                # so another worker cannot immediately send another request.
                if response.status_code == 429:
                    delay = _retry_delay(response, attempt)
                    current_app.logger.warning(
                        "Embedding provider rate limit provider=%s attempt=%s/%s wait_seconds=%.1f",
                        provider_name, attempt + 1, retries + 1, delay,
                    )
                    if attempt < retries:
                        if on_retry:
                            on_retry("provider_busy", delay, attempt + 1, retries)
                        time.sleep(delay)
                        continue
                    raise ModelProviderError(
                        f"{provider_name} is still rate-limiting embedding requests after {retries} retries. Indexing is paused; check the provider quota and retry after its cooldown.",
                        rate_limited=True, quota_scope="provider_busy", retry_after=delay,
                    )
            if response.status_code in TRANSIENT_HTTP_STATUSES:
                delay = _retry_delay(response, attempt)
                if attempt < retries:
                    time.sleep(delay)
                    continue
                raise ModelProviderError(_http_error_message(response.status_code, provider_name), permanent=True)
            if response.status_code == 404 and current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama":
                try:
                    error_text = str(response.json().get("error", "")).lower()
                except (ValueError, AttributeError):
                    error_text = ""
                if "model" in error_text and ("not found" in error_text or "pull" in error_text):
                    model = current_app.config.get("RAG_EMBEDDING_MODEL", "configured embedding model")
                    raise ModelProviderError(
                        f"Ollama embedding model {model} is not installed. Run `ollama pull {model}` on the Ollama host.",
                        permanent=True,
                    )
            response.raise_for_status()
            try:
                return response.json()
            except ValueError as exc:
                raise ModelProviderError("The embedding provider returned invalid JSON.") from exc
        except ModelProviderError:
            raise
        except requests.Timeout as exc:
            current_app.logger.warning(
                "Embedding request timed out provider=%s model=%s items=%s attempt=%s/%s timeout_seconds=%s",
                provider_name, current_app.config.get("RAG_EMBEDDING_MODEL", "configured"),
                item_count, attempt + 1, retries + 1, timeout,
            )
            if attempt < retries:
                time.sleep(_retry_delay(None, attempt))
                continue
            raise ModelProviderError(f"{provider_name} timed out after configured retries.") from exc
        except requests.RequestException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            failure_kind = ("proxy" if isinstance(exc, requests.exceptions.ProxyError) else
                "connect_timeout" if isinstance(exc, requests.exceptions.ConnectTimeout) else
                "connection" if isinstance(exc, requests.exceptions.ConnectionError) else "request")
            current_app.logger.warning(
                "Embedding network failure provider=%s model=%s exception_type=%s failure_kind=%s attempt=%s/%s elapsed_seconds=%.2f",
                provider_name, current_app.config.get("RAG_EMBEDDING_MODEL", "configured"),
                type(exc).__name__, failure_kind, attempt + 1, retries + 1,
                time.monotonic() - request_started,
            )
            retryable_network = status is None and not isinstance(exc, requests.exceptions.ProxyError)
            if (status in TRANSIENT_HTTP_STATUSES or retryable_network) and attempt < retries:
                time.sleep(_retry_delay(response, attempt))
                continue
            if status:
                message = _http_error_message(status, provider_name)
            elif current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama":
                message = "Ollama could not be reached after configured retries. Start Ollama and check OLLAMA_BASE_URL."
            elif current_app.config.get("RAG_EMBEDDING_PROVIDER") == "cloudflare":
                if failure_kind == "proxy":
                    message = "Cloudflare Workers AI could not be reached because the configured outbound proxy rejected the request. Check backend proxy/network settings."
                elif failure_kind == "connect_timeout":
                    message = "Cloudflare Workers AI connection timed out after configured retries. Check backend outbound network access."
                else:
                    message = "Cloudflare Workers AI could not be reached after configured retries. Check backend DNS, outbound network access, and proxy settings."
            else:
                message = f"{provider_name} could not be reached after configured retries. Check the embedding endpoint configuration."
            raise ModelProviderError(message, permanent=bool(status and status not in TRANSIENT_HTTP_STATUSES)) from exc
    raise ModelProviderError("The embedding provider request failed after configured retries.")


def _ollama_embed(texts, on_retry=None):
    base_url = current_app.config.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    dimensions = int(current_app.config["RAG_EMBEDDING_DIMENSIONS"])
    model = current_app.config["RAG_EMBEDDING_MODEL"]
    started = time.monotonic()
    succeeded = False
    try:
        payload = _post_json(f"{base_url}/api/embed", {"Content-Type": "application/json"}, {
            "model": model, "input": texts, "dimensions": dimensions, "truncate": False,
        }, item_count=len(texts), token_count=sum(estimate_embedding_tokens(text) for text in texts), on_retry=on_retry)
        vectors = payload.get("embeddings") if isinstance(payload, dict) else None
        if not isinstance(vectors, list):
            raise ModelProviderError("Ollama's embedding response did not contain an embeddings array.")
        # Ollama returns embeddings in input order. Validate the full response
        # before the caller can map any vector to a chunk.
        parsed = _validate_vectors(vectors, len(texts), dimensions)
        succeeded = True
        return parsed
    finally:
        elapsed = time.monotonic() - started
        current_app.logger.info(
            "Ollama embedding batch finished model=%s batch_size=%s elapsed_seconds=%.2f average_seconds_per_chunk=%.2f success=%s",
            model, len(texts), elapsed, elapsed / max(1, len(texts)), succeeded,
        )


def _openai_compatible_embed(texts, input_type):
    if not current_app.config.get("RAG_EMBEDDING_BASE_URL"):
        raise ModelProviderError("Configure RAG_EMBEDDING_BASE_URL for the OpenAI-compatible embedding provider.")
    url = current_app.config["RAG_EMBEDDING_BASE_URL"].rstrip("/")
    url = url if url.endswith("/embeddings") else f"{url}/embeddings"
    payload = _post_json(url, _compatible_headers(), {
        "model": current_app.config["RAG_EMBEDDING_MODEL"],
        "input": [_compatible_input(text, input_type) for text in texts], "encoding_format": "float",
    })
    try:
        vectors = [item["embedding"] for item in sorted(payload["data"], key=lambda item: item["index"])]
    except (KeyError, TypeError, ValueError) as exc:
        raise ModelProviderError("The embedding provider response did not match the OpenAI embeddings format.") from exc
    return _validate_vectors(vectors, len(texts), int(current_app.config["RAG_EMBEDDING_DIMENSIONS"]))


def _cloudflare_embed(texts, on_retry=None, *, is_query=False):
    account_id = current_app.config.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    api_token = current_app.config.get("CLOUDFLARE_API_TOKEN", "")
    model = current_app.config.get("RAG_EMBEDDING_MODEL", "@cf/qwen/qwen3-embedding-0.6b")
    if not account_id or not api_token:
        raise ModelProviderError(
            "Cloudflare Workers AI is not configured. Set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN in the backend environment.",
            permanent=True,
        )
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
    payload = _post_json(url, {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }, {"text": texts}, item_count=len(texts),
        token_count=sum(estimate_embedding_tokens(text) for text in texts), on_retry=on_retry,
        timeout_override=(current_app.config.get("RAG_QUERY_EMBEDDING_TIMEOUT_SECONDS", 10) if is_query else None),
        retries_override=(current_app.config.get("RAG_QUERY_EMBEDDING_MAX_RETRIES", 1) if is_query else None))
    if isinstance(payload, dict) and payload.get("success") is False:
        raise ModelProviderError("Cloudflare Workers AI rejected the embedding request.")
    try:
        vectors = payload["result"]["data"]
    except (KeyError, TypeError) as exc:
        raise ModelProviderError("Cloudflare Workers AI returned an unexpected embedding response.") from exc
    return _validate_vectors(vectors, len(texts), 1024)


def _validate_vectors(vectors, expected_count, dimensions):
    if len(vectors) != expected_count or any(not isinstance(vector, list) for vector in vectors):
        raise ModelProviderError("The embedding provider returned an unexpected number or shape of vectors.")
    parsed = []
    for vector in vectors:
        try:
            values = [float(value) for value in vector]
        except (TypeError, ValueError, OverflowError) as exc:
            raise ModelProviderError("The embedding provider returned non-numeric vector values.") from exc
        if len(values) != dimensions or not all(math.isfinite(value) for value in values):
            raise ModelProviderError(f"The embedding provider must return {dimensions} finite values per vector.")
        parsed.append(values)
    return parsed


def embed_texts(texts, *, input_type="document", on_retry=None):
    if input_type not in {"document", "query"}:
        raise ValueError("input_type must be 'document' or 'query'.")
    if not texts:
        return []
    dimensions = int(current_app.config["RAG_EMBEDDING_DIMENSIONS"])
    vector_dimensions = int(current_app.config.get("RAG_VECTOR_DIMENSIONS", 1024))
    if dimensions != vector_dimensions:
        raise ModelProviderError(f"Configured embedding dimensions ({dimensions}) do not match the database vector column ({vector_dimensions}). Run the dimension migration before indexing.")

    provider = current_app.config.get("RAG_EMBEDDING_PROVIDER", "ollama")
    if provider in {"ollama", "cloudflare", "openai_compatible"}:
        ranges = embedding_batch_ranges(texts)
    else:
        raise ModelProviderError("RAG_EMBEDDING_PROVIDER must be 'ollama', 'cloudflare', or 'openai_compatible'.", permanent=True)
    vectors = []
    if provider == "ollama":
        if not embedding_is_configured():
            raise ModelProviderError("Set OLLAMA_BASE_URL and RAG_EMBEDDING_MODEL in the backend environment.")
        for start, end in ranges:
            vectors.extend(_ollama_embed(texts[start:end], on_retry=on_retry))
        return vectors
    if provider == "cloudflare":
        if not embedding_is_configured():
            raise ModelProviderError(
                "Cloudflare Workers AI requires its account ID and API token, model @cf/qwen/qwen3-embedding-0.6b, and 1024 dimensions.",
                permanent=True,
            )
        for start, end in ranges:
            vectors.extend(_cloudflare_embed(texts[start:end], on_retry=on_retry, is_query=input_type == "query"))
        return vectors
    if provider == "openai_compatible":
        for start, end in ranges:
            vectors.extend(_openai_compatible_embed(texts[start:end], input_type))
        return vectors


def embed_query(question):
    return embed_texts([question], input_type="query")[0]
