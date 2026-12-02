from app.extensions import db
from app.models import RepositoryAnalysis, RepositoryImport, RepositoryProcessingRun, User


def make_user(client, email):
    user = User(full_name="Processing Owner", email=email)
    user.set_password("Password123!")
    db.session.add(user)
    db.session.commit()
    response = client.post("/api/auth/login", json={"email": email, "password": "Password123!"})
    return user, {"Authorization": f"Bearer {response.json['access_token']}"}


def make_ingested_repository(user):
    repository = RepositoryImport(connected_by_user_id=user.id, github_owner="octocat", repository_name="sample",
        github_repository_id=67890, repository_url="https://github.com/octocat/sample", selected_branch="main",
        default_branch="main", latest_commit_sha="rag-commit", last_imported_commit_sha="rag-commit",
        visibility="public", import_status="completed", ingestion_status="completed")
    db.session.add(repository)
    db.session.flush()
    db.session.add(RepositoryAnalysis(repository_import_id=repository.id, commit_sha="rag-commit",
        branch_name="main", status="completed"))
    db.session.commit()
    return repository


def test_processing_status_requires_authentication_and_returns_saved_commit(client):
    user, headers = make_user(client, "processing-status@example.com")
    repository = make_ingested_repository(user)
    run = RepositoryProcessingRun(repository_import_id=repository.id, commit_sha="rag-commit",
        branch_name="main", status="failed", current_stage="knowledge_base", failure_stage="knowledge_base",
        stages_json={"knowledge_base": {"status": "failed", "error_message": "migration required"}})
    db.session.add(run)
    db.session.commit()

    assert client.get(f"/api/repositories/{repository.id}/processing-status").status_code == 401
    response = client.get(f"/api/repositories/{repository.id}/processing-status", headers=headers)

    assert response.status_code == 200
    assert response.json["processing"]["commit_sha"] == "rag-commit"
    assert response.json["processing"]["failure_stage"] == "knowledge_base"
    assert response.json["processing"]["ready_for_questions"] is False


def test_processing_status_reports_local_ollama_models_without_secrets(client, app, monkeypatch):
    user, headers = make_user(client, "ollama-status@example.com")
    repository = make_ingested_repository(user)
    app.config.update(RAG_EMBEDDING_PROVIDER="ollama", RAG_EMBEDDING_MODEL="qwen3-embedding:0.6b",
        RAG_EMBEDDING_DIMENSIONS=1024, OLLAMA_CHAT_MODEL="qwen3:4b")
    monkeypatch.setattr("app.routes.processing_routes.ollama_connection_status", lambda: {
        "connected": True, "model_available": True, "answer_model_available": False,
        "model": "qwen3-embedding:0.6b", "answer_model": "qwen3:4b",
        "message": "Ollama is running, but qwen3:4b is not installed."})

    response = client.get(f"/api/repositories/{repository.id}/processing-status", headers=headers)

    assert response.status_code == 200
    assert response.json["ollama_connection"]["connected"] is True
    assert response.json["ollama_connection"]["answer_model_available"] is False
    assert response.json["embedding_dimensions"] == 1024
    assert "api_key" not in str(response.json).lower()


def test_processing_start_creates_one_run_for_repository_commit(client, monkeypatch):
    user, headers = make_user(client, "processing-start@example.com")
    repository = make_ingested_repository(user)
    launches = []
    monkeypatch.setattr("app.services.repository_processing_service._launch_worker",
        lambda _app, run_id: launches.append(run_id))

    first = client.post(f"/api/repositories/{repository.id}/processing", headers=headers, json={})
    second = client.post(f"/api/repositories/{repository.id}/processing", headers=headers, json={})

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json["processing"]["id"] == second.json["processing"]["id"]
    assert RepositoryProcessingRun.query.count() == 1
    assert launches == [first.json["processing"]["id"], first.json["processing"]["id"]]


def test_missing_processing_table_error_is_actionable():
    from sqlalchemy.exc import ProgrammingError
    from app.routes.processing_routes import _processing_schema_missing

    error = ProgrammingError("select", {}, Exception('relation "repository_processing_runs" does not exist'))
    assert _processing_schema_missing(error)
