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
    RAG_EMBEDDING_PROVIDER = os.getenv("RAG_EMBEDDING_PROVIDER", "ollama").strip().lower()
    _embedding_default_model = {
        "ollama": "qwen3-embedding:0.6b",
        "cloudflare": "@cf/qwen/qwen3-embedding-0.6b",
    }.get(RAG_EMBEDDING_PROVIDER, "embedding-model")
    _embedding_default_dimensions = "1024"
    RAG_EMBEDDING_MODEL = os.getenv("RAG_EMBEDDING_MODEL", _embedding_default_model)
    RAG_EMBEDDING_DIMENSIONS = int(os.getenv("RAG_EMBEDDING_DIMENSIONS", _embedding_default_dimensions))
    RAG_VECTOR_DIMENSIONS = int(os.getenv("RAG_VECTOR_DIMENSIONS", str(RAG_EMBEDDING_DIMENSIONS)))
    CLOUDFLARE_ACCOUNT_ID = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    CLOUDFLARE_API_TOKEN = os.getenv("CLOUDFLARE_API_TOKEN", "")
    OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    OLLAMA_CHAT_MODEL = os.getenv("OLLAMA_CHAT_MODEL", "qwen3:4b")
    OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "4096"))
    OLLAMA_TEMPERATURE = float(os.getenv("OLLAMA_TEMPERATURE", "0.1"))
    OLLAMA_NUM_PREDICT = int(os.getenv("OLLAMA_NUM_PREDICT", "256"))
    OLLAMA_CHAT_THINK = os.getenv("OLLAMA_CHAT_THINK", "false").strip().lower() in {"1", "true", "yes", "on"}
    RAG_EMBEDDING_BASE_URL = os.getenv("RAG_EMBEDDING_BASE_URL", "").rstrip("/")
    RAG_EMBEDDING_API_KEY = os.getenv("RAG_EMBEDDING_API_KEY", "")
    RAG_EMBEDDING_TIMEOUT_SECONDS = int(os.getenv("RAG_EMBEDDING_TIMEOUT_SECONDS", "90"))
    RAG_EMBEDDING_MAX_RETRIES = int(os.getenv("RAG_EMBEDDING_MAX_RETRIES", "5"))
    # Interactive query embeddings need a bounded failure window so keyword
    # fallback can answer promptly when the configured provider is unreachable.
    RAG_QUERY_EMBEDDING_TIMEOUT_SECONDS = int(os.getenv("RAG_QUERY_EMBEDDING_TIMEOUT_SECONDS", "10"))
    RAG_QUERY_EMBEDDING_MAX_RETRIES = int(os.getenv("RAG_QUERY_EMBEDDING_MAX_RETRIES", "1"))
    OLLAMA_EMBEDDING_TIMEOUT_SECONDS = int(os.getenv("OLLAMA_EMBEDDING_TIMEOUT_SECONDS", "60"))
    OLLAMA_EMBEDDING_MAX_RETRIES = int(os.getenv("OLLAMA_EMBEDDING_MAX_RETRIES", "1"))
    OLLAMA_EMBEDDING_BATCH_SIZE = int(os.getenv("OLLAMA_EMBEDDING_BATCH_SIZE", "4"))
    RAG_EMBEDDING_RETRY_BASE_SECONDS = float(os.getenv("RAG_EMBEDDING_RETRY_BASE_SECONDS", "2"))
    RAG_EMBEDDING_RETRY_MAX_SECONDS = float(os.getenv("RAG_EMBEDDING_RETRY_MAX_SECONDS", "60"))
    RAG_EMBEDDING_BATCH_SIZE = int(os.getenv("RAG_EMBEDDING_BATCH_SIZE", "16"))
    RAG_EMBEDDING_MAX_BATCH_TOKENS = int(os.getenv("RAG_EMBEDDING_MAX_BATCH_TOKENS", "12000"))
    RAG_EMBEDDING_MAX_INPUT_TOKENS = int(os.getenv("RAG_EMBEDDING_MAX_INPUT_TOKENS", "1800"))
    RAG_EMBEDDING_MAX_CONCURRENT_REQUESTS = int(os.getenv("RAG_EMBEDDING_MAX_CONCURRENT_REQUESTS", "1"))
    RAG_EMBEDDING_LOCK_WAIT_SECONDS = int(os.getenv("RAG_EMBEDDING_LOCK_WAIT_SECONDS", "30"))
    RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS = float(os.getenv("RAG_EMBEDDING_MIN_REQUEST_INTERVAL_SECONDS", "0"))
    # Set these to the active per-model AI Studio quota with safety headroom.
    # Zero leaves that metric uncapped because the project's actual quota is unknown.
    RAG_EMBEDDING_INPUTS_PER_MINUTE = int(os.getenv("RAG_EMBEDDING_INPUTS_PER_MINUTE", "0"))
    RAG_EMBEDDING_TOKENS_PER_MINUTE = int(os.getenv("RAG_EMBEDDING_TOKENS_PER_MINUTE", "0"))
    RAG_RERANKER_MODEL = os.getenv("RAG_RERANKER_MODEL", "Qwen3-Reranker-4B")
    RAG_RERANK_BASE_URL = os.getenv("RAG_RERANK_BASE_URL", "").rstrip("/")
    RAG_RERANK_API_KEY = os.getenv("RAG_RERANK_API_KEY", "")
    RAG_RERANK_API_STYLE = os.getenv("RAG_RERANK_API_STYLE", "tei").lower()
    RAG_RERANK_TIMEOUT_SECONDS = int(os.getenv("RAG_RERANK_TIMEOUT_SECONDS", "90"))
    RAG_GENERATION_PROVIDER = os.getenv("RAG_GENERATION_PROVIDER", "ollama").strip().lower()
    RAG_GENERATION_TIMEOUT_SECONDS = int(os.getenv("RAG_GENERATION_TIMEOUT_SECONDS", "180"))
    RAG_MAX_CHUNK_TOKENS = int(os.getenv("RAG_MAX_CHUNK_TOKENS", "1200"))
    RAG_CHUNK_OVERLAP_TOKENS = int(os.getenv("RAG_CHUNK_OVERLAP_TOKENS", "100"))
    RAG_DENSE_CANDIDATE_COUNT = int(os.getenv("RAG_DENSE_CANDIDATE_COUNT", "40"))
    RAG_KEYWORD_CANDIDATE_COUNT = int(os.getenv("RAG_KEYWORD_CANDIDATE_COUNT", "40"))
    RAG_RERANK_CANDIDATE_COUNT = int(os.getenv("RAG_RERANK_CANDIDATE_COUNT", "40"))
    RAG_FINAL_CONTEXT_COUNT = int(os.getenv("RAG_FINAL_CONTEXT_COUNT", "8"))
    RAG_CONTEXT_MAX_TOKENS = int(os.getenv("RAG_CONTEXT_MAX_TOKENS", "3000"))
    RAG_RETRIEVAL_DEBUG = os.getenv("RAG_RETRIEVAL_DEBUG", "false").strip().casefold() in {"1", "true", "yes", "on"}
    RAG_RELEVANCE_MIN_KEYWORD_SCORE = float(os.getenv("RAG_RELEVANCE_MIN_KEYWORD_SCORE", "5.0"))
    RAG_RELEVANCE_MAX_DENSE_DISTANCE = float(os.getenv("RAG_RELEVANCE_MAX_DENSE_DISTANCE", "0.22"))
    RAG_BROAD_MAX_CHUNKS_PER_FILE = int(os.getenv("RAG_BROAD_MAX_CHUNKS_PER_FILE", "2"))
    RAG_BROAD_MAX_CHUNKS_PER_MODULE = int(os.getenv("RAG_BROAD_MAX_CHUNKS_PER_MODULE", "2"))
    RAG_BROAD_MIN_MODULES = int(os.getenv("RAG_BROAD_MIN_MODULES", "3"))
    RAG_BROAD_MMR_PENALTY = float(os.getenv("RAG_BROAD_MMR_PENALTY", "0.35"))
    RAG_CONTEXT_DIRECT_CHUNK_COUNT = int(os.getenv("RAG_CONTEXT_DIRECT_CHUNK_COUNT", "4"))
    RAG_CONTEXT_COMPLEMENTARY_CHUNK_COUNT = int(os.getenv("RAG_CONTEXT_COMPLEMENTARY_CHUNK_COUNT", "3"))
    RAG_CONTEXT_SAME_FILE_MAX_EXTRA = int(os.getenv("RAG_CONTEXT_SAME_FILE_MAX_EXTRA", "1"))
    RAG_CONTEXT_RELATED_MIN_SCORE = float(os.getenv("RAG_CONTEXT_RELATED_MIN_SCORE", "0.5"))
    RAG_MAX_DIRECT_CHUNKS_PER_FILE = int(os.getenv("RAG_MAX_DIRECT_CHUNKS_PER_FILE", "2"))
    RAG_MAX_CONTEXT_CHUNKS_PER_FILE = int(os.getenv("RAG_MAX_CONTEXT_CHUNKS_PER_FILE", "2"))
