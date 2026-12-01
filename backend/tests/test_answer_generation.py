import pytest
from types import SimpleNamespace

from app.services.answer_generation_service import AnswerGenerationError, generate_grounded_answer
from app.services.hybrid_retrieval_service import search_knowledge_base


class FakeResponse:
    status_code = 200
    ok = True

    def json(self):
        return {"candidates": [{"content": {"parts": [{"text": "The app uses Flask (app.py:4-12)."}]}}]}


def test_gemini_answer_request_uses_backend_key_and_source_evidence(app, monkeypatch):
    with app.app_context():
        app.config.update(RAG_GENERATION_PROVIDER="gemini", RAG_GENERATION_MODEL="gemini-test",
            GEMINI_API_KEY="test-only-key")
        captured = {}

        def post(url, **kwargs):
            captured.update(url=url, **kwargs)
            return FakeResponse()

        monkeypatch.setattr("app.services.answer_generation_service.requests.post", post)
        answer = generate_grounded_answer("What kind of application is this?", [{
            "file_path": "app.py", "start_line": 4, "end_line": 12,
            "original_content": "from flask import Flask\napp = Flask(__name__)",
        }])

        assert answer == "The app uses Flask (app.py:4-12)."
        assert captured["url"].endswith("/models/gemini-test:generateContent")
        assert captured["headers"]["x-goog-api-key"] == "test-only-key"
        prompt = captured["json"]["contents"][0]["parts"][0]["text"]
        assert "app.py:4-12" in prompt
        assert "using only the evidence" in prompt


def test_answer_generation_rejects_missing_evidence(app):
    with app.app_context(), pytest.raises(AnswerGenerationError, match="No source evidence"):
        generate_grounded_answer("What does this app do?", [])


def test_answer_generation_returns_safe_rate_limit_error(app, monkeypatch):
    class RateLimited(FakeResponse):
        status_code = 429
        ok = False

    with app.app_context():
        app.config.update(RAG_GENERATION_PROVIDER="gemini", RAG_GENERATION_MODEL="gemini-test",
            GEMINI_API_KEY="test-only-key")
        monkeypatch.setattr("app.services.answer_generation_service.requests.post", lambda *args, **kwargs: RateLimited())
        with pytest.raises(AnswerGenerationError, match="rate-limiting"):
            generate_grounded_answer("What kind of app?", [{"file_path": "README.md", "original_content": "A Flask app."}])


def test_overview_question_uses_readme_context_instead_of_weak_keyword_matches(app, monkeypatch):
    with app.app_context():
        repo = SimpleNamespace(id=4, project_id=None)
        build = SimpleNamespace(embedding_model="gemini-embedding-001", branch_name="main", commit_sha="commit")
        weak = SimpleNamespace(id=1, file_path="src/StringDemo.java")
        overview = SimpleNamespace(id=2, file_path="README.md")
        monkeypatch.setattr("app.services.hybrid_retrieval_service.embedding_is_configured", lambda: False)
        monkeypatch.setattr("app.services.hybrid_retrieval_service.keyword_search", lambda *args: [
            {"chunk": weak, "keyword_score": 0.1, "rank": 1}])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.overview_fallback_search", lambda *args: [
            {"chunk": overview, "keyword_score": 0.0, "rank": 1}])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.rerank_candidates",
            lambda question, candidates: (candidates, {"used": False, "model": None, "warning": None}))
        monkeypatch.setattr("app.services.hybrid_retrieval_service.reconstruct_context",
            lambda build, ranked, **kwargs: [{"id": row["chunk"].id, "file_path": row["chunk"].file_path,
                "original_content": "README overview", "retrieval_relationship": row.get("retrieval_relationship", "direct_match")} for row in ranked])
        observed = {}
        def answer(question, evidence):
            observed["paths"] = [item["file_path"] for item in evidence]
            return "This repository is a Java assignment collection (README.md:1-4)."
        monkeypatch.setattr("app.services.hybrid_retrieval_service.generate_grounded_answer", answer)

        result = search_knowledge_base(repo, build, "What kind of application is this?")

        assert observed["paths"] == ["README.md"]
        assert result["answer"].startswith("This repository is a Java assignment collection")
        assert result["insufficient_evidence"] is True
