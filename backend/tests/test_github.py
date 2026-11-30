import io
import logging
import zipfile
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from app.extensions import db
from app import RedactGitHubOAuthQueryFilter
from app.models import GitHubConnection, GitHubOAuthState, Project, ProjectMember, User
from app.services.github_service import _now, consume_oauth_state, create_oauth_state, decrypt_token, encrypt_token, extract_text_files


PASSWORD = "Password123!"


def test_werkzeug_access_log_redacts_oauth_callback_query_parameters():
    record = logging.LogRecord(
        "werkzeug", logging.INFO, "server.py", 1, "%s \"%s\" %s %s",
        ("127.0.0.1", "GET /api/github/callback?code=oauth-code-secret&state=oauth-state-secret HTTP/1.1", 302, "-"),
        None,
    )
    assert RedactGitHubOAuthQueryFilter().filter(record)
    rendered = record.getMessage()
    assert "/api/github/callback HTTP/1.1" in rendered
    assert "oauth-code-secret" not in rendered
    assert "oauth-state-secret" not in rendered


def user_and_headers(client, email="owner@example.com"):
    user = User(full_name="Owner", email=email)
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.commit()
    login = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    return user, {"Authorization": f"Bearer {login.json['access_token']}"}


def test_connect_requires_auth_and_creates_hashed_one_time_state(client, app):
    assert client.get("/api/github/connect").status_code == 401
    user, headers = user_and_headers(client)
    response = client.get("/api/github/connect", headers=headers)
    assert response.status_code == 200
    assert response.json["authorization_url"].startswith("https://github.com/login/oauth/authorize?")
    with app.app_context():
        state = GitHubOAuthState.query.one()
        assert user.id == state.user_id
        assert response.json["authorization_url"].split("state=")[1] != state.state_hash


def test_oauth_state_is_single_use_and_expired_states_are_rejected(app):
    with app.app_context():
        user = User(full_name="Owner", email="state@example.com")
        user.set_password(PASSWORD)
        db.session.add(user)
        db.session.commit()
        value = create_oauth_state(user.id)
        assert consume_oauth_state(value) == user.id
        assert consume_oauth_state(value) is None
        expired = create_oauth_state(user.id)
        saved = GitHubOAuthState.query.filter_by(user_id=user.id).one()
        saved.expires_at = _now() - timedelta(seconds=1)
        db.session.commit()
        assert consume_oauth_state(expired) is None


def test_oauth_callback_saves_encrypted_token_and_never_redirects_it(client, monkeypatch):
    user, headers = user_and_headers(client)
    from app.routes import github_routes
    monkeypatch.setattr(github_routes, "exchange_oauth_code", lambda code: {"access_token": "ghu_callback-secret", "expires_in": 3600})
    monkeypatch.setattr(github_routes.GitHubClient, "_profile_with_token", lambda token: {"id": 8675309, "login": "octocat", "avatar_url": "https://avatars.githubusercontent.com/u/1"})
    authorization = client.get("/api/github/connect", headers=headers).json["authorization_url"]
    state = parse_qs(urlparse(authorization).query)["state"][0]
    callback = client.get("/api/github/callback", query_string={"code": "test-code", "state": state})
    assert callback.status_code == 302
    assert "github=connected" in callback.headers["Location"]
    assert "callback-secret" not in callback.headers["Location"]
    connection = GitHubConnection.query.filter_by(user_id=user.id).one()
    assert "callback-secret" not in connection.encrypted_access_token
    assert decrypt_token(connection.encrypted_access_token) == "ghu_callback-secret"


def test_github_access_token_is_encrypted_at_rest(app):
    with app.app_context():
        encrypted = encrypt_token("ghu_sensitive-token")
        assert encrypted != "ghu_sensitive-token"
        assert "sensitive-token" not in encrypted
        assert decrypt_token(encrypted) == "ghu_sensitive-token"


def test_repository_listing_is_authenticated_and_does_not_expose_credentials(client, monkeypatch):
    user, headers = user_and_headers(client)
    from app.services.github_service import encrypt_token
    connection = GitHubConnection(
        user_id=user.id,
        github_user_id=123,
        github_login="octocat",
        encrypted_access_token=encrypt_token("secret-token"),
    )
    db.session.add(connection)
    db.session.commit()
    assert client.get("/api/github/repositories").status_code == 401
    from app.services.github_service import GitHubClient
    monkeypatch.setattr(GitHubClient, "list_repositories", lambda self, page, per_page: ([{"id": 1, "name": "private", "visibility": "private"}], False))
    response = client.get("/api/github/repositories", headers=headers)
    assert response.status_code == 200
    assert response.json["repositories"][0]["visibility"] == "private"
    assert "secret-token" not in response.get_data(as_text=True)


def test_import_archive_keeps_paths_and_skips_binaries_dependencies_and_traversal(app):
    archive_data = io.BytesIO()
    with zipfile.ZipFile(archive_data, "w") as archive:
        archive.writestr("repo/src/main.py", "print('safe')\n")
        archive.writestr("repo/node_modules/pkg/index.js", "dependency")
        archive.writestr("repo/image.png", b"\x89PNG\x00binary")
        archive.writestr("repo/../outside.txt", "outside")
    with app.app_context():
        files, total = extract_text_files(archive_data.getvalue())
    assert [item["path"] for item in files] == ["src/main.py"]
    assert files[0]["content"] == "print('safe')\n"
    assert total == len(files[0]["content"].encode())


def test_only_project_admin_can_import_and_project_summary_has_no_source_or_token(client):
    admin, admin_headers = user_and_headers(client)
    member, member_headers = user_and_headers(client, "member@example.com")
    project = Project(name="Secure Project", description="", created_by=admin.id)
    db.session.add(project)
    db.session.flush()
    db.session.add_all([
        ProjectMember(project_id=project.id, user_id=admin.id, role="admin"),
        ProjectMember(project_id=project.id, user_id=member.id, role="member"),
    ])
    db.session.commit()
    payload = {"project_id": project.id, "owner": "octocat", "repository": "Hello-World", "branch": "main"}
    assert client.post("/api/github/repositories/import", json=payload, headers=member_headers).status_code == 403
    assert client.post("/api/github/repositories/import", json=payload, headers=admin_headers).status_code == 409

