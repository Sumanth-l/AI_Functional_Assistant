"""Provider adapters for Gemini and OpenAI-compatible embedding endpoints."""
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
GEMINI_MAX_INPUT_TOKENS_WITH_MARGIN = 2040


def estimate_embedding_tokens(text):
    """Rough local token estimate; avoids extra quota-consuming token-count calls."""
    value = str(text or "")
    lexical = len(_TOKEN_PATTERN.findall(value))
    byte_bound = math.ceil(len(value.encode("utf-8")) / 3)
    return max(1, lexical, byte_bound)


def embedding_input_limit():
    return min(GEMINI_MAX_INPUT_TOKENS_WITH_MARGIN,
        max(1, int(current_app.config.get("RAG_EMBEDDING_MAX_INPUT_TOKENS", 1800))))


def embedding_batch_ranges(texts, *, max_items=None, max_tokens=None, max_input_tokens=None):
    """Return stable slices bounded by per-input, item-count, and batch-token limits."""
    max_items = max_items or int(current_app.config.get("RAG_EMBEDDING_BATCH_SIZE", 16))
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


@contextmanager
def _request_slot(item_count, token_count):
    """Serialize provider calls across PostgreSQL-backed workers and apply optional local quotas."""
    concurrency = max(1, min(8, int(current_app.config.get("RAG_EMBEDDING_MAX_CONCURRENT_REQUESTS", 1))))
    with _SEMAPHORE_LOCK:
        semaphore = _REQUEST_SEMAPHORES.setdefault(concurrency, threading.BoundedSemaphore(concurrency))
    semaphore.acquire()
    connection = None
    locked = False
    local_locked = False
    try:
        connection = db.engine.connect()
        if db.engine.dialect.name == "postgresql":
            connection.exec_driver_sql("SELECT pg_advisory_lock(%s)", (_ADVISORY_LOCK_KEY,))
            connection.commit()
            locked = True
        else:
            _LOCAL_REQUEST_LOCK.acquire()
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
                connection.rollback()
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
            if locked and connection is not None:
                try:
                    connection.exec_driver_sql("SELECT pg_advisory_unlock(%s)", (_ADVISORY_LOCK_KEY,))
                    connection.commit()
                finally:
                    connection.close()
            elif connection is not None:
                connection.close()
        finally:
            if local_locked:
                _LOCAL_REQUEST_LOCK.release()
            semaphore.release()


def embedding_is_configured():
    provider = current_app.config.get("RAG_EMBEDDING_PROVIDER", "openai_compatible")
    if provider == "gemini":
        return bool(current_app.config.get("GEMINI_API_KEY"))
    if provider in {"openai_compatible", "qwen"}:
        return bool(current_app.config.get("RAG_EMBEDDING_BASE_URL"))
    return False


def _qwen_headers():
    headers = {"Content-Type": "application/json"}
    api_key = current_app.config.get("RAG_EMBEDDING_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _qwen_input(text, input_type):
    instruction = "Retrieve relevant evidence that answers questions about a software repository."
    label = "Query" if input_type == "query" else "Passage"
    return f"Instruct: {instruction}\n{label}: {text}"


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


def _rate_limit_scope(response):
    """Return a safe quota category without echoing provider payload details."""
    try:
        error = response.json().get("error", {})
        details = error.get("details", [])
        labels = []
        for detail in details:
            if not isinstance(detail, dict):
                continue
            labels.extend(str(detail.get(key, "")) for key in ("quotaId", "quotaMetric"))
            for violation in detail.get("violations", []):
                if isinstance(violation, dict):
                    labels.extend(str(violation.get(key, "")) for key in ("quotaId", "quotaMetric"))
        combined = " ".join(labels).lower()
        if any(marker in combined for marker in ("perday", "per_day", "requestsperday", "rpd")):
            return "daily"
        if any(marker in combined for marker in ("tokensperminute", "token_per_minute", "tpm")):
            return "tokens_per_minute"
        if any(marker in combined for marker in ("perminute", "per_minute", "rpm")):
            return "minute"
    except (ValueError, TypeError, AttributeError):
        pass
    return "unknown"


def _http_error_message(status, provider):
    if status == 400:
        return f"{provider} rejected the embedding request (HTTP 400). Check the model, task type, dimensions, and input size."
    if status == 401:
        return f"{provider} rejected the configured API credentials (HTTP 401). Check the backend environment configuration."
    if status == 403:
        return f"{provider} denied the embedding request (HTTP 403). Check project access and model availability."
    if status == 404:
        return f"{provider} could not find the configured embedding model (HTTP 404)."
    return f"{provider} embedding request failed (HTTP {status})."


def _post_json(url, headers, body, *, item_count=1, token_count=1, on_retry=None):
    retries = max(0, int(current_app.config.get("RAG_EMBEDDING_MAX_RETRIES", 3)))
    timeout = int(current_app.config["RAG_EMBEDDING_TIMEOUT_SECONDS"])
    provider_name = "Gemini" if current_app.config.get("RAG_EMBEDDING_PROVIDER") == "gemini" else "Embedding provider"
    for attempt in range(retries + 1):
        response = None
        try:
            with _request_slot(item_count, token_count):
                response = requests.post(url, headers=headers, json=body, timeout=timeout)
                # Keep the shared PostgreSQL advisory lock during a 429 cooldown.
                # Otherwise another worker can immediately send the next batch
                # while this worker is sleeping, creating a retry storm.
                if response.status_code == 429:
                    delay = _retry_delay(response, attempt)
                    scope = _rate_limit_scope(response)
                    current_app.logger.warning(
                        "Embedding provider rate limit scope=%s attempt=%s/%s wait_seconds=%.1f",
                        scope, attempt + 1, retries + 1, delay,
                    )
                    if scope == "daily":
                        raise ModelProviderError(
                            "Gemini's daily embedding quota is exhausted. Indexing is paused; resume after the quota reset or update the project's active quota.",
                            rate_limited=True, quota_scope=scope, retry_after=delay,
                        )
                    if attempt < retries:
                        if on_retry:
                            on_retry(scope, delay, attempt + 1, retries)
                        time.sleep(delay)
                        continue
                    raise ModelProviderError(
                        f"Gemini rate limit persisted after {retries} retries. Indexing is paused; check the active model quota and resume later.",
                        rate_limited=True, quota_scope=scope, retry_after=delay,
                    )
            if response.status_code in TRANSIENT_HTTP_STATUSES:
                delay = _retry_delay(response, attempt)
                if attempt < retries:
                    time.sleep(delay)
                    continue
                raise ModelProviderError(_http_error_message(response.status_code, provider_name), permanent=True)
            response.raise_for_status()
            try:
                return response.json()
            except ValueError as exc:
                raise ModelProviderError("The embedding provider returned invalid JSON.") from exc
        except ModelProviderError:
            raise
        except requests.Timeout as exc:
            if attempt < retries:
                time.sleep(_retry_delay(None, attempt))
                continue
            raise ModelProviderError("The embedding provider timed out after configured retries.") from exc
        except requests.RequestException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if (status in TRANSIENT_HTTP_STATUSES or status is None) and attempt < retries:
                time.sleep(_retry_delay(response, attempt))
                continue
            message = _http_error_message(status, provider_name) if status else "The embedding provider could not be reached after configured retries."
            raise ModelProviderError(message, permanent=bool(status and status not in TRANSIENT_HTTP_STATUSES)) from exc
    raise ModelProviderError("The embedding provider request failed after configured retries.")


def _gemini_content(text):
    return {"parts": [{"text": text}]}


def _gemini_embed(texts, input_type, on_retry=None):
    model = current_app.config["RAG_EMBEDDING_MODEL"]
    dimensions = int(current_app.config["RAG_EMBEDDING_DIMENSIONS"])
    model_resource = model if model.startswith("models/") else f"models/{model}"
    task_type = "RETRIEVAL_QUERY" if input_type == "query" else "RETRIEVAL_DOCUMENT"
    headers = {"Content-Type": "application/json", "x-goog-api-key": current_app.config["GEMINI_API_KEY"]}
    root = "https://generativelanguage.googleapis.com/v1beta/models/"
    token_count = sum(estimate_embedding_tokens(text) for text in texts)

    if len(texts) == 1:
        payload = _post_json(f"{root}{model_resource.removeprefix('models/')}:embedContent", headers, {
            "content": _gemini_content(texts[0]), "taskType": task_type,
            "outputDimensionality": dimensions,
        }, item_count=1, token_count=token_count, on_retry=on_retry)
        embedding = payload.get("embedding") if isinstance(payload, dict) else None
        raw_vectors = [embedding.get("values") if isinstance(embedding, dict) else None]
    else:
        payload = _post_json(f"{root}{model_resource.removeprefix('models/')}:batchEmbedContents", headers, {
            "requests": [{"model": model_resource, "content": _gemini_content(text),
                "taskType": task_type, "outputDimensionality": dimensions} for text in texts],
        }, item_count=len(texts), token_count=token_count, on_retry=on_retry)
        embeddings = payload.get("embeddings") if isinstance(payload, dict) else None
        if not isinstance(embeddings, list):
            raise ModelProviderError("The Gemini provider response did not contain an embeddings list.")
        raw_vectors = [item.get("values") if isinstance(item, dict) else None for item in embeddings]
    return _validate_vectors(raw_vectors, len(texts), dimensions)


def _openai_compatible_embed(texts, input_type):
    if not current_app.config.get("RAG_EMBEDDING_BASE_URL"):
        raise ModelProviderError("Configure RAG_EMBEDDING_BASE_URL for the OpenAI-compatible embedding provider.")
    url = current_app.config["RAG_EMBEDDING_BASE_URL"].rstrip("/")
    url = url if url.endswith("/embeddings") else f"{url}/embeddings"
    payload = _post_json(url, _qwen_headers(), {
        "model": current_app.config["RAG_EMBEDDING_MODEL"],
        "input": [_qwen_input(text, input_type) for text in texts], "encoding_format": "float",
    })
    try:
        vectors = [item["embedding"] for item in sorted(payload["data"], key=lambda item: item["index"])]
    except (KeyError, TypeError, ValueError) as exc:
        raise ModelProviderError("The embedding provider response did not match the OpenAI embeddings format.") from exc
    return _validate_vectors(vectors, len(texts), int(current_app.config["RAG_EMBEDDING_DIMENSIONS"]))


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
    vector_dimensions = int(current_app.config.get("RAG_VECTOR_DIMENSIONS", 3072))
    if dimensions != vector_dimensions:
        raise ModelProviderError(f"Configured embedding dimensions ({dimensions}) do not match the database vector column ({vector_dimensions}). Run the dimension migration before indexing.")

    provider = current_app.config.get("RAG_EMBEDDING_PROVIDER", "openai_compatible")
    if provider == "gemini":
        ranges = embedding_batch_ranges(texts)
    elif provider in {"openai_compatible", "qwen"}:
        ranges = [(0, len(texts))]
    else:
        raise ModelProviderError("RAG_EMBEDDING_PROVIDER must be 'gemini' or 'openai_compatible'.", permanent=True)
    vectors = []
    if provider == "gemini":
        if not current_app.config.get("GEMINI_API_KEY"):
            raise ModelProviderError("Configure GEMINI_API_KEY for the Gemini embedding provider.")
        for start, end in ranges:
            vectors.extend(_gemini_embed(texts[start:end], input_type, on_retry=on_retry))
        return vectors
    if provider in {"openai_compatible", "qwen"}:
        for start, end in ranges:
            vectors.extend(_openai_compatible_embed(texts[start:end], input_type))
        return vectors


def embed_query(question):
    return embed_texts([question], input_type="query")[0]
