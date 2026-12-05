from types import SimpleNamespace

from app.extensions import db
from app.models import (FunctionalAnalysis, FunctionalFeature, FunctionalWorkflow,
    ImportedRepositoryFile, RepositoryAnalysis, RepositoryImport, RepositoryKnowledgeChunk, RepositoryModule, User)
from app.services.application_context_service import get_application_context
from app.services.context_reconstruction_service import reconstruct_context
from app.services.chunking_service import estimate_tokens
from app.services.query_understanding_service import understand_query
from app.services.retrieval_utils import select_diverse_candidates


def test_query_plans_distinguish_broad_specific_and_enhancement():
    broad = understand_query("what future enhancements can be done for this application")
    login = understand_query("how does login work")
    architecture = understand_query("give an overview of the application architecture")
    inventory = understand_query("what are the main modules")

    assert broad["scope"] == "broad_overview"
    assert broad["intent"] == "enhancement_impact"
    assert broad["topic_terms"] == []
    assert broad["strategy"] == "structured_first_diverse_hybrid"
    assert not any("login" in query or "password" in query for query in broad["queries"])
    assert login["scope"] == "specific"
    assert "authentication" in login["intents"]
    assert any("password" in query for query in login["queries"])
    assert architecture["scope"] == "architecture"
    assert inventory["scope"] == "module_inventory"


def test_topic_terms_and_absent_topic_classification():
    absent = understand_query("how are payments refunded")
    assert absent["scope"] == "workflow"
    assert {"payments", "refunded"}.issubset(set(absent["topic_terms"]))


def test_diversity_caps_file_and_module_and_uses_mmr():
    vectors = [[1.0, 0.0, 0.0], [0.99, 0.01, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    rows = []
    for index, (module, path) in enumerate([
        (1, "auth/login.py"), (1, "auth/session.py"), (2, "tasks/task.py"), (3, "reports/report.py")]):
        chunk = SimpleNamespace(id=index, module_id=module, file_path=path,
            chunk_type="function", entity_name=str(index), embedding=vectors[index])
        rows.append({"chunk": chunk, "rrf_score": 1 / (index + 1)})
    selected = select_diverse_candidates(rows, max_count=4, max_per_file=1, max_per_module=1,
        min_modules=3, mmr_penalty=0.8)
    modules = [row["chunk"].module_id for row in selected]
    assert modules[:3] == [1, 2, 3]
    assert len(modules) == len(set(modules))


def _create_analysis_fixture():
    owner = User(full_name="Synthetic Owner", email="synthetic-retrieval@example.com")
    owner.set_password("SyntheticPass123!")
    db.session.add(owner)
    db.session.flush()
    repo = RepositoryImport(connected_by_user_id=owner.id, github_owner="sample", repository_name="synthetic",
        github_repository_id=888001, repository_url="https://github.com/sample/synthetic",
        selected_branch="main", default_branch="main", latest_commit_sha="commit-a",
        last_imported_commit_sha="commit-a", visibility="public", import_status="completed",
        ingestion_status="completed")
    db.session.add(repo)
    db.session.flush()
    technical = RepositoryAnalysis(repository_import_id=repo.id, project_id=None, commit_sha="commit-a",
        branch_name="main", status="completed", technologies=[{"name": "TypeScript", "file_path": "package.json", "line_start": 2}],
        file_results=[{"file_path": "src/reports/broken.ts", "status": "failed", "error": "parse error"}])
    db.session.add(technical)
    db.session.flush()
    modules = []
    for name, key, path in [("Auth", "src/auth", "src/auth/login.ts"),
            ("Tasks", "src/tasks", "src/tasks/task.ts"), ("Reports", "src/reports", "src/reports/report.ts")]:
        module = RepositoryModule(analysis_id=technical.id, repository_import_id=repo.id, project_id=None,
            commit_sha="commit-a", module_key=key, name=name, evidence_files=[{"file_path": path, "line_start": 1, "line_end": 12}])
        modules.append(module)
        db.session.add(module)
    db.session.flush()
    functional = FunctionalAnalysis(repository_import_id=repo.id, project_id=None,
        technical_analysis_id=technical.id, commit_sha="commit-a", branch_name="main", version=1,
        status="completed", application_purpose="Helps teams organize and track work.",
        overview_json={"evidence": [{"file_path": "README.md", "line_start": 1, "line_end": 8}]})
    db.session.add(functional)
    db.session.flush()
    for module, name, confidence, status in [(modules[0], "Sign in", 0.95, "confirmed"),
            (modules[1], "Create task", 0.62, "possible_interpretation"),
            (modules[2], "View reports", 0.91, "confirmed")]:
        db.session.add(FunctionalFeature(analysis_id=functional.id, repository_import_id=repo.id,
            project_id=None, commit_sha="commit-a", module_id=module.id, feature_key=name.casefold().replace(" ", "_"),
            name=name, description=f"Evidence-backed {name.lower()} capability.", user_actions=[name],
            evidence=[{"file_path": module.evidence_files[0]["file_path"], "line_start": 4, "line_end": 10}],
            evidence_status=status, confidence=confidence))
    db.session.add(FunctionalWorkflow(repository_import_id=repo.id, project_id=None, commit_sha="commit-a",
        module_id=modules[1].id, analysis_id=functional.id, workflow_key="task_create", name="Task creation",
        description="Task creation trace.", trigger="User submits a task", evidence_status="partial",
        evidence=[{"file_path": "src/tasks/task.ts", "line_start": 15, "line_end": 24}]))
    for path in ("README.md", "src/auth/login.ts", "src/tasks/task.ts", "src/reports/report.ts"):
        db.session.add(ImportedRepositoryFile(repository_import_id=repo.id, project_id=None, path=path,
            file_name=path.rsplit("/", 1)[-1], sha256=(path.encode().hex()[:64]).ljust(64, "0"),
            size_bytes=10, content="synthetic", branch_name="main", commit_sha="commit-a"))
    db.session.commit()
    build = SimpleNamespace(repository_import_id=repo.id, project_id=None, branch_name="main",
        commit_sha="commit-a", embedding_model="test-model", technical_analysis_id=technical.id,
        functional_analysis_id=functional.id)
    return repo, build


def test_application_context_returns_evidence_and_signals_scoped_to_commit(app):
    with app.app_context():
        repo, build = _create_analysis_fixture()
        context = get_application_context(repo, build, max_items=20, max_tokens=3000, include_signals=True)
        paths = {item["file_path"] for item in context if item.get("file_path")}
        signal_types = {item["metadata"].get("signal_type") for item in context}
        assert "README.md" in paths
        assert {"src/auth/login.ts", "src/tasks/task.ts", "src/reports/report.ts"}.issubset(paths)
        assert "incomplete_workflow" in signal_types
        assert "low_confidence_feature" in signal_types
        assert "parse_failure" in signal_types
        assert "capability_not_found" in signal_types
        assert all(item["commit_sha"] == "commit-a" for item in context)
        assert all(item.get("chunk_type") for item in context)
        workflow_gap = next(item for item in context if item["metadata"].get("signal_type") == "incomplete_workflow")
        assert workflow_gap["metadata"]["source_references"][0] == {
            "file_path": "src/tasks/task.ts", "start_line": 15, "end_line": 24}
        assert all(estimate_tokens(item["original_content"]) <= 3000 for item in context)


def test_broad_context_does_not_expand_one_result_into_siblings_or_parents(app):
    with app.app_context():
        repository = SimpleNamespace(id=31, project_id=2)
        build = SimpleNamespace(repository_import_id=31, project_id=2, branch_name="main",
            commit_sha="broad-context", embedding_model="test-model")
        direct = RepositoryKnowledgeChunk(id=1, build_id=1, repository_import_id=31, project_id=2,
            branch_name="main", commit_sha="broad-context", embedding_model="test-model",
            file_path="src/auth/login.ts", chunk_type="function", entity_name="login",
            original_content="Login verifies credentials.", search_text="login credentials",
            parent_chunk_id=2, module_id=1, start_line=1, end_line=2, content_hash="x" * 64,
            embedding_status="completed", metadata_json={})
        context = reconstruct_context(build, [{"chunk": direct}], max_chunks=5, max_tokens=200,
            question="What future improvements can be made?", broad_scope=True)
        assert len(context) == 1
        assert context[0]["retrieval_relationship"] == "direct_match"


def test_specific_retrieval_relevance_gate_rejects_unrelated_hits(app, monkeypatch):
    from app.services.hybrid_retrieval_service import search_knowledge_base

    with app.app_context():
        app.config.update(RAG_EMBEDDING_PROVIDER="cloudflare", RAG_RETRIEVAL_DEBUG=False,
            RAG_RERANK_CANDIDATE_COUNT=10, RAG_FINAL_CONTEXT_COUNT=8, RAG_CONTEXT_MAX_TOKENS=3000)
        repository = SimpleNamespace(id=941, project_id=17)
        build = SimpleNamespace(embedding_model="test-model", branch_name="main", commit_sha="payment-test")
        unrelated = SimpleNamespace(id=991, file_path="src/auth/login.ts", chunk_type="function",
            entity_name="login", original_content="Users can sign in and receive an access token.", search_text="login sign in")
        monkeypatch.setattr("app.services.hybrid_retrieval_service.embedding_is_configured", lambda: False)
        monkeypatch.setattr("app.services.hybrid_retrieval_service.keyword_search", lambda *_a, **_kw: [
            {"chunk": unrelated, "keyword_score": 0.5, "rank": 1}])
        result = search_knowledge_base(repository, build, "how are payments refunded")
        assert result["retrieval_status"] == "no_relevant_evidence"
        assert result["results"] == []


def test_broad_enhancement_search_combines_structured_and_diverse_module_evidence(app, monkeypatch):
    from app.services.hybrid_retrieval_service import search_knowledge_base

    with app.app_context():
        repo, build = _create_analysis_fixture()
        app.config.update(RAG_EMBEDDING_PROVIDER="cloudflare", RAG_RERANK_CANDIDATE_COUNT=12,
            RAG_DENSE_CANDIDATE_COUNT=12, RAG_KEYWORD_CANDIDATE_COUNT=12,
            RAG_FINAL_CONTEXT_COUNT=8, RAG_CONTEXT_MAX_TOKENS=3000, RAG_RETRIEVAL_DEBUG=False)
        build.embedding_model = "test-model"
        chunks = [SimpleNamespace(id=100 + index, module_id=index + 1, file_path=path,
            chunk_type="service", entity_name=entity, original_content=content,
            search_text=content, embedding=None)
            for index, (path, entity, content) in enumerate([
                ("src/auth/auth.ts", "authenticate", "Authentication service verifies credentials and issues a session."),
                ("src/tasks/tasks.ts", "createTask", "Task service creates and assigns work items."),
                ("src/reports/reports.ts", "buildReport", "Reports summarize task status and activity.")])]
        monkeypatch.setattr("app.services.hybrid_retrieval_service.embedding_is_configured", lambda: False)
        monkeypatch.setattr("app.services.hybrid_retrieval_service.keyword_search", lambda *_a, **_kw: [
            {"chunk": chunk, "keyword_score": 1.5, "rank": index + 1} for index, chunk in enumerate(chunks)])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.rerank_candidates",
            lambda _q, rows: (rows, {"used": False, "model": "none", "warning": None}))
        monkeypatch.setattr("app.services.hybrid_retrieval_service.reconstruct_context",
            lambda _b, rows, **_kw: [{"id": row["chunk"].id, "file_path": row["chunk"].file_path,
                "module_id": row["chunk"].module_id, "chunk_type": row["chunk"].chunk_type,
                "entity_name": row["chunk"].entity_name, "original_content": row["chunk"].original_content,
                "retrieval_relationship": "direct_match"} for row in rows])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.generate_grounded_answer",
            lambda _q, _items: "The analysis includes authentication, task management, and reports.")

        result = search_knowledge_base(repo, build,
            "what future enhancements can be done for this application")
        results = result["results"]
        modules = {item.get("metadata", {}).get("module_name") or item.get("module_id") for item in results
            if item.get("module_id") is not None}
        assert result["retrieval_plan"]["scope"] == "broad_overview"
        assert {1, 2, 3}.issubset(modules)
        enhancement_item = next(item for item in results
            if item.get("metadata", {}).get("signal_type") == "enhancement_signals")
        signal_types = {item["signal_type"] for item in enhancement_item["metadata"]["signals"]}
        assert "incomplete_workflow" in signal_types
        assert "low_confidence_feature" in signal_types
        assert "capability_not_found" in signal_types
        assert all(signal["source_references"] or signal["signal_type"] == "capability_not_found"
            for signal in enhancement_item["metadata"]["signals"])
        source_counts = {}
        for item in results:
            if item.get("retrieval_relationship") == "direct_match":
                source_counts[item["module_id"]] = source_counts.get(item["module_id"], 0) + 1
        assert max(source_counts.values()) <= app.config["RAG_BROAD_MAX_CHUNKS_PER_MODULE"]


def test_specific_login_query_keeps_authentication_evidence_at_top(app, monkeypatch):
    from app.services.hybrid_retrieval_service import search_knowledge_base

    with app.app_context():
        app.config.update(RAG_EMBEDDING_PROVIDER="cloudflare", RAG_RERANK_CANDIDATE_COUNT=10,
            RAG_FINAL_CONTEXT_COUNT=6, RAG_CONTEXT_MAX_TOKENS=2000)
        repository = SimpleNamespace(id=951, project_id=17)
        build = SimpleNamespace(embedding_model="test-model", branch_name="main", commit_sha="login-test")
        login = SimpleNamespace(id=1001, module_id=1, file_path="src/auth/login.ts", chunk_type="authentication",
            entity_name="login", original_content="Login verifies the password and issues an access token.", search_text="login password token")
        task = SimpleNamespace(id=1002, module_id=2, file_path="src/tasks/create.ts", chunk_type="service",
            entity_name="createTask", original_content="Create a task and assign an owner.", search_text="create task owner")
        monkeypatch.setattr("app.services.hybrid_retrieval_service.embedding_is_configured", lambda: False)
        monkeypatch.setattr("app.services.hybrid_retrieval_service.keyword_search", lambda *_a, **_kw: [
            {"chunk": login, "keyword_score": 4.0, "rank": 1}, {"chunk": task, "keyword_score": 1.0, "rank": 2}])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.rerank_candidates",
            lambda _q, rows: (rows, {"used": False, "model": "none", "warning": None}))
        monkeypatch.setattr("app.services.hybrid_retrieval_service.reconstruct_context",
            lambda _b, rows, **_kw: [{"id": row["chunk"].id, "file_path": row["chunk"].file_path,
                "chunk_type": row["chunk"].chunk_type, "entity_name": row["chunk"].entity_name,
                "original_content": row["chunk"].original_content, "retrieval_relationship": "direct_match"}
                for row in rows[:1]])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.generate_grounded_answer",
            lambda _q, _items: "Login verifies credentials and issues an access token.")
        result = search_knowledge_base(repository, build, "how does login work")
        assert result["retrieval_plan"]["scope"] == "specific"
        assert result["results"][0]["file_path"] == "src/auth/login.ts"

