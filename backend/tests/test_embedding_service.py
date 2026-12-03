import pytest
import requests

from app.models import RepositoryKnowledgeChunk
from app.services.embedding_service import (ModelProviderError, embed_query, embed_texts,
    embedding_is_configured, ollama_connection_status)


DIMENSIONS = 1024
MODEL = "qwen3-embedding:0.6b"


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}
        self.ok = status_code < 400

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


def ollama_config(app):
    app.config.update(RAG_EMBEDDING_PROVIDER="ollama", RAG_EMBEDDING_MODEL=MODEL,
        RAG_EMBEDDING_DIMENSIONS=DIMENSIONS, RAG_VECTOR_DIMENSIONS=DIMENSIONS,
        OLLAMA_BASE_URL="http://ollama.test:11434", OLLAMA_CHAT_MODEL="qwen3:4b",
        OLLAMA_EMBEDDING_TIMEOUT_SECONDS=3,
        RAG_EMBEDDING_TIMEOUT_SECONDS=3, RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS=0,
        RAG_EMBEDDING_MAX_INPUT_TOKENS=1800, RAG_EMBEDDING_BATCH_SIZE=16,
        RAG_EMBEDDING_MAX_BATCH_TOKENS=12000)


def test_ollama_document_embedding_uses_batch_api_and_validates_values(app, monkeypatch):
    with app.app_context():
        ollama_config(app)
        captured = {}
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda url, **kwargs:
            captured.update(url=url, **kwargs) or FakeResponse(payload={"embeddings": [[0.25] * DIMENSIONS]}))

        vectors = embed_texts(["source chunk"], input_type="document")

        assert captured["url"] == "http://ollama.test:11434/api/embed"
        assert captured["json"] == {"model": MODEL, "input": ["source chunk"],
            "dimensions": DIMENSIONS, "truncate": False}
        assert captured["timeout"] == 3
        assert vectors == [[0.25] * DIMENSIONS]


def test_ollama_query_embedding_uses_same_model_and_validates_response(app, monkeypatch):
    with app.app_context():
        ollama_config(app)
        captured = {}
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda url, **kwargs:
            captured.update(url=url, **kwargs) or FakeResponse(payload={"embeddings": [[0.5] * DIMENSIONS]}))
        vector = embed_query("how does login work?")
        assert captured["json"]["model"] == MODEL
        assert captured["json"]["input"] == ["how does login work?"]
        assert len(vector) == DIMENSIONS


def test_ollama_batches_multiple_texts_and_splits_by_configured_limit(app, monkeypatch):
    with app.app_context():
        ollama_config(app)
        app.config["OLLAMA_EMBEDDING_BATCH_SIZE"] = 2
        calls = []
        def post(url, **kwargs):
            texts = kwargs["json"]["input"]
            calls.append(texts)
            return FakeResponse(payload={"embeddings": [[float(i)] * DIMENSIONS for i, _ in enumerate(texts)]})
        monkeypatch.setattr("app.services.embedding_service.requests.post", post)

        vectors = embed_texts(["one", "two", "three"])

        assert calls == [["one", "two"], ["three"]]
        assert len(vectors) == 3
        assert all(len(vector) == DIMENSIONS for vector in vectors)


def test_ollama_batch_logs_timing_and_preserves_input_order(app, monkeypatch, caplog):
    with app.app_context():
        ollama_config(app)
        app.config["OLLAMA_EMBEDDING_BATCH_SIZE"] = 4
        texts = ["first text", "second text", "third text"]

        def post(_url, **kwargs):
            # Distinct vector values make order preservation observable.
            return FakeResponse(payload={"embeddings": [[float(i)] * DIMENSIONS
                for i, _ in enumerate(kwargs["json"]["input"]) ]})

        monkeypatch.setattr("app.services.embedding_service.requests.post", post)
        vectors = embed_texts(texts)

        assert [vector[0] for vector in vectors] == [0.0, 1.0, 2.0]
        assert "Ollama embedding batch finished" in caplog.text
        assert "batch_size=3" in caplog.text
        assert "average_seconds_per_chunk=" in caplog.text


@pytest.mark.parametrize("payload", [
    {"embeddings": [[0.1] * (DIMENSIONS - 1)]},
    {"embeddings": [[float("nan")] * DIMENSIONS]},
    {"embeddings": [["invalid"] * DIMENSIONS]},
    {"embeddings": []},
    {"not_embeddings": []},
])
def test_ollama_rejects_invalid_embedding_responses(app, monkeypatch, payload):
    with app.app_context():
        ollama_config(app)
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *a, **k: FakeResponse(payload=payload))
        with pytest.raises(ModelProviderError):
            embed_texts(["a source chunk"])


def test_ollama_connection_failure_is_actionable(app, monkeypatch):
    with app.app_context():
        ollama_config(app)
        def fail(*_args, **_kwargs):
            raise requests.ConnectionError("connection refused")
        monkeypatch.setattr("app.services.embedding_service.requests.post", fail)
        with pytest.raises(ModelProviderError, match="Start Ollama"):
            embed_texts(["source"])


def test_ollama_missing_embedding_model_returns_pull_command(app, monkeypatch):
    with app.app_context():
        ollama_config(app)
        response = FakeResponse(404, {"error": f"model '{MODEL}' not found, try pulling it first"})
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *a, **k: response)
        with pytest.raises(ModelProviderError, match="ollama pull qwen3-embedding:0.6b"):
            embed_texts(["source"])


def test_ollama_status_reports_server_and_both_required_models(app, monkeypatch):
    with app.app_context():
        ollama_config(app)
        monkeypatch.setattr("app.services.embedding_service.requests.get", lambda *a, **k: FakeResponse(payload={
            "models": [{"name": MODEL}, {"name": "qwen3:4b"}]}))
        status = ollama_connection_status(force_refresh=True)
        assert status["connected"] is True
        assert status["model_available"] is True
        assert status["answer_model_available"] is True
        assert status["message"] is None


def test_ollama_status_reports_missing_models_without_exposing_configuration(app, monkeypatch):
    with app.app_context():
        ollama_config(app)
        monkeypatch.setattr("app.services.embedding_service.requests.get", lambda *a, **k: FakeResponse(payload={"models": []}))
        status = ollama_connection_status(force_refresh=True)
        assert status["connected"] is True
        assert not status["model_available"]
        assert not status["answer_model_available"]
        assert MODEL in status["message"]
        assert "ollama pull" in status["message"]


def test_ollama_status_handles_unreachable_server(app, monkeypatch):
    with app.app_context():
        ollama_config(app)
        monkeypatch.setattr("app.services.embedding_service.requests.get", lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError()))
        assert ollama_connection_status(force_refresh=True)["connected"] is False


def test_provider_selection_and_database_dimension_validation(app, monkeypatch):
    with app.app_context():
        ollama_config(app)
        assert embedding_is_configured()
        assert RepositoryKnowledgeChunk.embedding.type.dimensions == DIMENSIONS
        app.config["RAG_VECTOR_DIMENSIONS"] = 768
        with pytest.raises(ModelProviderError, match="do not match the database vector column"):
            embed_texts(["source"])


def test_openai_compatible_provider_remains_available(app, monkeypatch):
    with app.app_context():
        app.config.update(RAG_EMBEDDING_PROVIDER="openai_compatible", RAG_EMBEDDING_MODEL="local-model",
            RAG_EMBEDDING_DIMENSIONS=DIMENSIONS, RAG_VECTOR_DIMENSIONS=DIMENSIONS,
            RAG_EMBEDDING_BASE_URL="http://mock-inference/v1")
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *a, **k: FakeResponse(payload={
            "data": [{"index": 0, "embedding": [0.2] * DIMENSIONS}]}))
        vectors = embed_texts(["source"])
        assert len(vectors[0]) == DIMENSIONS


def test_cloudflare_embedding_batches_texts_and_preserves_vector_order(app, monkeypatch):
    with app.app_context():
        app.config.update(RAG_EMBEDDING_PROVIDER="cloudflare",
            RAG_EMBEDDING_MODEL="@cf/qwen/qwen3-embedding-0.6b",
            RAG_EMBEDDING_DIMENSIONS=1024, RAG_VECTOR_DIMENSIONS=1024,
            CLOUDFLARE_ACCOUNT_ID="test-account", CLOUDFLARE_API_TOKEN="test-token",
            RAG_EMBEDDING_BATCH_SIZE=4, RAG_EMBEDDING_TIMEOUT_SECONDS=7,
            RAG_EMBEDDING_MAX_RETRIES=0, RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS=0)
        captured = []
        texts = ["Create a new task", "Assign a task to a user", "Update task status"]

        def post(url, **kwargs):
            captured.append((url, kwargs))
            inputs = kwargs["json"]["text"]
            return FakeResponse(payload={"success": True, "result": {
                "data": [[float(index)] * DIMENSIONS for index, _ in enumerate(inputs)]}})

        monkeypatch.setattr("app.services.embedding_service.requests.post", post)
        vectors = embed_texts(texts, input_type="document")

        assert embedding_is_configured()
        assert len(captured) == 1
        url, kwargs = captured[0]
        assert url.endswith("/accounts/test-account/ai/run/@cf/qwen/qwen3-embedding-0.6b")
        assert kwargs["headers"]["Authorization"] == "Bearer test-token"
        assert kwargs["json"] == {"text": texts}
        assert kwargs["timeout"] == 7
        assert len(vectors) == 3
        assert [len(vector) for vector in vectors] == [1024, 1024, 1024]
        assert [vector[0] for vector in vectors] == [0.0, 1.0, 2.0]


def test_cloudflare_rejects_invalid_credentials_and_api_failures(app, monkeypatch):
    with app.app_context():
        app.config.update(RAG_EMBEDDING_PROVIDER="cloudflare",
            RAG_EMBEDDING_MODEL="@cf/qwen/qwen3-embedding-0.6b",
            RAG_EMBEDDING_DIMENSIONS=1024, RAG_VECTOR_DIMENSIONS=1024,
            CLOUDFLARE_ACCOUNT_ID="test-account", CLOUDFLARE_API_TOKEN="test-token",
            RAG_EMBEDDING_MAX_RETRIES=0, RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS=0)
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *_args, **_kwargs:
            FakeResponse(401, {"success": False, "errors": [{"message": "invalid token"}]}))

        with pytest.raises(ModelProviderError, match="HTTP 401") as exc:
            embed_texts(["one text"])
        assert "test-token" not in str(exc.value)

        app.config["CLOUDFLARE_API_TOKEN"] = ""
        assert not embedding_is_configured()
        with pytest.raises(ModelProviderError, match="account ID and API token"):
            embed_texts(["one text"])


def test_cloudflare_connection_failure_has_provider_specific_guidance(app, monkeypatch):
    with app.app_context():
        app.config.update(RAG_EMBEDDING_PROVIDER="cloudflare",
            RAG_EMBEDDING_MODEL="@cf/qwen/qwen3-embedding-0.6b",
            RAG_EMBEDDING_DIMENSIONS=1024, RAG_VECTOR_DIMENSIONS=1024,
            CLOUDFLARE_ACCOUNT_ID="test-account", CLOUDFLARE_API_TOKEN="test-token",
            RAG_EMBEDDING_MAX_RETRIES=0, RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS=0)
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *_args, **_kwargs:
            (_ for _ in ()).throw(requests.ConnectionError()))

        with pytest.raises(ModelProviderError, match="Cloudflare Workers AI could not be reached") as exc:
            embed_texts(["one text"])
        assert "Start Ollama" not in str(exc.value)


def test_cloudflare_query_embeddings_use_bounded_timeout_and_safe_proxy_diagnostics(app, monkeypatch, caplog):
    with app.app_context():
        app.config.update(RAG_EMBEDDING_PROVIDER="cloudflare",
            RAG_EMBEDDING_MODEL="@cf/qwen/qwen3-embedding-0.6b",
            RAG_EMBEDDING_DIMENSIONS=1024, RAG_VECTOR_DIMENSIONS=1024,
            CLOUDFLARE_ACCOUNT_ID="test-account", CLOUDFLARE_API_TOKEN="never-log-this-token",
            RAG_QUERY_EMBEDDING_TIMEOUT_SECONDS=4, RAG_QUERY_EMBEDDING_MAX_RETRIES=1,
            RAG_EMBEDDING_RETRY_BASE_SECONDS=0, RAG_EMBEDDING_RETRY_MAX_SECONDS=0,
            RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS=0)
        calls = []

        def fail(url, **kwargs):
            calls.append((url, kwargs))
            raise requests.exceptions.ProxyError("proxy URL contains sensitive test text")

        monkeypatch.setattr("app.services.embedding_service.requests.post", fail)
        monkeypatch.setattr("app.services.embedding_service.time.sleep", lambda *_a: None)
        with pytest.raises(ModelProviderError, match="outbound proxy"):
            embed_texts(["How does sendMessage work?"], input_type="query")

        assert len(calls) == 1
        assert all(kwargs["timeout"] == 4 for _, kwargs in calls)
        assert "never-log-this-token" not in caplog.text
        assert "sensitive test text" not in caplog.text
        assert "exception_type=ProxyError" in caplog.text


def test_cloudflare_retries_transient_api_errors_and_validates_dimensions(app, monkeypatch):
    with app.app_context():
        app.config.update(RAG_EMBEDDING_PROVIDER="cloudflare",
            RAG_EMBEDDING_MODEL="@cf/qwen/qwen3-embedding-0.6b",
            RAG_EMBEDDING_DIMENSIONS=1024, RAG_VECTOR_DIMENSIONS=1024,
            CLOUDFLARE_ACCOUNT_ID="test-account", CLOUDFLARE_API_TOKEN="test-token",
            RAG_EMBEDDING_MAX_RETRIES=1, RAG_EMBEDDING_RETRY_BASE_SECONDS=0.1,
            RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS=0)
        responses = iter([
            FakeResponse(503, {"success": False}),
            FakeResponse(payload={"success": True, "result": {"data": [[0.1] * 1023]}}),
        ])
        monkeypatch.setattr("app.services.embedding_service.requests.post",
            lambda *_args, **_kwargs: next(responses))
        monkeypatch.setattr("app.services.embedding_service.time.sleep", lambda *_args: None)

        with pytest.raises(ModelProviderError, match="1024 finite values"):
            embed_texts(["one text"])
