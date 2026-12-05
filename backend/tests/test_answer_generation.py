"""Focused tests for structured, business-first, evidence-grounded answers."""
import pytest
import requests

from app.services.answer_generation_service import (
    AnswerGenerationError,
    _classify_answer_intent,
    _clean_user_answer,
    _evidence_prompt,
    _parse_answer_content,
    _render_answer,
    generate_grounded_answer,
)
from app.services.chunking_service import estimate_tokens


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.ok = status_code < 400

    def json(self):
        return self._payload


def configure_ollama(app):
    app.config.update(RAG_GENERATION_PROVIDER="ollama", OLLAMA_BASE_URL="http://ollama.test:11434",
        OLLAMA_CHAT_MODEL="qwen3:4b", OLLAMA_NUM_CTX=2048, OLLAMA_NUM_PREDICT=256,
        OLLAMA_TEMPERATURE=0.1, OLLAMA_CHAT_THINK=False, RAG_CONTEXT_MAX_TOKENS=1200,
        RAG_GENERATION_TIMEOUT_SECONDS=7)


def _structured(overview="", sections=None, limitations=None):
    return {"overview": overview, "sections": sections or [], "limitations": limitations or []}


def _response(value):
    import json
    return FakeResponse(payload={"message": {"role": "assistant", "content": json.dumps(value)}})


@pytest.mark.parametrize(("question", "intent"), [
    ("What is the business purpose of this application?", "business"),
    ("Who uses this application and what outcomes does it support?", "business"),
    ("What business rules apply to account creation?", "business"),
    ("What functions does the app offer?", "functional"),
    ("What can a user do after opening the dashboard?", "functional"),
    ("What happens when a request is rejected?", "functional"),
    ("Explain the registration workflow.", "workflow"),
    ("How does a user log in?", "workflow"),
    ("List the steps to submit an application.", "workflow"),
    ("Show the API endpoint and request implementation.", "technical"),
    ("How does the database model validation work?", "technical"),
    ("Explain the system architecture and data flow.", "architecture"),
    ("How do the components connect to each other?", "architecture"),
    ("What is the impact of adding approval to this process?", "enhancement"),
    ("Which areas need to change for a new payment option?", "enhancement"),
])
def test_intent_classification_is_generic_and_functions_are_not_technical(question, intent):
    assert _classify_answer_intent(question) == intent


def test_structured_answer_request_uses_schema_and_local_ollama(app, monkeypatch):
    with app.app_context():
        configure_ollama(app)
        captured = {}
        evidence = [{"file_path": "src/accounts/register.py", "start_line": 4, "end_line": 9,
            "chunk_type": "workflow", "evidence_status": "confirmed",
            "original_content": "The user enters name and email. The application checks the email and creates an account."}]
        result = _structured("Users can create an account with their name and email.", [
            {"heading": "Process", "points": ["The user enters a name and email.",
                "The application checks the email and creates the account."]}])

        def post(url, **kwargs):
            captured.update(url=url, **kwargs)
            return _response(result)

        monkeypatch.setattr("app.services.answer_generation_service.requests.post", post)
        answer = generate_grounded_answer("How does registration work?", evidence)

        assert answer.startswith("## Overview")
        assert "## Process" in answer
        assert "1. The user enters" in answer and "2. The application checks" in answer
        assert captured["url"] == "http://ollama.test:11434/api/chat"
        assert captured["json"]["model"] == "qwen3:4b"
        assert captured["json"]["format"]["required"] == ["overview", "sections", "limitations"]
        assert captured["json"]["think"] is False
        assert captured["json"]["options"]["temperature"] <= 0.2
        assert "source=src/accounts/register.py" in captured["json"]["messages"][1]["content"]
        assert "lines=4-9" in captured["json"]["messages"][1]["content"]
        assert "never fabricate facts" in captured["json"]["messages"][0]["content"]
        assert captured["timeout"] == 7


def test_business_answer_uses_plain_language_and_hides_technical_terms(app, monkeypatch):
    with app.app_context():
        configure_ollama(app)
        payload = _structured("Users can create an account by entering their name and email.", [
            {"heading": "Process", "points": [
                "The frontend sends an API endpoint to a controller in the backend.",
                "The user enters a name and email, and the application creates an account.",
            ]}])
        monkeypatch.setattr("app.services.answer_generation_service.requests.post", lambda *_a, **_k: _response(payload))
        evidence = [{"file_path": "src/register.py", "original_content":
            "Users create an account by entering a name and email. The application creates the account."}]

        answer = generate_grounded_answer("What is the registration process?", evidence)

        assert "The user enters a name and email" in answer
        assert not any(term in answer.casefold() for term in ("endpoint", "controller", "middleware", "api", "backend"))


def test_technical_answers_keep_routes_and_identifiers_but_drop_source_citations(app, monkeypatch):
    with app.app_context():
        configure_ollama(app)
        payload = _structured("The registration handler validates the submitted email.", [
            {"heading": "Implementation", "points": [
                "POST /api/users/register calls createAccount() after validating the email." ]}])
        monkeypatch.setattr("app.services.answer_generation_service.requests.post", lambda *_a, **_k: _response(payload))
        evidence = [{"file_path": "src/auth/register.ts", "start_line": 10, "end_line": 20,
            "original_content": "POST /api/users/register calls createAccount() after validating the email."}]

        answer = generate_grounded_answer("Show the API route implementation.", evidence)

        assert "POST /api/users/register" in answer
        assert "createAccount()" in answer
        assert "src/auth/register.ts" not in answer
        assert ":10-20" not in answer


def test_architecture_cleanup_keeps_component_identifiers_and_endpoint_paths():
    answer = _clean_user_answer("The AuthClient calls POST /api/session/refresh via refreshSession().",
        intent="architecture")
    assert "AuthClient" in answer
    assert "POST /api/session/refresh" in answer
    assert "refreshSession()" in answer


def test_may_and_might_are_kept_when_supported_but_probably_and_likely_are_removed():
    evidence = [{"original_content": "A user may log in again after a session expires. A user might reset a password."}]
    structured = _structured("", [{"heading": "Rules", "points": [
        "A user may log in again after a session expires.",
        "A user might reset a password.",
        "A user probably receives an approval email.",
        "A user likely gets a notification.",
    ]}])

    answer = _render_answer(structured, evidence, intent="business")

    assert "may log in again" in answer
    assert "might reset a password" in answer
    assert "probably" not in answer and "likely" not in answer


def test_per_point_validation_drops_unsupported_claims_and_near_duplicates():
    evidence = [{"original_content": "Users submit a request. The application checks the request and shows its status."}]
    structured = _structured("Users submit a request.", [{"heading": "Process", "points": [
        "Users submit a request.",
        "Users submit the request.",
        "The application shows the request status.",
        "The system transfers payment to an external bank.",
    ]}])

    answer = _render_answer(structured, evidence, intent="functional")

    assert answer.count("Users submit") == 1
    assert "shows the request status" in answer
    assert "external bank" not in answer


def test_partial_evidence_adds_generic_unconfirmed_section():
    evidence = [{"evidence_strength": "partial", "evidence_gaps": ["failure_outcome"],
        "original_content": "Users submit a request and the application records its status."}]
    structured = _structured("Users can submit a request.", [{"heading": "Process", "points": [
        "Users submit a request and the application records its status."]}], limitations=[])

    answer = _render_answer(structured, evidence, intent="workflow")

    assert "## What could not be confirmed" in answer
    assert "does not confirm every requested detail" in answer
    assert "message" not in answer.casefold() and "real-time" not in answer.casefold()


def test_cleanup_preserves_markdown_structure_and_removes_paths_and_line_numbers():
    raw = ("## Process\n1. The user submits a request (src/request.py:10-12).\n"
        "2. The application checks it.\n\n- The status is shown.")

    cleaned = _clean_user_answer(raw, intent="functional")

    assert "## Process" in cleaned
    assert "1. The user submits a request" in cleaned
    assert "2. The application checks it." in cleaned
    assert "- The status is shown." in cleaned
    assert "src/request.py" not in cleaned and ":10-12" not in cleaned
    assert "\n" in cleaned


def test_internal_debug_text_and_file_references_do_not_reach_business_prose():
    cleaned = _clean_user_answer(
        "The application shows the result (src/app.py:4). Reranker endpoint is not configured.",
        intent="functional")
    assert "src/app.py" not in cleaned
    assert "Reranker endpoint" not in cleaned


def test_prompt_includes_audience_style_example_coverage_and_generic_gaps_under_budget(app):
    with app.app_context():
        app.config.update(OLLAMA_NUM_CTX=1000, OLLAMA_NUM_PREDICT=200, RAG_CONTEXT_MAX_TOKENS=500)
        evidence = [{"file_path": "src/auth.py", "start_line": 1, "end_line": 4,
            "evidence_strength": "partial", "evidence_gaps": ["failure_response"],
            "original_content": "Users submit an email and the application checks the account."}]
        prompt = _evidence_prompt("What happens during registration?", evidence)

        assert "product managers" in prompt and "end users" in prompt
        assert "STYLE ONLY" in prompt and "do not copy these facts" in prompt
        assert "Coverage: partial" in prompt and "failure response" in prompt
        assert "Question: What happens during registration?" in prompt
        assert "source=src/auth.py" in prompt
        assert estimate_tokens(prompt) <= min(500, 1000 - 200 - 64)
        assert len(prompt) <= min(500, 1000 - 200 - 64) * 4


def test_invalid_json_raises_answer_generation_error(app, monkeypatch):
    with app.app_context():
        configure_ollama(app)
        monkeypatch.setattr("app.services.answer_generation_service.requests.post", lambda *_a, **_k:
            FakeResponse(payload={"message": {"content": "not valid json"}}))
        evidence = [{"original_content": "Users submit a request."}]
        with pytest.raises(AnswerGenerationError, match="invalid structured answer JSON"):
            generate_grounded_answer("How do users submit a request?", evidence)


@pytest.mark.parametrize(("status", "body", "message"), [
    (404, {"error": "model qwen3:4b not found"}, "ollama pull qwen3:4b"),
    (429, {}, "busy"),
    (503, {}, "server error"),
    (400, {}, "HTTP 400"),
])
def test_ollama_http_errors_are_clear_and_safe(app, monkeypatch, status, body, message):
    with app.app_context():
        configure_ollama(app)
        monkeypatch.setattr("app.services.answer_generation_service.requests.post", lambda *_a, **_k:
            FakeResponse(status, body))
        with pytest.raises(AnswerGenerationError, match=message):
            generate_grounded_answer("What is supported?", [{"original_content": "The application shows a result."}])


@pytest.mark.parametrize(("exception", "message"), [
    (requests.Timeout(), "timed out"),
    (requests.ConnectionError(), "Start Ollama"),
])
def test_ollama_network_errors_remain_actionable(app, monkeypatch, exception, message):
    with app.app_context():
        configure_ollama(app)
        monkeypatch.setattr("app.services.answer_generation_service.requests.post", lambda *_a, **_k:
            (_ for _ in ()).throw(exception))
        with pytest.raises(AnswerGenerationError, match=message):
            generate_grounded_answer("What is supported?", [{"original_content": "The application shows a result."}])


def test_empty_evidence_does_not_call_ollama(app, monkeypatch):
    with app.app_context():
        configure_ollama(app)
        monkeypatch.setattr("app.services.answer_generation_service.requests.post",
            lambda *_a, **_k: pytest.fail("Ollama must not run without evidence"))
        with pytest.raises(AnswerGenerationError, match="No source evidence"):
            generate_grounded_answer("What does the application do?", [])


def test_parser_rejects_wrong_shape_and_accepts_structured_shape():
    parsed = _parse_answer_content('{"overview":"A user submits a request.","sections":[],"limitations":[]}')
    assert parsed["overview"] == "A user submits a request."
    with pytest.raises(ValueError, match="invalid structure"):
        _parse_answer_content('{"answer":"legacy string"}')
