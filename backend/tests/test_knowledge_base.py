import hashlib
from datetime import datetime, timezone
from types import SimpleNamespace

from app.extensions import db
from app.models import (FunctionalAnalysis, ImportedRepositoryFile, KnowledgeBaseBuild, RepositoryAnalysis, RepositoryImport,
    RepositoryKnowledgeChunk, RepositoryProcessingRun, User)
from app.services.chunking_service import build_chunk_candidates, is_secret_file
from app.services.embedding_service import ModelProviderError, embed_query
from app.services.knowledge_base_service import _claim_build, _run_build
from app.services.repository_processing_service import _build_ready
from app.services.hybrid_retrieval_service import reciprocal_rank_fusion
from app.services.retrieval_evaluation_service import score_retrieval


def make_user(client, email="rag@example.com"):
    user = User(full_name="RAG Owner", email=email)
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
    technical = RepositoryAnalysis(repository_import_id=repository.id, commit_sha="rag-commit", branch_name="main", status="completed")
    db.session.add(technical)
    db.session.commit()
    return repository, technical


def test_repository_chunking_keeps_source_line_evidence_and_skips_secret_files():
    file = SimpleNamespace(path="server/routes/tasks.py", file_name="tasks.py", content="from models import Task\n\ndef delete_task(task_id):\n    return Task.delete(task_id)\n")
    entity = SimpleNamespace(id=1, file_path=file.path, entity_type="function", name="delete_task",
        line_start=3, line_end=4, metadata_json={}, module_id=7)
    module = SimpleNamespace(id=7, module_key="server/routes")
    result = build_chunk_candidates([file], [entity], [module], None, max_tokens=50, overlap_tokens=5)
    chunks = result["chunks"]
    function = next(row for row in chunks if row["chunk_type"] == "function")
    context = next(row for row in chunks if row["chunk_type"] == "file_context")
    assert function["start_line"] == 3 and function["end_line"] == 4
    assert function["parent_ref"] == context["key"]
    assert result["source_count"] >= 2
    assert is_secret_file("config/.env.production", "")
    assert is_secret_file("settings.py", "API_KEY = 'this-is-a-hard-coded-credential'")


def test_chunking_groups_small_auth_import_and_export_references_with_line_evidence():
    file = SimpleNamespace(path="src/routes.py", file_name="routes.py", content=(
        "from flask import Flask\nfrom auth import login_required\nfrom models import User\n"
        "@login_required\ndef list_users():\n    return User.query.all()\n"
        "app = Flask(__name__)\n"
    ))
    entities = [
        SimpleNamespace(id=1, file_path=file.path, entity_type="import", name="Flask", line_start=1, line_end=1, metadata_json={}, module_id=None),
        SimpleNamespace(id=2, file_path=file.path, entity_type="import", name="login_required", line_start=2, line_end=2, metadata_json={}, module_id=None),
        SimpleNamespace(id=3, file_path=file.path, entity_type="import", name="User", line_start=3, line_end=3, metadata_json={}, module_id=None),
        SimpleNamespace(id=4, file_path=file.path, entity_type="authentication_reference", name="login_required", line_start=4, line_end=4, metadata_json={}, module_id=None),
        SimpleNamespace(id=5, file_path=file.path, entity_type="export", name="list_users", line_start=5, line_end=6, metadata_json={}, module_id=None),
    ]
    chunks = build_chunk_candidates([file], entities, [], None, max_tokens=200, overlap_tokens=10)["chunks"]
    imports = [item for item in chunks if item["chunk_type"] == "import"]
    auth = [item for item in chunks if item["chunk_type"] == "authentication"]
    exports = [item for item in chunks if item["chunk_type"] == "export"]
    assert len(imports) == len(auth) == len(exports) == 1
    assert [item["name"] for item in imports[0]["metadata"]["entity_references"]] == ["Flask", "login_required", "User"]
    assert imports[0]["metadata"]["entity_references"][1]["line_start"] == 2
    assert "User.query.all()" not in imports[0]["original_content"]
    assert "@login_required" in auth[0]["original_content"]


def test_reciprocal_rank_fusion_deduplicates_and_rewards_cross_retriever_hits():
    a = SimpleNamespace(id=1)
    b = SimpleNamespace(id=2)
    ranked = reciprocal_rank_fusion(
        [[{"chunk": a, "rank": 1, "dense_distance": 0.1}, {"chunk": b, "rank": 2, "dense_distance": 0.2}]],
        [[{"chunk": b, "rank": 1, "keyword_score": 2.0}, {"chunk": a, "rank": 3, "keyword_score": 1.0}]],
    )
    assert [row["chunk"].id for row in ranked] == [2, 1]
    assert ranked[0]["rrf_score"] > 0
    assert ranked[0]["dense_distance"] == 0.2


def test_embedding_service_fails_clearly_when_hosted_endpoint_is_not_configured(app):
    with app.app_context():
        try:
            embed_query("where is task deleted")
            assert False, "Expected missing endpoint to be reported"
        except ModelProviderError as error:
            assert "RAG_EMBEDDING_BASE_URL" in str(error)


def test_search_is_blocked_until_the_repository_pipeline_is_ready(client):
    user, headers = make_user(client)
    repository, _ = make_ingested_repository(user)
    build = KnowledgeBaseBuild(repository_import_id=repository.id, project_id=None, created_by_user_id=user.id,
        branch_name="main", commit_sha="rag-commit", version=1, embedding_model="qwen3-embedding:0.6b",
        embedding_dimensions=1024, reranker_model="Qwen3-Reranker-4B", status="waiting_for_provider",
        stage="waiting_for_embedding_provider")
    db.session.add(build)
    db.session.flush()
    content = "router.delete('/:id', async (req, res) => Task.findByIdAndDelete(req.params.id));"
    chunk = RepositoryKnowledgeChunk(build_id=build.id, repository_import_id=repository.id, project_id=None,
        branch_name="main", commit_sha="rag-commit", file_path="server/routes/taskRoute.js", chunk_type="api_route",
        entity_name="DELETE /api/tasks/:id", module_id=None, content_hash=hashlib.sha256(content.encode()).hexdigest(),
        embedding_model="qwen3-embedding:0.6b", embedding_status="pending", original_content=content,
        search_text=f"server/routes/taskRoute.js DELETE api tasks task findByIdAndDelete {content}",
        start_line=78, end_line=78, metadata_json={})
    db.session.add(chunk)
    db.session.commit()

    response = client.post(f"/api/repositories/{repository.id}/search", headers=headers,
        json={"question": "Which route deletes a task?"})

    assert response.status_code == 409
    assert "not ready for questions" in response.json["message"]


def test_hybrid_search_reranks_candidates_and_preserves_source_metadata(client, app, monkeypatch):
    user, headers = make_user(client, "hybrid-rag@example.com")
    repository, _ = make_ingested_repository(user)
    app.config.update(RAG_EMBEDDING_PROVIDER="ollama", RAG_EMBEDDING_MODEL="qwen3-embedding:0.6b",
        OLLAMA_BASE_URL="http://ollama.test:11434", OLLAMA_CHAT_MODEL="qwen3:4b",
        RAG_EMBEDDING_DIMENSIONS=1024, RAG_VECTOR_DIMENSIONS=1024)
    monkeypatch.setattr("app.routes.knowledge_routes.ollama_connection_status", lambda: {
        "connected": True, "model_available": True, "answer_model_available": True, "message": None})
    vector = [1.0] + [0.0] * 1023
    build = KnowledgeBaseBuild(repository_import_id=repository.id, branch_name="main", commit_sha="rag-commit",
        version=1, embedding_model="qwen3-embedding:0.6b", embedding_dimensions=1024,
        reranker_model="Qwen3-Reranker-4B", status="completed")
    db.session.add(build)
    db.session.add(RepositoryProcessingRun(repository_import_id=repository.id, commit_sha="rag-commit",
        branch_name="main", status="ready", current_stage="knowledge_base", stages_json={}))
    db.session.flush()
    content = "The task delete route calls findByIdAndDelete."
    chunk = RepositoryKnowledgeChunk(build_id=build.id, repository_import_id=repository.id,
        branch_name="main", commit_sha="rag-commit", file_path="server/routes/taskRoute.js",
        chunk_type="api_route", entity_name="DELETE /api/tasks/:id", start_line=78, end_line=79,
        content_hash=hashlib.sha256(content.encode()).hexdigest(), embedding_model="qwen3-embedding:0.6b",
        embedding=vector, embedding_status="completed", original_content=content,
        search_text="delete task route findByIdAndDelete", metadata_json={})
    db.session.add(chunk)
    db.session.commit()
    monkeypatch.setattr("app.services.hybrid_retrieval_service.embed_texts", lambda texts, input_type: [vector for _ in texts])
    monkeypatch.setattr("app.services.hybrid_retrieval_service.generate_grounded_answer",
        lambda question, evidence: "The task deletion route is implemented in the task router (server/routes/taskRoute.js:78-79).")
    def fake_rerank(question, candidates):
        for candidate in candidates:
            candidate["reranker_score"] = 0.91
        return candidates, {"used": True, "model": "Qwen3-Reranker-4B", "warning": None}
    monkeypatch.setattr("app.services.hybrid_retrieval_service.rerank_candidates", fake_rerank)

    response = client.post(f"/api/repositories/{repository.id}/search", headers=headers,
        json={"question": "Which route deletes a task?"})

    assert response.status_code == 200
    assert response.json["retrieval_mode"] == "hybrid"
    assert response.json["reranker_used"] is True
    assert response.json["results"][0]["file_path"] == "server/routes/taskRoute.js"
    assert response.json["results"][0]["reranker_score"] == 0.91
    assert "task deletion route" in response.json["answer"]


def test_knowledge_base_routes_enforce_auth_and_repository_ownership(client):
    user, headers = make_user(client)
    repository, _ = make_ingested_repository(user)
    other, other_headers = make_user(client, "other-rag@example.com")
    assert client.get(f"/api/repositories/{repository.id}/knowledge-base/status").status_code == 401
    assert client.get(f"/api/repositories/{repository.id}/knowledge-base/status", headers=other_headers).status_code == 404
    response = client.get(f"/api/repositories/{repository.id}/knowledge-base/status", headers=headers)
    assert response.status_code == 200
    assert response.json["statistics"]["embedding_model"] == "qwen3-embedding:0.6b"


def test_build_route_requires_technical_analysis_and_starts_scoped_indexing(client, monkeypatch):
    user, headers = make_user(client)
    repository, _ = make_ingested_repository(user)
    starts = []
    monkeypatch.setattr("app.routes.knowledge_routes.start_knowledge_build",
        lambda app, build_id: starts.append(build_id))
    response = client.post(f"/api/repositories/{repository.id}/knowledge-base/build", headers=headers, json={})
    assert response.status_code == 202
    build = KnowledgeBaseBuild.query.one()
    assert build.commit_sha == "rag-commit"
    assert build.embedding_model == "qwen3-embedding:0.6b"
    assert starts == [build.id]


def test_build_route_rejects_embedding_dimensions_that_do_not_match_schema(client, app):
    user, headers = make_user(client, "dimension-check@example.com")
    repository, _ = make_ingested_repository(user)
    app.config["RAG_EMBEDDING_DIMENSIONS"] = 2560
    response = client.post(f"/api/repositories/{repository.id}/knowledge-base/build", headers=headers, json={})
    assert response.status_code == 503
    assert "do not match the database vector column" in response.json["message"]
    assert KnowledgeBaseBuild.query.count() == 0


def test_partial_rate_limit_resumes_after_restart_without_regenerating_saved_vectors(app, monkeypatch):
    with app.app_context():
        user = User(full_name="Resume Owner", email="resume-rag@example.com")
        user.set_password("Password123!")
        db.session.add(user)
        db.session.commit()
        repository, technical = make_ingested_repository(user)
        files = [ImportedRepositoryFile(repository_import_id=repository.id, path=f"src/file{index}.py",
            file_name=f"file{index}.py", file_extension=".py", language="Python", sha256=str(index),
            github_blob_sha=str(index), size_bytes=4, content="pass", branch_name="main", commit_sha="rag-commit")
            for index in range(2)]
        functional = FunctionalAnalysis(repository_import_id=repository.id, technical_analysis_id=technical.id,
            commit_sha="rag-commit", branch_name="main", version=1, status="completed")
        db.session.add_all([*files, functional])
        build = KnowledgeBaseBuild(repository_import_id=repository.id, created_by_user_id=user.id,
            technical_analysis_id=technical.id, functional_analysis_id=functional.id, branch_name="main",
            commit_sha="rag-commit", version=1, embedding_model="qwen3-embedding:0.6b", embedding_dimensions=1024,
            reranker_model="Qwen3-Reranker-4B", status="queued", stage="queued")
        db.session.add(build)
        db.session.commit()
        app.config.update(RAG_EMBEDDING_PROVIDER="ollama", RAG_EMBEDDING_MODEL="qwen3-embedding:0.6b",
            RAG_EMBEDDING_DIMENSIONS=1024, RAG_VECTOR_DIMENSIONS=1024,
            OLLAMA_EMBEDDING_BATCH_SIZE=1, RAG_EMBEDDING_BATCH_SIZE=1,
            RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS=0)
        candidates = []
        for index in range(2):
            content = f"source chunk {index}"
            candidates.append({"key": f"file{index}", "parent_ref": None, "file_path": f"src/file{index}.py",
                "chunk_type": "file_section", "entity_name": None, "module_id": None, "start_line": 1, "end_line": 1,
                "content_hash": hashlib.sha256(content.encode()).hexdigest(), "original_content": content,
                "search_text": content, "metadata": {}, "embedding_status": "pending"})
        monkeypatch.setattr("app.services.knowledge_base_service.build_chunk_candidates",
            lambda *args, **kwargs: {"chunks": candidates, "source_count": 2, "functional_count": 0, "skipped_secret_files": 0})
        calls = []
        vector = [0.1] * 1024

        def first_attempt(texts, **_kwargs):
            calls.append(texts[0])
            if len(calls) == 1:
                return [vector]
            raise ModelProviderError("rate limited", rate_limited=True, quota_scope="minute", retry_after=60)

        monkeypatch.setattr("app.services.knowledge_base_service.embed_texts", first_attempt)
        build_id = build.id
        _run_build(app, build_id)
        db.session.expire_all()
        rows = RepositoryKnowledgeChunk.query.filter_by(repository_import_id=repository.id).order_by(RepositoryKnowledgeChunk.file_path).all()
        assert [row.embedding_status for row in rows] == ["completed", "rate_limited"]
        assert rows[0].embedding == vector
        assert db.session.get(KnowledgeBaseBuild, build_id).status == "paused"
        assert not _build_ready(db.session.get(KnowledgeBaseBuild, build_id))

        # A process restart leaves a processing lease behind. Once expired, the
        # same build can claim it and only process the unfinished chunk.
        resumed = db.session.get(KnowledgeBaseBuild, build_id)
        resumed.status, resumed.stage = "processing", "generating_embeddings"
        resumed.worker_token = "old-worker"
        resumed.worker_lease_expires_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
        rows[1].embedding_status = "processing"
        db.session.commit()
        retry_calls = []
        monkeypatch.setattr("app.services.knowledge_base_service.embed_texts",
            lambda texts, **_kwargs: (retry_calls.append(texts[0]) or [vector]))

        _run_build(app, build_id)
        db.session.expire_all()
        rows = RepositoryKnowledgeChunk.query.filter_by(repository_import_id=repository.id).order_by(RepositoryKnowledgeChunk.file_path).all()
        assert retry_calls == ["source chunk 1"]
        assert [row.embedding_status for row in rows] == ["completed", "completed"]
        assert db.session.get(KnowledgeBaseBuild, build_id).status == "completed"
        assert _build_ready(db.session.get(KnowledgeBaseBuild, build_id))


def test_database_build_claim_prevents_two_workers_from_claiming_same_build(app):
    with app.app_context():
        user = User(full_name="Lock Owner", email="lock-rag@example.com")
        user.set_password("Password123!")
        db.session.add(user)
        db.session.commit()
        repository, _ = make_ingested_repository(user)
        build = KnowledgeBaseBuild(repository_import_id=repository.id, created_by_user_id=user.id,
            branch_name="main", commit_sha="rag-commit", version=1,
            embedding_model="qwen3-embedding:0.6b", embedding_dimensions=1024,
            reranker_model="Qwen3-Reranker-4B", status="queued")
        db.session.add(build)
        db.session.commit()

        assert _claim_build(build.id, "worker-one") is True
        assert _claim_build(build.id, "worker-two") is False
        db.session.refresh(build)
        assert build.worker_token == "worker-one"


def test_retrieval_metrics_measure_path_recall_precision_mrr_and_citations():
    dataset = [{"question": "how?", "relevant_paths": ["src/tasks.py"]}]
    results = [{"file_path": "src/tasks.py", "start_line": 2, "end_line": 4}]
    report = score_retrieval(dataset, lambda _question: results, k=1, file_lookup={"src/tasks.py": 4})
    assert report["recall_at_1"] == 1
    assert report["precision_at_1"] == 1
    assert report["mrr"] == 1
    assert report["citation_source_accuracy"] == 1
