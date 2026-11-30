import logging
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from app.extensions import db
from app import RedactGitHubOAuthQueryFilter
from app.models import GitHubConnection, GitHubOAuthState, User
from app.services.github_service import _now, consume_oauth_state, create_oauth_state, decrypt_token, encrypt_token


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


def test_legacy_import_endpoint_is_disabled_and_never_downloads_source(client):
    admin, admin_headers = user_and_headers(client)
    response = client.post(
        "/api/github/repositories/import",
        json={"project_id": 1, "owner": "octocat", "repository": "Hello-World", "branch": "main"},
        headers=admin_headers,
    )
    assert response.status_code == 410
    assert "source downloads are disabled" in response.json["message"].lower()

