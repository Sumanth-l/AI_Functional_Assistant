import hashlib
from types import SimpleNamespace

from app.extensions import db
from app.models import KnowledgeBaseBuild, RepositoryKnowledgeChunk, RepositoryImport, User
from app.services.hybrid_retrieval_service import reciprocal_rank_fusion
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
