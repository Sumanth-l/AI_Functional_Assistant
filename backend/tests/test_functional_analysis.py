from types import SimpleNamespace

from app.extensions import db
from app.models import FunctionalAnalysis, RepositoryAnalysis, RepositoryImport, User
from app.services.role_analysis_service import analyze_roles
from app.services.workflow_analysis_service import analyze_workflows


def make_owner(client):
    user = User(full_name="Functional Owner", email="functional@example.com")
    user.set_password("Password123!")
    db.session.add(user)
    db.session.commit()
    response = client.post("/api/auth/login", json={"email": user.email, "password": "Password123!"})
    return user, {"Authorization": f"Bearer {response.json['access_token']}"}


def test_start_functional_analysis_requires_auth_and_uses_current_ingested_commit(client, monkeypatch):
    user, headers = make_owner(client)
    repository = RepositoryImport(
        connected_by_user_id=user.id, github_owner="octocat", repository_name="sample",
        github_repository_id=98765, repository_url="https://github.com/octocat/sample",
        selected_branch="main", default_branch="main", latest_commit_sha="functional-commit",
        last_imported_commit_sha="functional-commit", visibility="public", import_status="completed",
        ingestion_status="completed",
    )
    db.session.add(repository)
    db.session.flush()
    technical = RepositoryAnalysis(repository_import_id=repository.id, commit_sha="functional-commit",
        branch_name="main", status="completed")
    db.session.add(technical)
    db.session.commit()
    starts = []
    monkeypatch.setattr("app.routes.functional_routes.start_functional_analysis",
                        lambda app, analysis_id: starts.append(analysis_id))

    assert client.post(f"/api/repositories/{repository.id}/functional-analysis").status_code == 401
    response = client.post(f"/api/repositories/{repository.id}/functional-analysis", headers=headers)

    assert response.status_code == 202
    analysis = FunctionalAnalysis.query.one()
    assert analysis.status == "queued"
    assert analysis.commit_sha == "functional-commit"
    assert starts == [analysis.id]
    assert client.get(f"/api/repositories/{repository.id}/functional-analysis", headers=headers).json["analysis"]["commit_sha"] == "functional-commit"


def test_workflow_keys_are_unique_when_several_routes_map_to_same_action():
    files = [SimpleNamespace(path="server/routes/taskRoute.js", content="")]
    endpoints = [
        {"method": "GET", "path": "/api/tasks/:id", "local_path": "/:id", "file_path": files[0].path,
         "line_start": 1, "line_end": 1, "evidence": [], "mount_evidence": []},
        {"method": "GET", "path": "/api/tasks/:taskId/history", "local_path": "/:taskId/history", "file_path": files[0].path,
         "line_start": 2, "line_end": 2, "evidence": [], "mount_evidence": []},
    ]

    workflows = analyze_workflows(files, [], endpoints, [])

    assert len(workflows) == 2
    assert len({item["workflow_key"] for item in workflows}) == 2


def test_role_analysis_does_not_invent_roles_when_source_has_no_role_checks():
    result = analyze_roles([SimpleNamespace(path="server/routes/tasks.js", content="router.get('/tasks', listTasks);\n")])

    assert result["roles"] == []
    assert result["role_finding"]["evidence_status"] == "possible_interpretation"
