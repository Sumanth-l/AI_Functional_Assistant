from types import SimpleNamespace

from app.extensions import db
from app.models import CodeEntity, ImportedRepositoryFile, RepositoryAnalysis, RepositoryImport, User
from app.services.repository_analysis_service import _parse_file, _run_analysis


def make_user(client, email="analysis@example.com"):
    user = User(full_name="Analysis User", email=email)
    user.set_password("Password123!")
    db.session.add(user)
    db.session.commit()
    response = client.post("/api/auth/login", json={"email": email, "password": "Password123!"})
    return user, {"Authorization": f"Bearer {response.json['access_token']}"}


def make_repository(user, commit="commit-analysis"):
    repository = RepositoryImport(
        connected_by_user_id=user.id, github_owner="octocat", repository_name="sample",
        github_repository_id=54321, repository_url="https://github.com/octocat/sample",
        selected_branch="main", default_branch="main", latest_commit_sha=commit,
        last_imported_commit_sha=commit, visibility="public", import_status="completed",
        ingestion_status="completed", file_count=2,
    )
    db.session.add(repository)
    db.session.commit()
    return repository


def test_python_ast_extracts_symbols_routes_and_auth_references():
    row = SimpleNamespace(language="Python", path="app/routes/auth.py", content=(
        "from flask import Flask\n"
        "from flask_jwt_extended import jwt_required\n"
        "app = Flask(__name__)\n"
        "@app.route('/login', methods=['POST'])\n"
        "def login():\n"
        "    return 'ok'\n"
        "class Account(db.Model):\n"
        "    __tablename__ = 'accounts'\n"
    ))
    entities, status, error = _parse_file(row)
    assert status == "parsed" and error is None
    assert {("function", "login"), ("api_route", "POST /login"), ("database_model", "Account"),
            ("database_table", "accounts"), ("authentication_reference", "from flask_jwt_extended import jwt_required")} <= {
        (item["entity_type"], item["name"]) for item in entities
    }


def test_javascript_parser_extracts_symbols_and_routes():
    row = SimpleNamespace(language="JavaScript", path="src/server.js", content=(
        "import express from 'express';\n"
        "function healthCheck() { return true; }\n"
        "app.get('/health', healthCheck);\n"
    ))
    entities, status, message = _parse_file(row)
    assert status in {"parsed", "fallback"}
    assert {("function", "healthCheck"), ("api_route", "GET /health")} <= {
        (item["entity_type"], item["name"]) for item in entities
    }
    if status == "fallback":
        assert "not installed" in message


def test_tree_sitter_parses_supported_non_python_languages_and_extracts_structure():
    samples = [
        ("JavaScript", "src/app.js", "export function start() {}"),
        ("TypeScript", "src/app.ts", "export class UserService { run(): string { return 'ok'; } }"),
        ("TypeScript", "src/App.tsx", "import React from 'react'; export function App(){ return <main />; }"),
        ("Java", "src/Main.java", "class Main { void run() {} }"),
        ("SQL", "schema.sql", "CREATE TABLE users (id INTEGER PRIMARY KEY);"),
        ("HTML", "index.html", "<html><body><x-widget></x-widget></body></html>"),
        ("CSS", "main.css", ".card { color: red; }"),
    ]
    for language, path, content in samples:
        entities, status, error = _parse_file(SimpleNamespace(language=language, path=path, content=content))
        assert status in {"parsed", "fallback"}, (language, error)
        assert error is None or status == "fallback"
    java_entities, _, _ = _parse_file(SimpleNamespace(language="Java", path="User.java",
        content="@Entity\nclass User { void save() {} }"))
    assert {("database_model", "User"), ("method", "save")} <= {(item["entity_type"], item["name"]) for item in java_entities}


def test_analysis_api_requires_auth_and_starts_only_ingested_commit(client, monkeypatch):
    user, headers = make_user(client)
    repository = make_repository(user)
    starts = []
    monkeypatch.setattr("app.routes.github_routes.start_repository_analysis",
                        lambda app, repository_id, commit, user_id: starts.append((repository_id, commit, user_id)))

    assert client.post(f"/api/github/repositories/{repository.id}/analyze").status_code == 401
    response = client.post(f"/api/github/repositories/{repository.id}/analyze", headers=headers)
    assert response.status_code == 202
    assert response.json["analysis"]["commit_sha"] == "commit-analysis"
    assert starts == [(repository.id, "commit-analysis", user.id)]


def test_analyzer_persists_commit_scoped_modules_entities_and_file_statuses(app):
    user = User(full_name="Analysis", email="persist@example.com")
    user.set_password("Password123!")
    db.session.add(user)
    db.session.commit()
    repository = make_repository(user, "commit-persist")
    db.session.add_all([
        ImportedRepositoryFile(repository_import_id=repository.id, path="src/server.js", file_name="server.js",
            file_extension=".js", language="JavaScript", sha256="a" * 64, size_bytes=85,
            content="function healthCheck() { return true; }\napp.get('/health', healthCheck);\n",
            branch_name="main", commit_sha="commit-persist"),
        ImportedRepositoryFile(repository_import_id=repository.id, path="index.html", file_name="index.html",
            file_extension=".html", language="HTML", sha256="b" * 64, size_bytes=26,
            content="<main><x-health-card></x-health-card></main>", branch_name="main", commit_sha="commit-persist"),
    ])
    db.session.add(RepositoryAnalysis(repository_import_id=repository.id, commit_sha="commit-persist",
        branch_name="main", status="queued", stage="queued"))
    db.session.commit()

    _run_analysis(app, repository.id, "commit-persist", user.id)
    db.session.expire_all()
    analysis = RepositoryAnalysis.query.filter_by(repository_import_id=repository.id).one()
    assert analysis.status == "completed"
    assert analysis.analyzed_files == 2
    assert analysis.language_counts == {"JavaScript": 1, "HTML": 1}
    assert analysis.file_results and all(item["status"] in {"parsed", "fallback"} for item in analysis.file_results)
    assert len(analysis.modules) == 2
    assert CodeEntity.query.filter_by(analysis_id=analysis.id, entity_type="api_route").one().name == "GET /health"
    assert CodeEntity.query.filter_by(analysis_id=analysis.id, entity_type="custom_element").one().name == "x-health-card"


def test_project_membership_is_required_for_repository_analysis(client):
    from app.models import Project, ProjectMember

    owner, owner_headers = make_user(client, "project-owner@example.com")
    other, other_headers = make_user(client, "project-other@example.com")
    project = Project(name="Private project", description="", created_by=owner.id)
    db.session.add(project)
    db.session.commit()
    db.session.add(ProjectMember(project_id=project.id, user_id=owner.id, role="admin"))
    repository = make_repository(owner, "commit-project")
    repository.project_id = project.id
    db.session.commit()
    assert client.get(f"/api/github/repositories/{repository.id}/analysis-status", headers=other_headers).status_code == 404
    assert client.get(f"/api/github/repositories/{repository.id}/analysis-status", headers=owner_headers).status_code == 200
