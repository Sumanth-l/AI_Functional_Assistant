from datetime import timedelta

from flask_jwt_extended import decode_token

from app.extensions import db
from app.models import User


VALID_USER = {
    "full_name": "Alex Morgan",
    "email": "alex@example.com",
    "password": "Password123!",
}


def register(client, payload=None):
    return client.post("/api/auth/register", json=payload if payload is not None else VALID_USER)


def login(client, email="alex@example.com", password="Password123!"):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_registration_persists_hashed_user_without_returning_password(client, app):
    response = register(client)
    assert response.status_code == 201
    assert response.json["user"]["email"] == "alex@example.com"
    assert "password" not in response.json["user"]
    assert "password_hash" not in response.json["user"]
    with app.app_context():
        user = User.query.filter_by(email="alex@example.com").one()
        assert user.password_hash != VALID_USER["password"]
        assert user.check_password(VALID_USER["password"])


def test_registration_normalizes_email_and_rejects_duplicate(client):
    assert register(client).status_code == 201
    duplicate = dict(VALID_USER, email=" ALEX@EXAMPLE.COM ")
    response = register(client, duplicate)
    assert response.status_code == 409


def test_registration_rejects_missing_invalid_and_weak_fields(client):
    assert register(client, {}).status_code == 400
    invalid_email = dict(VALID_USER, email="not-an-email")
    assert register(client, invalid_email).status_code == 400
    weak_password = dict(VALID_USER, password="password")
    assert register(client, weak_password).status_code == 400
    assert User.query.count() == 0


def test_login_returns_twelve_hour_token_and_rejects_bad_credentials(client, app):
    register(client)
    response = login(client)
    assert response.status_code == 200
    assert response.json["access_token"]
    assert response.json["user"]["full_name"] == "Alex Morgan"
    with app.app_context():
        claims = decode_token(response.json["access_token"])
        assert claims["exp"] - claims["iat"] == int(timedelta(hours=12).total_seconds())
    assert login(client, password="WrongPassword1!").status_code == 401


def test_profile_requires_token_and_returns_basic_user(client):
    assert client.get("/api/auth/me").status_code == 401
    invalid_token = client.get("/api/auth/me", headers={"Authorization": "Bearer not-a-valid-token"})
    assert invalid_token.status_code == 401
    assert invalid_token.json["code"] == "invalid_access_token"
    register(client)
    token = login(client).json["access_token"]
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json["user"]["email"] == "alex@example.com"


def test_logout_revokes_token(client):
    register(client)
    token = login(client).json["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    response = client.get("/api/auth/me", headers=headers)
    assert response.status_code == 401
    assert response.json["code"] == "access_token_revoked"


def test_login_requires_json_credentials(client):
    assert client.post("/api/auth/login", json={"email": ""}).status_code == 400


def test_database_failure_is_sanitized(client):
    db.session.remove()
    # Drop the test table after app setup to simulate an unavailable auth schema.
    User.__table__.drop(db.engine, checkfirst=True)
    response = login(client)
    assert response.status_code == 503
    assert "password" not in response.get_data(as_text=True).lower()
