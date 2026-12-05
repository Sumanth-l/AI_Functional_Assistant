import hashlib
from types import SimpleNamespace

from sqlalchemy import text

from app.extensions import db
from app.models import (FunctionalAnalysis, FunctionalModuleRelationship, KnowledgeBaseBuild,
    RepositoryAnalysis, RepositoryKnowledgeChunk, RepositoryImport, RepositoryModule, User)
from app.services.hybrid_retrieval_service import (evaluate_evidence, reciprocal_rank_fusion,
    workflow_evidence_gaps)
from app.services.context_reconstruction_service import reconstruct_context
from app.services.keyword_search_service import keyword_search
from app.services.query_understanding_service import understand_query
from app.services.retrieval_utils import are_near_duplicate_documents, deduplicate_document_candidates


AUTH_QUESTIONS = (
    "Explain the complete user registration and login workflow.",
    "How does token refresh work?",
    "What happens when a user logs out?",
)


def test_chatbot_auth_questions_expand_across_authentication_layers():
    registration = understand_query(AUTH_QUESTIONS[0])
    refresh = understand_query(AUTH_QUESTIONS[1])
    logout = understand_query(AUTH_QUESTIONS[2])

    assert registration["category"] == "authentication"
    assert {"authentication", "workflow_execution"}.issubset(registration["intents"])
    assert any("password" in query and "hashing" in query for query in registration["queries"])
    assert any(all(term in query for term in ("controller", "service", "validation", "database"))
               for query in registration["queries"])
    assert any("refresh token" in query for query in refresh["queries"])
    assert any("logout" in query and "clear cookie" in query for query in logout["queries"])


def test_non_auth_intents_expand_without_auth_terms():
    workflow = understand_query("How does a notification move from a user action to delivery?")
    permissions = understand_query("Who can access restricted records?")
    rules = understand_query("Which validation rules constrain a submitted request?")
    impact = understand_query("What is the impact of adding an external payment integration?")
    generic = understand_query("Which database relationships connect the main records?")

    assert "workflow_execution" in workflow["intents"]
    assert any("API client request route handler controller service" in q for q in workflow["queries"])
    assert permissions["category"] == "permissions"
    assert any("access control policy guard middleware" in q for q in permissions["queries"])
    assert "business_rules" in rules["intents"]
    assert any("constraints eligibility limits" in q for q in rules["queries"])
    assert impact["category"] == "enhancement_impact"
    assert any("affected components modules dependencies" in q for q in impact["queries"])
    assert generic["category"] == "database_relationships"
    assert "authentication" not in generic["intents"]


def test_module_inventory_question_gets_inventory_intent():
    result = understand_query("what are the different modules are there in this application")
    assert result["category"] == "module_inventory"
    assert "module inventory" in " ".join(result["queries"]).casefold()


def test_module_inventory_uses_exact_commit_analysis_and_deduplicates_names(app):
    from app.models import FunctionalFeature
    from app.services.module_inventory_service import get_module_inventory, format_module_inventory_answer

    with app.app_context():
        user = User(full_name="Module Owner", email="module-owner@example.com")
        user.set_password("Password123!")
        db.session.add(user)
        db.session.flush()
        repository, build = _make_repository(user, "module-inventory")
        technical = RepositoryAnalysis(repository_import_id=repository.id,
            project_id=repository.project_id, commit_sha=build.commit_sha,
            branch_name=build.branch_name, status="completed")
        db.session.add(technical)
        db.session.flush()
        build.technical_analysis_id = technical.id
        functional = FunctionalAnalysis(repository_import_id=repository.id,
            project_id=repository.project_id, technical_analysis_id=technical.id,
            commit_sha=build.commit_sha, branch_name=build.branch_name, status="completed")
        db.session.add(functional)
        db.session.flush()
        build.functional_analysis_id = functional.id
        auth_backend = RepositoryModule(analysis_id=technical.id,
            repository_import_id=repository.id, project_id=repository.project_id,
            commit_sha=build.commit_sha, module_key="backend/src/modules/auth",
            name="Authentication", evidence_files=["backend/src/modules/auth/auth.controller.ts"])
        auth_frontend = RepositoryModule(analysis_id=technical.id,
            repository_import_id=repository.id, project_id=repository.project_id,
            commit_sha=build.commit_sha, module_key="frontend/src/features/auth",
            name="authentication", evidence_files=["frontend/src/features/auth/LoginForm.tsx"])
        chatbot = RepositoryModule(analysis_id=technical.id,
            repository_import_id=repository.id, project_id=repository.project_id,
            commit_sha=build.commit_sha, module_key="backend/src/modules/chatbot",
            name="Chatbot", evidence_files=["backend/src/modules/chatbot/reply.service.ts"])
        agent_docs = RepositoryModule(analysis_id=technical.id,
            repository_import_id=repository.id, project_id=repository.project_id,
            commit_sha=build.commit_sha, module_key=".agents/guide",
            name="Guide", evidence_files=[".agents/guide/README.md"])
        migration = RepositoryModule(analysis_id=technical.id,
            repository_import_id=repository.id, project_id=repository.project_id,
            commit_sha=build.commit_sha, module_key="prisma/migrations/2026_init",
            name="2026_init", evidence_files=["prisma/migrations/2026_init/migration.sql"])
        db.session.add_all([auth_backend, auth_frontend, chatbot, agent_docs, migration])
        db.session.flush()
        db.session.add(FunctionalFeature(analysis_id=functional.id,
            repository_import_id=repository.id, project_id=repository.project_id,
            commit_sha=build.commit_sha, module_id=auth_backend.id, feature_key="login",
            name="Login", description="Sign in", evidence_status="confirmed"))
        # Same repository but a different commit must never leak into this answer.
        other_commit_module = RepositoryModule(analysis_id=technical.id,
            repository_import_id=repository.id, project_id=repository.project_id,
            commit_sha="another-commit", module_key="src/payments", name="Payments",
            evidence_files=["src/payments/payments.ts"])
        db.session.add(other_commit_module)
        db.session.commit()

        inventory = get_module_inventory(repository, build)
        names = [item["entity_name"] for item in inventory]
        answer = format_module_inventory_answer(inventory)

        assert names == ["Authentication", "Chatbot"]
        assert "Login" in answer
        assert "Guide" not in answer and "2026_init" not in answer and "Payments" not in answer
        assert all(item["commit_sha"] == build.commit_sha for item in inventory)


def test_module_inventory_retrieval_does_not_call_embedding_or_keyword_search(app, monkeypatch):
    from app.services.hybrid_retrieval_service import search_knowledge_base

    with app.app_context():
        repository = SimpleNamespace(id=41, project_id=6)
        build = SimpleNamespace(embedding_model="cloudflare-model", branch_name="main", commit_sha="snapshot")
        evidence = [{"id": "module-inventory:1", "repository_import_id": 41,
            "project_id": 6, "branch_name": "main", "commit_sha": "snapshot",
            "file_path": "src/features/accounts", "chunk_type": "module_inventory",
            "entity_name": "Accounts", "original_content": "Analyzed application module: Accounts.",
            "metadata": {"verified_features": ["Register", "Login"]},
            "evidence_strength": "sufficient", "evidence_gaps": []}]
        monkeypatch.setattr("app.services.hybrid_retrieval_service.get_module_inventory", lambda *_: evidence)
        monkeypatch.setattr("app.services.hybrid_retrieval_service.embed_texts",
            lambda *_a, **_kw: pytest.fail("module inventory should not require embeddings"))
        monkeypatch.setattr("app.services.hybrid_retrieval_service.keyword_search",
            lambda *_a, **_kw: pytest.fail("module inventory should use analysis records"))

        result = search_knowledge_base(repository, build,
            "what are the different modules are there in this application")

        assert result["query_category"] == "module_inventory"
        assert result["retrieval_mode"] == "analysis_records"
        assert "**Accounts** — Register, Login" in result["answer"]
        assert result["results"] == evidence
        assert result["insufficient_evidence"] is False


def test_natural_language_messaging_question_expands_to_code_identifiers():
    result = understand_query("Explain how a user sends a message to another user in real time.")
    expansion = " ".join(result["queries"]).casefold()

    assert "sendmessage" in expansion
    assert "socket.emit" in expansion
    assert "socket.on" in expansion
    assert "newmessage" in expansion
    assert "message" in expansion and "model" in expansion
    assert "recipient" in expansion and "sender" in expansion


def test_keyword_search_matches_exact_camel_case_identifier_and_prefers_source(app):
    with app.app_context():
        user = User(full_name="Identifier Owner", email="identifier@example.com")
        user.set_password("Password123!")
        db.session.add(user)
        db.session.flush()
        repository, build = _make_repository(user, "identifier-search")
        generic = _add_chunk(build, path="docs/workflow.md", chunk_type="file_section",
            text="The workflow explains how a user performs an action and gets a response." * 4)
        implementation = _add_chunk(build, path="src/chat/sendMessage.ts", chunk_type="function",
            text="export async function sendMessage(recipientId, content) { return messageController.sendMessage(recipientId, content); }")
        db.session.commit()

        results = keyword_search(repository.id, "main", "query-commit", "test-embedding",
            "How does sendMessage work?", 5, ["workflow_execution"])

        assert results[0]["chunk"].id == implementation.id
        assert generic.id not in {row["chunk"].id for row in results[:1]}


def test_evidence_gate_rejects_generic_route_but_accepts_relevant_partial_code():
    from app.services.hybrid_retrieval_service import evaluate_evidence

    question = "Explain how a user sends a message to another user in real time."
    variants = understand_query(question)["queries"]
    generic = {"file_path": "src/routes/common.js", "chunk_type": "api_route",
        "original_content": "A protected route receives a request and returns a response.",
        "retrieval_relationship": "direct_match", "keyword_score": 3.0}
    relevant = {"file_path": "src/messages/message.controller.js", "chunk_type": "controller",
        "original_content": "sendMessage saves the message and emits newMessage to the recipient socket.",
        "retrieval_relationship": "direct_match", "keyword_score": 3.0}

    assert evaluate_evidence(question, variants, [generic]) == "weak"
    assert evaluate_evidence(question, variants, [relevant]) in {"strong", "partial"}


def test_complete_workflow_reports_uncovered_requested_layers():
    question = ("Explain the complete real-time messaging flow from the frontend through the backend "
        "and Socket.IO to the receiving user, and how messages are stored in the database.")
    hits = [
        {"file_path": "frontend/src/Chat.jsx", "chunk_type": "react_component",
            "original_content": "The frontend sends a message through the API client."},
        {"file_path": "backend/src/routes/message.js", "chunk_type": "api_route",
            "original_content": "The backend route forwards the request to a controller."},
        {"file_path": "backend/src/socket.js", "chunk_type": "service",
            "original_content": "socket.emit('newMessage') and socket.on('newMessage') deliver the message to a recipient."},
    ]

    assert workflow_evidence_gaps(question, hits) == ["database_persistence"]
    hits.append({"file_path": "backend/src/models/message.model.js", "chunk_type": "database_model",
        "original_content": "The message model stores sender and recipient fields."})
    assert workflow_evidence_gaps(question, hits) == []


def test_reconstruct_context_selects_related_layers_and_enforces_token_budget(app):
    from app.services.chunking_service import estimate_tokens

    with app.app_context():
        user = User(full_name="Context Owner", email="context@example.com")
        user.set_password("Password123!")
        db.session.add(user)
        db.session.flush()
        repository, build = _make_repository(user, "context-search")
        technical = RepositoryAnalysis(repository_import_id=repository.id, commit_sha=build.commit_sha,
            branch_name=build.branch_name, status="completed")
        db.session.add(technical)
        db.session.flush()
        analysis = FunctionalAnalysis(repository_import_id=repository.id, technical_analysis_id=technical.id,
            commit_sha=build.commit_sha, branch_name=build.branch_name, status="completed")
        db.session.add(analysis)
        db.session.flush()
        build.functional_analysis_id = analysis.id
        frontend = RepositoryModule(analysis_id=technical.id, repository_import_id=repository.id,
            commit_sha=build.commit_sha, module_key="frontend", name="Frontend")
        messaging = RepositoryModule(analysis_id=technical.id, repository_import_id=repository.id,
            commit_sha=build.commit_sha, module_key="messaging", name="Messaging")
        db.session.add_all([frontend, messaging])
        db.session.flush()
        direct = _add_chunk(build, path="src/MessageInput.jsx", chunk_type="react_component",
            text="MessageInput submitMessage sends content to the chat store.")
        direct.module_id = frontend.id
        sibling = _add_chunk(build, path="src/MessageInput.jsx", chunk_type="function",
            text="validateMessage rejects empty content before submitMessage.")
        sibling.module_id = frontend.id
        parent = _add_chunk(build, path="src/MessageInput.jsx", chunk_type="file_context",
            text="The messaging screen provides a message input and send action.")
        db.session.flush()
        direct.parent_chunk_id = parent.id
        related = _add_chunk(build, path="server/socket.js", chunk_type="service",
            text="socket.emit('newMessage', savedMessage) sends the persisted message to its recipient.")
        related.module_id = messaging.id
        old_commit = _add_chunk(build, path="old/socket.js", chunk_type="service",
            text="socket.emit newMessage old commit messaging.", commit="old-commit")
        old_commit.module_id = messaging.id
        db.session.add(FunctionalModuleRelationship(analysis_id=analysis.id,
            repository_import_id=repository.id, commit_sha=build.commit_sha,
            source_module_id=frontend.id, target_module_id=messaging.id,
            relationship_type="calls", evidence=[{"file_path": "src/MessageInput.jsx"}]))
        db.session.commit()

        app.config.update(RAG_CONTEXT_DIRECT_CHUNK_COUNT=1, RAG_CONTEXT_SAME_FILE_MAX_EXTRA=1)
        context = reconstruct_context(build, [{"chunk": direct, "keyword_score": 3.0}], max_chunks=5,
            max_tokens=300, question="How does a message get sent?", intents=["workflow_execution"],
            query_variants=["message send socket emit recipient"])
        paths = [item["file_path"] for item in context]

        assert paths[0] == "src/MessageInput.jsx"
        assert "server/socket.js" in paths
        assert "old/socket.js" not in paths
        assert any(item["retrieval_relationship"] == "same_file_relevance" for item in context)
        assert any(item["retrieval_relationship"] == "hierarchical_parent" for item in context)

        clipped = reconstruct_context(build, [{"chunk": direct}], max_chunks=2, max_tokens=8,
            question="How does a message get sent?")
        assert clipped
        assert all(estimate_tokens(item["original_content"]) <= 8 for item in clipped)


def test_near_duplicate_document_filter_preserves_distinct_source_chunks():
    repeated_text = ("The application validates account registration and stores user records with email, "
        "password, credentials, session, token, security, persistence, routes, handlers, services, "
        "database, forms, request, response, status, profile, identity, access, role, policy, "
        "workflow, recovery, verification, notification, configuration, and audit details.")
    duplicate_a = SimpleNamespace(id=1, file_path=".agents/guide.md", original_content=repeated_text,
        search_text=repeated_text, chunk_type="file_section")
    duplicate_b = SimpleNamespace(id=2, file_path=".claude/guide.md", original_content=repeated_text + " Extra wording.",
        search_text=repeated_text + " Extra wording.", chunk_type="file_section")
    source_a = SimpleNamespace(id=3, file_path="src/auth.ts", original_content=repeated_text,
        search_text=repeated_text, chunk_type="function")
    source_b = SimpleNamespace(id=4, file_path="src/auth-copy.ts", original_content=repeated_text,
        search_text=repeated_text, chunk_type="function")

    assert are_near_duplicate_documents(duplicate_a, duplicate_b)
    candidates = [{"chunk": item, "rank": rank} for rank, item in enumerate(
        [duplicate_a, duplicate_b, source_a, source_b], start=1)]
    assert [item["chunk"].id for item in deduplicate_document_candidates(candidates)] == [1, 3, 4]


def _make_repository(user, name="query-search"):
    repository = RepositoryImport(connected_by_user_id=user.id, github_owner="example", repository_name=name,
        github_repository_id=79123 if name == "query-search" else 79124,
        repository_url=f"https://github.com/example/{name}", selected_branch="main", default_branch="main",
        latest_commit_sha="query-commit", last_imported_commit_sha="query-commit", visibility="public",
        import_status="completed", ingestion_status="completed")
    db.session.add(repository)
    db.session.flush()
    build = KnowledgeBaseBuild(repository_import_id=repository.id, branch_name="main", commit_sha="query-commit",
        version=1, embedding_model="test-embedding", embedding_dimensions=1024,
        reranker_model="test-reranker", status="completed")
    db.session.add(build)
    db.session.flush()
    return repository, build


def _add_chunk(build, *, path, chunk_type, text, branch="main", commit="query-commit", model="test-embedding"):
    chunk = RepositoryKnowledgeChunk(build_id=build.id, repository_import_id=build.repository_import_id,
        branch_name=branch, commit_sha=commit, project_id=build.project_id, file_path=path, chunk_type=chunk_type,
        entity_name=None, content_hash=hashlib.sha256((path + text).encode()).hexdigest(), embedding_model=model,
        embedding_status="pending", original_content=text, search_text=f"{path} {chunk_type} {text}", metadata_json={})
    db.session.add(chunk)
    return chunk


def test_keyword_search_promotes_source_and_deduplicates_noise_without_crossing_scope(app):
    with app.app_context():
        user = User(full_name="Query Owner", email="query-search@example.com")
        user.set_password("Password123!")
        db.session.add(user)
        db.session.flush()
        repository, build = _make_repository(user)
        duplicate = "Registration and login workflow for a user account with password validation. " * 6
        for directory in (".agents", ".claude", ".cursor", ".devin"):
            _add_chunk(build, path=f"{directory}/guide.md", chunk_type="file_section", text=duplicate)
        source = _add_chunk(build, path="src/auth/session.ts", chunk_type="authentication",
            text="Register a user account after validating the email and hashing the password. "
                 "Login verifies the password and issues an access token and refresh token.")
        notification_source = _add_chunk(build, path="src/notifications/dispatcher.ts", chunk_type="service",
            text="The notification dispatcher receives a delivery event, selects the configured channel, "
                 "sends the notification, and records the provider response.")
        other_branch = _add_chunk(build, path="src/auth/other.ts", chunk_type="authentication",
            text="Register a user account after validating the email and hashing the password.", branch="develop")
        other_commit = _add_chunk(build, path="src/auth/old.ts", chunk_type="authentication",
            text="Register a user account after validating the email and hashing the password.", commit="old-commit")
        other_model = _add_chunk(build, path="src/auth/wrong-model.ts", chunk_type="authentication",
            text="Register a user account after validating the email and hashing the password.", model="other-model")
        db.session.commit()

        query = "Explain the complete user registration and login workflow."
        understood = understand_query(query)
        results = keyword_search(repository.id, "main", "query-commit", "test-embedding", query, 5,
            understood["intents"])

        assert results[0]["chunk"].id == source.id
        assert len([item for item in results if item["chunk"].file_path.endswith("guide.md")]) <= 1
        assert {item["chunk"].repository_import_id for item in results} == {repository.id}
        assert all(item["chunk"].branch_name == "main" for item in results)
        assert all(item["chunk"].commit_sha == "query-commit" for item in results)
        assert all(item["chunk"].embedding_model == "test-embedding" for item in results)
        assert other_branch.id not in {item["chunk"].id for item in results}
        assert other_commit.id not in {item["chunk"].id for item in results}
        assert other_model.id not in {item["chunk"].id for item in results}

        generic_query = "How does a notification move from an event to delivery?"
        generic_understood = understand_query(generic_query)
        generic_results = keyword_search(repository.id, "main", "query-commit", "test-embedding",
            generic_query, 3, generic_understood["intents"])
        assert "authentication" not in generic_understood["intents"]
        assert generic_results[0]["chunk"].id == notification_source.id


def test_rrf_merges_repeated_document_evidence_but_preserves_hybrid_source_hits():
    duplicate_a = SimpleNamespace(id=10, file_path="docs/guide.md", original_content=" ".join(["repeatable documentation content"] * 30), chunk_type="file_section")
    duplicate_b = SimpleNamespace(id=11, file_path=".agents/guide.md", original_content=" ".join(["repeatable documentation content"] * 30), chunk_type="file_section")
    source = SimpleNamespace(id=12, file_path="src/auth.ts", original_content="source evidence", chunk_type="function")

    ranked = reciprocal_rank_fusion(
        [[{"chunk": duplicate_a, "rank": 1, "dense_distance": 0.1}, {"chunk": source, "rank": 2, "dense_distance": 0.2}]],
        [[{"chunk": duplicate_b, "rank": 1, "keyword_score": 2.0}, {"chunk": source, "rank": 3, "keyword_score": 1.0}]],
    )

    assert len([item for item in ranked if item["chunk"].id in {10, 11}]) == 1
    assert any(item["chunk"].id == source.id for item in ranked)
    assert ranked[0]["rrf_score"] > 0


def test_hybrid_retrieval_uses_both_sources_and_reports_mode(app, monkeypatch):
    from app.services.hybrid_retrieval_service import search_knowledge_base

    with app.app_context():
        app.config.update(RAG_EMBEDDING_PROVIDER="cloudflare", RAG_RERANK_CANDIDATE_COUNT=10,
            RAG_FINAL_CONTEXT_COUNT=8, RAG_CONTEXT_MAX_TOKENS=3000)
        repository = SimpleNamespace(id=42, project_id=8)
        build = SimpleNamespace(embedding_model="cloudflare-model", branch_name="main", commit_sha="c1")
        source = SimpleNamespace(id=901, file_path="src/messages/message.controller.js",
            chunk_type="controller", entity_name="sendMessage", original_content=
            "sendMessage saves a message and emits newMessage to its recipient.")
        monkeypatch.setattr("app.services.hybrid_retrieval_service.embedding_is_configured", lambda: True)
        monkeypatch.setattr("app.services.hybrid_retrieval_service.embed_texts", lambda *_a, **_kw: [[0.1] * 1024])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.dense_search", lambda *_a: [
            {"chunk": source, "dense_distance": 0.1, "rank": 1}])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.keyword_search", lambda *_a, **_kw: [
            {"chunk": source, "keyword_score": 4.0, "rank": 1}])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.rerank_candidates",
            lambda _q, candidates: (candidates, {"used": False, "model": "none", "warning": None}))
        monkeypatch.setattr("app.services.hybrid_retrieval_service.reconstruct_context",
            lambda _b, rows, **_kw: [{"id": row["chunk"].id, "file_path": row["chunk"].file_path,
                "chunk_type": row["chunk"].chunk_type, "entity_name": row["chunk"].entity_name,
                "original_content": row["chunk"].original_content,
                "retrieval_relationship": "direct_match", "keyword_score": row.get("keyword_score"),
                "dense_distance": row.get("dense_distance")} for row in rows[:1]])
        def generate_after_releasing_read_transaction(_question, _evidence):
            assert not db.session().in_transaction()
            return "The system saves and emits the message."

        monkeypatch.setattr("app.services.hybrid_retrieval_service.generate_grounded_answer",
            generate_after_releasing_read_transaction)

        # Simulate the read transaction opened by the search route before
        # retrieval; it must not remain open while the answer model runs.
        db.session.execute(text("SELECT 1"))
        assert db.session().in_transaction()

        result = search_knowledge_base(repository, build, "How does sendMessage work?")

        assert result["retrieval_mode"] == "hybrid"
        assert result["insufficient_evidence"] is False
        assert result["evidence_strength"] == "strong"


def test_cloudflare_failure_reports_keyword_only_and_rejects_weak_hits(app, monkeypatch):
    from app.services.embedding_service import ModelProviderError
    from app.services.hybrid_retrieval_service import search_knowledge_base

    with app.app_context():
        app.config["RAG_EMBEDDING_PROVIDER"] = "cloudflare"
        repository = SimpleNamespace(id=43, project_id=8)
        build = SimpleNamespace(embedding_model="cloudflare-model", branch_name="main", commit_sha="c1")
        generic = SimpleNamespace(id=902, file_path="src/routes/common.js", chunk_type="api_route",
            entity_name="protected route", original_content="A protected route receives a request and returns a response.")
        monkeypatch.setattr("app.services.hybrid_retrieval_service.embedding_is_configured", lambda: True)
        monkeypatch.setattr("app.services.hybrid_retrieval_service.embed_texts",
            lambda *_a, **_kw: (_ for _ in ()).throw(ModelProviderError("Cloudflare proxy connection failed")))
        monkeypatch.setattr("app.services.hybrid_retrieval_service.keyword_search", lambda *_a, **_kw: [
            {"chunk": generic, "keyword_score": 3.0, "rank": 1}])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.rerank_candidates",
            lambda _q, rows: (rows, {"used": False, "model": "none", "warning": None}))
        monkeypatch.setattr("app.services.hybrid_retrieval_service.reconstruct_context",
            lambda _b, rows, **_kw: [{"id": row["chunk"].id, "file_path": row["chunk"].file_path,
                "chunk_type": row["chunk"].chunk_type, "original_content": row["chunk"].original_content,
                "retrieval_relationship": "direct_match", "keyword_score": row["keyword_score"]} for row in rows])
        monkeypatch.setattr("app.services.hybrid_retrieval_service.generate_grounded_answer",
            lambda *_a: pytest.fail("Weak evidence must not be sent to the answer model"))

        result = search_knowledge_base(repository, build,
            "Explain how a user sends a message to another user in real time.")

        assert result["retrieval_mode"] == "keyword_only"
        assert result["semantic_fallback_reason"] == "Cloudflare proxy connection failed"
        assert result["insufficient_evidence"] is True
        assert result["evidence_strength"] == "weak"
