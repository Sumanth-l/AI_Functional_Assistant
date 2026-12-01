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
    # Hosted model endpoints are opt-in. Gemini uses its public REST API; the
    # OpenAI-compatible path preserves existing Qwen deployments.
    RAG_EMBEDDING_PROVIDER = os.getenv("RAG_EMBEDDING_PROVIDER", "openai_compatible").strip().lower()
    RAG_EMBEDDING_MODEL = os.getenv("RAG_EMBEDDING_MODEL", "gemini-embedding-001" if RAG_EMBEDDING_PROVIDER == "gemini" else "Qwen3-Embedding-4B")
    RAG_EMBEDDING_DIMENSIONS = int(os.getenv("RAG_EMBEDDING_DIMENSIONS", "3072" if RAG_EMBEDDING_PROVIDER == "gemini" else "2560"))
    RAG_VECTOR_DIMENSIONS = 3072
    RAG_EMBEDDING_BASE_URL = os.getenv("RAG_EMBEDDING_BASE_URL", "").rstrip("/")
    RAG_EMBEDDING_API_KEY = os.getenv("RAG_EMBEDDING_API_KEY", "")
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    RAG_EMBEDDING_TIMEOUT_SECONDS = int(os.getenv("RAG_EMBEDDING_TIMEOUT_SECONDS", "90"))
    RAG_EMBEDDING_MAX_RETRIES = int(os.getenv("RAG_EMBEDDING_MAX_RETRIES", "5"))
    RAG_EMBEDDING_RETRY_BASE_SECONDS = float(os.getenv("RAG_EMBEDDING_RETRY_BASE_SECONDS", "2"))
    RAG_EMBEDDING_RETRY_MAX_SECONDS = float(os.getenv("RAG_EMBEDDING_RETRY_MAX_SECONDS", "60"))
    RAG_EMBEDDING_BATCH_SIZE = int(os.getenv("RAG_EMBEDDING_BATCH_SIZE", "16"))
    RAG_EMBEDDING_MAX_BATCH_TOKENS = int(os.getenv("RAG_EMBEDDING_MAX_BATCH_TOKENS", "12000"))
    RAG_EMBEDDING_MAX_INPUT_TOKENS = int(os.getenv("RAG_EMBEDDING_MAX_INPUT_TOKENS", "1800"))
    RAG_EMBEDDING_MAX_CONCURRENT_REQUESTS = int(os.getenv("RAG_EMBEDDING_MAX_CONCURRENT_REQUESTS", "1"))
    RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS = float(os.getenv("RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS", "1.0"))
    # Set these to the active per-model AI Studio quota with safety headroom.
    # Zero leaves that metric uncapped because the project's actual quota is unknown.
    RAG_EMBEDDING_INPUTS_PER_MINUTE = int(os.getenv("RAG_EMBEDDING_INPUTS_PER_MINUTE", "0"))
    RAG_EMBEDDING_TOKENS_PER_MINUTE = int(os.getenv("RAG_EMBEDDING_TOKENS_PER_MINUTE", "0"))
    RAG_RERANKER_MODEL = os.getenv("RAG_RERANKER_MODEL", "Qwen3-Reranker-4B")
    RAG_RERANK_BASE_URL = os.getenv("RAG_RERANK_BASE_URL", "").rstrip("/")
    RAG_RERANK_API_KEY = os.getenv("RAG_RERANK_API_KEY", "")
    RAG_RERANK_API_STYLE = os.getenv("RAG_RERANK_API_STYLE", "tei").lower()
    RAG_RERANK_TIMEOUT_SECONDS = int(os.getenv("RAG_RERANK_TIMEOUT_SECONDS", "90"))
    RAG_GENERATION_PROVIDER = os.getenv("RAG_GENERATION_PROVIDER", "gemini").strip().lower()
    RAG_GENERATION_MODEL = os.getenv("RAG_GENERATION_MODEL") or "gemini-3.5-flash-lite"
    RAG_GENERATION_BASE_URL = os.getenv("RAG_GENERATION_BASE_URL", "").rstrip("/")
    RAG_GENERATION_API_KEY = os.getenv("RAG_GENERATION_API_KEY", "")
    RAG_MAX_CHUNK_TOKENS = int(os.getenv("RAG_MAX_CHUNK_TOKENS", "1200"))
    RAG_CHUNK_OVERLAP_TOKENS = int(os.getenv("RAG_CHUNK_OVERLAP_TOKENS", "100"))
    RAG_DENSE_CANDIDATE_COUNT = int(os.getenv("RAG_DENSE_CANDIDATE_COUNT", "40"))
    RAG_KEYWORD_CANDIDATE_COUNT = int(os.getenv("RAG_KEYWORD_CANDIDATE_COUNT", "40"))
    RAG_RERANK_CANDIDATE_COUNT = int(os.getenv("RAG_RERANK_CANDIDATE_COUNT", "40"))
    RAG_FINAL_CONTEXT_COUNT = int(os.getenv("RAG_FINAL_CONTEXT_COUNT", "8"))
    RAG_CONTEXT_MAX_TOKENS = int(os.getenv("RAG_CONTEXT_MAX_TOKENS", "7000"))
