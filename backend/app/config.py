import os
from datetime import timedelta

from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY")
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
    FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///:memory:")
    if SQLALCHEMY_DATABASE_URI.startswith("postgres://"):
        SQLALCHEMY_DATABASE_URI = SQLALCHEMY_DATABASE_URI.replace("postgres://", "postgresql+psycopg://", 1)
    elif SQLALCHEMY_DATABASE_URI.startswith("postgresql://"):
        SQLALCHEMY_DATABASE_URI = SQLALCHEMY_DATABASE_URI.replace("postgresql://", "postgresql+psycopg://", 1)
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    DEBUG = os.getenv("FLASK_DEBUG", "false").lower() in {"1", "true", "yes"}
    JWT_ACCESS_TOKEN_EXPIRES = timedelta(minutes=int(os.getenv("JWT_ACCESS_TOKEN_MINUTES", "720")))
    GITHUB_CLIENT_ID = os.getenv("GITHUB_CLIENT_ID")
    GITHUB_CLIENT_SECRET = os.getenv("GITHUB_CLIENT_SECRET")
    GITHUB_CALLBACK_URL = os.getenv("GITHUB_CALLBACK_URL")
    GITHUB_TOKEN_ENCRYPTION_KEY = os.getenv("GITHUB_TOKEN_ENCRYPTION_KEY")
    GITHUB_USE_SYSTEM_PROXY = os.getenv("GITHUB_USE_SYSTEM_PROXY", "true").lower() in {"1", "true", "yes"}
    GITHUB_API_VERSION = os.getenv("GITHUB_API_VERSION", "2022-11-28")
    GITHUB_MAX_REPOSITORY_SIZE_KB = int(os.getenv("GITHUB_MAX_REPOSITORY_SIZE_KB", "102400"))
    GITHUB_MAX_ARCHIVE_BYTES = int(os.getenv("GITHUB_MAX_ARCHIVE_BYTES", str(100 * 1024 * 1024)))
    GITHUB_MAX_IMPORT_BYTES = int(os.getenv("GITHUB_MAX_IMPORT_BYTES", str(25 * 1024 * 1024)))
    GITHUB_MAX_IMPORT_FILES = int(os.getenv("GITHUB_MAX_IMPORT_FILES", "2000"))
    GITHUB_MAX_SOURCE_FILE_BYTES = int(os.getenv("GITHUB_MAX_SOURCE_FILE_BYTES", str(1024 * 1024)))
    GITHUB_MAX_TREE_ENTRIES = int(os.getenv("GITHUB_MAX_TREE_ENTRIES", "100000"))
