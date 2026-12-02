import pytest

from app import create_app
from app.config import Config
from app.extensions import db
from cryptography.fernet import Fernet


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = "test-only-secret-with-more-than-32-bytes"
    JWT_SECRET_KEY = "test-only-jwt-secret-with-more-than-32-bytes"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_ENGINE_OPTIONS = {}
    RAG_EMBEDDING_PROVIDER = "openai_compatible"
    RAG_EMBEDDING_MODEL = "qwen3-embedding:0.6b"
    RAG_EMBEDDING_DIMENSIONS = 1024
    RAG_VECTOR_DIMENSIONS = 1024
    RAG_EMBEDDING_BASE_URL = ""
    RAG_EMBEDDING_API_KEY = ""
    OLLAMA_BASE_URL = "http://localhost:11434"
    OLLAMA_CHAT_MODEL = "qwen3:4b"
    RAG_GENERATION_PROVIDER = "ollama"
    RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS = 0
    RAG_EMBEDDING_MAX_RETRIES = 3
    RAG_EMBEDDING_RETRY_BASE_SECONDS = 0
    RAG_EMBEDDING_RETRY_MAX_SECONDS = 0
    FRONTEND_ORIGIN = "http://localhost:5173"
    GITHUB_CLIENT_ID = "test-github-client"
    GITHUB_CLIENT_SECRET = "test-github-secret"
    GITHUB_CALLBACK_URL = "http://localhost:5000/api/github/callback"
    GITHUB_TOKEN_ENCRYPTION_KEY = Fernet.generate_key().decode("ascii")


@pytest.fixture()
def app():
    application = create_app(TestConfig)
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()
