import pytest
import requests

from app.models import RepositoryKnowledgeChunk
from app.extensions import db
from app.services.embedding_service import ModelProviderError, embed_texts, embedding_is_configured


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


def gemini_config(app):
    app.config.update(RAG_EMBEDDING_PROVIDER="gemini", RAG_EMBEDDING_MODEL="gemini-embedding-001",
        RAG_EMBEDDING_DIMENSIONS=3072, RAG_VECTOR_DIMENSIONS=3072,
        GEMINI_API_KEY="test-key-never-real", RAG_EMBEDDING_TIMEOUT_SECONDS=5,
        RAG_EMBEDDING_MAX_RETRIES=2, RAG_EMBEDDING_RETRY_BASE_SECONDS=0,
        RAG_EMBEDDING_RETRY_MAX_SECONDS=1, RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS=0)


def test_gemini_document_request_uses_native_endpoint_and_validates_values(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        captured = {}
        vector = [0.25] * 3072

        def post(url, **kwargs):
            captured.update(url=url, **kwargs)
            return FakeResponse(payload={"embedding": {"values": vector}})

        monkeypatch.setattr("app.services.embedding_service.requests.post", post)
        result = embed_texts(["file content"], input_type="document")

        assert result == [vector]
        assert captured["url"].endswith("/models/gemini-embedding-001:embedContent")
        assert captured["headers"]["x-goog-api-key"] == "test-key-never-real"
        assert captured["json"]["taskType"] == "RETRIEVAL_DOCUMENT"
        assert captured["json"]["outputDimensionality"] == 3072
        assert captured["json"]["content"]["parts"][0]["text"] == "file content"


def test_gemini_query_uses_retrieval_query_task_type(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        captured = {}
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda url, **kwargs: (
            captured.update(url=url, **kwargs) or FakeResponse(payload={"embedding": {"values": [1.0] * 3072}})))
        embed_texts(["find task assignment"], input_type="query")
        assert captured["json"]["taskType"] == "RETRIEVAL_QUERY"


def test_gemini_batch_request_returns_one_vector_per_input(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        captured = {}
        vectors = [[float(index)] * 3072 for index in (1, 2)]

        def post(url, **kwargs):
            captured.update(url=url, **kwargs)
            return FakeResponse(payload={"embeddings": [{"values": row} for row in vectors]})

        monkeypatch.setattr("app.services.embedding_service.requests.post", post)
        result = embed_texts(["first", "second"], input_type="document")
        assert result == vectors
        assert captured["url"].endswith(":batchEmbedContents")
        assert len(captured["json"]["requests"]) == 2
        assert all(item["taskType"] == "RETRIEVAL_DOCUMENT" for item in captured["json"]["requests"])
        assert [item["content"]["parts"][0]["text"] for item in captured["json"]["requests"]] == ["first", "second"]


def test_gemini_splits_batches_by_configured_item_and_token_limits(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        app.config.update(RAG_EMBEDDING_BATCH_SIZE=2, RAG_EMBEDDING_MAX_BATCH_TOKENS=100)
        batch_sizes = []

        def post(_url, **kwargs):
            payload = kwargs["json"]
            batch = payload.get("requests")
            if batch is not None:
                batch_sizes.append(len(batch))
                return FakeResponse(payload={"embeddings": [{"values": [0.25] * 3072} for _ in batch]})
            batch_sizes.append(1)
            return FakeResponse(payload={"embedding": {"values": [0.25] * 3072}})

        monkeypatch.setattr("app.services.embedding_service.requests.post", post)
        result = embed_texts(["first", "second", "third"])
        assert len(result) == 3
        assert batch_sizes == [2, 1]


def test_gemini_rejects_oversized_single_input_before_api_call(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        app.config["RAG_EMBEDDING_MAX_INPUT_TOKENS"] = 10
        calls = []
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *a, **k: calls.append(1))
        with pytest.raises(ModelProviderError, match="source chunk must be split"):
            embed_texts(["identifier" * 20])
        assert calls == []


def test_gemini_batch_rejects_missing_response_vectors(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *args, **kwargs: FakeResponse(
            payload={"embeddings": [{"values": [0.1] * 3072}]}))
        with pytest.raises(ModelProviderError, match="unexpected number"):
            embed_texts(["first", "second"])


@pytest.mark.parametrize("payload", [
    {"embedding": {"values": [1.0]}},
    {"embedding": {"values": [float("nan")] * 3072}},
    {"embedding": {"values": ["bad"] * 3072}},
])
def test_gemini_rejects_invalid_dimensions_or_non_finite_values(app, monkeypatch, payload):
    with app.app_context():
        gemini_config(app)
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *args, **kwargs: FakeResponse(payload=payload))
        with pytest.raises(ModelProviderError):
            embed_texts(["doc"])


def test_gemini_retries_rate_limit_and_respects_retry_after(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        responses = iter([FakeResponse(429, {"error": {"message": "quota"}}, {"Retry-After": "0"}),
            FakeResponse(payload={"embedding": {"values": [0.5] * 3072}})])
        calls, sleeps = [], []
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *args, **kwargs: (calls.append(1), next(responses))[1])
        monkeypatch.setattr("app.services.embedding_service.time.sleep", sleeps.append)
        embed_texts(["doc"])
        assert len(calls) == 2
        assert sleeps == [0.0]


def test_gemini_honors_retry_info_even_when_local_delay_cap_is_lower(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        responses = iter([
            FakeResponse(429, {"error": {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "45s"}]}}),
            FakeResponse(payload={"embedding": {"values": [0.5] * 3072}}),
        ])
        sleeps = []
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *args, **kwargs: next(responses))
        monkeypatch.setattr("app.services.embedding_service.time.sleep", sleeps.append)

        embed_texts(["doc"])

        assert sleeps == [45.0]


def test_gemini_uses_jittered_exponential_backoff_when_429_has_no_retry_hint(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        app.config["RAG_EMBEDDING_MAX_RETRIES"] = 1
        responses = iter([FakeResponse(429), FakeResponse(payload={"embedding": {"values": [0.5] * 3072}})])
        sleeps = []
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *args, **kwargs: next(responses))
        monkeypatch.setattr("app.services.embedding_service.time.sleep", sleeps.append)

        embed_texts(["doc"])

        assert len(sleeps) == 1
        assert 0.05 <= sleeps[0] <= 0.1


def test_gemini_daily_quota_error_stops_without_repeated_retries(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        calls = []
        payload = {"error": {"details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
            "violations": [{"quotaId": "EmbedContentRequestsPerDayPerProject"}]}]}}
        monkeypatch.setattr("app.services.embedding_service.requests.post",
            lambda *args, **kwargs: (calls.append(1), FakeResponse(429, payload))[1])
        monkeypatch.setattr("app.services.embedding_service.time.sleep", lambda _: pytest.fail("daily quota should not retry"))

        with pytest.raises(ModelProviderError, match="daily embedding quota"):
            embed_texts(["doc"])
        assert len(calls) == 1


def test_gemini_stops_after_configured_maximum_429_retries(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        app.config["RAG_EMBEDDING_MAX_RETRIES"] = 2
        calls = []
        monkeypatch.setattr("app.services.embedding_service.requests.post",
            lambda *a, **k: (calls.append(1), FakeResponse(429, headers={"Retry-After": "0"}))[1])
        monkeypatch.setattr("app.services.embedding_service.time.sleep", lambda _delay: None)
        with pytest.raises(ModelProviderError, match="rate limit persisted") as error:
            embed_texts(["doc"])
        assert error.value.rate_limited is True
        assert len(calls) == 3


def test_invalid_gemini_api_key_error_is_not_retried(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        calls = []
        monkeypatch.setattr("app.services.embedding_service.requests.post",
            lambda *a, **k: (calls.append(1), FakeResponse(401))[1])
        with pytest.raises(ModelProviderError, match="configured API credentials"):
            embed_texts(["doc"])
        assert len(calls) == 1


def test_gemini_retries_timeout_and_does_not_retry_bad_request(app, monkeypatch):
    with app.app_context():
        gemini_config(app)
        calls = []

        def timeout_then_ok(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise requests.Timeout()
            return FakeResponse(payload={"embedding": {"values": [0.2] * 3072}})

        monkeypatch.setattr("app.services.embedding_service.requests.post", timeout_then_ok)
        monkeypatch.setattr("app.services.embedding_service.time.sleep", lambda _: None)
        embed_texts(["doc"])
        assert len(calls) == 2

        calls.clear()
        monkeypatch.setattr("app.services.embedding_service.requests.post", lambda *args, **kwargs: (calls.append(1), FakeResponse(400))[1])
        with pytest.raises(ModelProviderError, match="HTTP 400"):
            embed_texts(["doc"])
        assert len(calls) == 1


def test_provider_selection_and_database_dimensions(app):
    with app.app_context():
        gemini_config(app)
        assert embedding_is_configured()
        assert RepositoryKnowledgeChunk.embedding.type.dimensions == 3072
        app.config["GEMINI_API_KEY"] = ""
        assert not embedding_is_configured()
        with pytest.raises(ModelProviderError, match="GEMINI_API_KEY"):
            embed_texts(["doc"])


def test_database_vector_type_rejects_wrong_dimensions(app):
    with app.app_context():
        vector_type = RepositoryKnowledgeChunk.embedding.type
        assert vector_type.dimensions == 3072
        with pytest.raises(ValueError, match="Expected an embedding with 3072 dimensions"):
            vector_type.process_bind_param([0.0] * 3071, db.engine.dialect)


def test_openai_compatible_qwen_path_remains_supported(app, monkeypatch):
    with app.app_context():
        app.config.update(RAG_EMBEDDING_PROVIDER="openai_compatible", RAG_EMBEDDING_MODEL="Qwen3-Embedding-4B",
            RAG_EMBEDDING_DIMENSIONS=3072, RAG_VECTOR_DIMENSIONS=3072,
            RAG_EMBEDDING_BASE_URL="http://mock-inference/v1", RAG_EMBEDDING_API_KEY="test-qwen-key")
        captured = {}

        def post(url, **kwargs):
            captured.update(url=url, **kwargs)
            return FakeResponse(payload={"data": [{"index": 0, "embedding": [0.1] * 3072}]})

        monkeypatch.setattr("app.services.embedding_service.requests.post", post)
        assert len(embed_texts(["source"], input_type="document")[0]) == 3072
        assert captured["url"] == "http://mock-inference/v1/embeddings"
        assert captured["headers"]["Authorization"] == "Bearer test-qwen-key"
        assert "Passage: source" in captured["json"]["input"][0]


def test_configured_dimensions_must_match_database_schema(app):
    with app.app_context():
        gemini_config(app)
        app.config["RAG_EMBEDDING_DIMENSIONS"] = 2560
        with pytest.raises(ModelProviderError, match="do not match the database vector column"):
            embed_texts(["doc"])
