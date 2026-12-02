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
        app.config["RAG_EMBEDDING_BATCH_SIZE"] = 2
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
