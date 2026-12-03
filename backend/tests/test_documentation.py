from types import SimpleNamespace

import pytest

from app.extensions import db
from app.models import FunctionalAnalysis, RepositoryAnalysis, RepositoryImport, RepositoryProcessingRun, User
from app.services.documentation_service import generate_project_documentation


def _fixture():
    repository = SimpleNamespace(github_owner="example", repository_name="tasks",
        selected_branch="main")
    technical = SimpleNamespace(id=8, commit_sha="abc123", branch_name="main",
        technologies=[{"name": "React", "category": "Frontend", "evidence": []}])
    functional = SimpleNamespace(id=9, commit_sha="abc123", version=2,
        application_purpose="A task application supported by analyzed source evidence.",
        business_domain="Task management", overview_json={}, role_summary={}, feature_count=0,
        workflow_count=0)
    return repository, technical, functional


def test_generate_pdf_from_available_analysis_and_commit_metadata():
    repository, technical, functional = _fixture()
    pdf, filename = generate_project_documentation(repository=repository,
        technical_analysis=technical, functional_analysis=functional,
        generated_at=__import__("datetime").datetime(2026, 12, 3, tzinfo=__import__("datetime").timezone.utc))

    assert pdf.startswith(b"%PDF-")
    assert filename == "tasks-project-documentation.pdf"
    assert b"/Title" in pdf


def test_reject_analysis_from_a_different_commit():
    repository, technical, functional = _fixture()
    functional.commit_sha = "different-commit"

    with pytest.raises(ValueError, match="same repository commit"):
        generate_project_documentation(repository=repository,
            technical_analysis=technical, functional_analysis=functional)


def test_pdf_includes_workflow_database_evidence_and_verified_graph():
    repository, technical, functional = _fixture()
    module = SimpleNamespace(id=3, name="Task API", module_key="task-api",
        evidence_files=["server/tasks.py"])
    workflow = SimpleNamespace(name="Create task", description="Create a task record.",
        trigger="User submits the create form", evidence_status="confirmed", steps=[
            SimpleNamespace(step_order=1, actor_action="Submit task form", system_action="Send create request",
                api_endpoint="POST /tasks", evidence=[{"file_path": "client/task.ts", "line_start": 10, "line_end": 12}]),
            SimpleNamespace(step_order=2, actor_action="Receive response", system_action="Persist task data",
                api_endpoint=None, evidence=[{"file_path": "server/tasks.py", "line_start": 25, "line_end": 28}]),
        ])
    entities = [
        SimpleNamespace(name="Task", entity_type="database_model", file_path="schema.prisma",
            line_start=1, line_end=4, module_id=3, metadata_json={"schema_source": "prisma_schema"}),
        SimpleNamespace(name="Task.title", entity_type="database_field", file_path="schema.prisma",
            line_start=2, line_end=2, module_id=3, metadata_json={"type": "String", "required": True}),
        SimpleNamespace(name="Task.owner->User", entity_type="database_relationship", file_path="schema.prisma",
            line_start=3, line_end=3, module_id=3, metadata_json={"cardinality": "one_to_many"}),
    ]
    graph = {"nodes": {
        "m": {"name": "Task API"}, "r": {"name": "POST /tasks"},
        "s": {"name": "createTask"},
    }, "edges": [{"source": "m", "target": "r", "relationship_type": "module_contains_route",
        "verification_status": "verified", "evidence": [{"file_path": "server/routes.py", "line_start": 8}]}]}

    pdf, _ = generate_project_documentation(repository=repository,
        technical_analysis=technical, functional_analysis=functional, modules=[module],
        entities=entities, workflows=[workflow], dependency_graph=graph)

    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 2500


def test_authenticated_pdf_route_uses_ready_repository_commit(client):
    user = User(full_name="Documentation Owner", email="documentation@example.com")
    user.set_password("Password123!")
    db.session.add(user)
    db.session.commit()
    token = client.post("/api/auth/login", json={"email": user.email,
        "password": "Password123!"}).json["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    repository = RepositoryImport(connected_by_user_id=user.id, github_owner="example",
        repository_name="tasks", github_repository_id=12345,
        repository_url="https://github.com/example/tasks", selected_branch="main",
        default_branch="main", latest_commit_sha="doc-commit", last_imported_commit_sha="doc-commit",
        visibility="private", import_status="completed", ingestion_status="completed")
    db.session.add(repository)
    db.session.flush()
    technical = RepositoryAnalysis(repository_import_id=repository.id, project_id=None,
        commit_sha="doc-commit", branch_name="main", status="completed",
        technologies=[{"name": "React", "category": "Frontend"}])
    db.session.add(technical)
    db.session.flush()
    functional = FunctionalAnalysis(repository_import_id=repository.id, project_id=None,
        technical_analysis_id=technical.id, commit_sha="doc-commit", branch_name="main",
        status="completed", version=1, application_purpose="Manage tasks.", overview_json={})
    db.session.add(functional)
    db.session.add(RepositoryProcessingRun(repository_import_id=repository.id, project_id=None,
        created_by_user_id=user.id, commit_sha="doc-commit", branch_name="main", status="ready",
        current_stage="completed", stages_json={}))
    db.session.commit()

    documentation_url = f"/api/repositories/{repository.id}/documentation.pdf"
    preflight = client.options(documentation_url, headers={
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization",
    })
    assert preflight.status_code == 200
    assert "GET" in preflight.headers["Allow"]
    assert preflight.headers["Access-Control-Allow-Origin"] == "http://localhost:5173"
    assert client.get(documentation_url).status_code == 401
    response = client.get(documentation_url, headers=headers)
    assert response.status_code == 200
    assert response.mimetype == "application/pdf"
    assert response.data.startswith(b"%PDF-")
