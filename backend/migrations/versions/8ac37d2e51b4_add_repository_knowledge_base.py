"""add commit-scoped repository knowledge chunks and vector search

Revision ID: 8ac37d2e51b4
Revises: f091a4c8d72e
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa

from app.models.github import EmbeddingVector


revision = "8ac37d2e51b4"
down_revision = "f091a4c8d72e"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "knowledge_base_builds",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("technical_analysis_id", sa.Integer(), sa.ForeignKey("repository_analyses.id", ondelete="SET NULL"), nullable=True),
        sa.Column("functional_analysis_id", sa.Integer(), sa.ForeignKey("functional_analyses.id", ondelete="SET NULL"), nullable=True),
        sa.Column("branch_name", sa.String(512), nullable=False),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("embedding_model", sa.String(200), nullable=False),
        sa.Column("embedding_dimensions", sa.Integer(), nullable=False),
        sa.Column("reranker_model", sa.String(200), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(64), nullable=True),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source_chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("functional_chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("embeddings_generated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_chunks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_chunks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('queued','processing','completed','partial','failed','waiting_for_provider')", name="ck_knowledge_base_build_status"),
        sa.UniqueConstraint("repository_import_id", "commit_sha", "embedding_model", "version", name="uq_knowledge_base_build_commit_version"),
    )
    for column in ("repository_import_id", "project_id", "created_by_user_id", "technical_analysis_id", "functional_analysis_id"):
        op.create_index(f"ix_knowledge_base_builds_{column}", "knowledge_base_builds", [column])
    op.create_index("ix_knowledge_base_build_project_commit", "knowledge_base_builds", ["project_id", "commit_sha"])

    op.create_table(
        "repository_knowledge_chunks",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True),
        sa.Column("build_id", sa.Integer(), sa.ForeignKey("knowledge_base_builds.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("branch_name", sa.String(512), nullable=False),
        sa.Column("file_path", sa.String(2048), nullable=True),
        sa.Column("chunk_type", sa.String(48), nullable=False),
        sa.Column("entity_name", sa.String(512), nullable=True),
        sa.Column("module_id", sa.Integer(), sa.ForeignKey("repository_modules.id", ondelete="SET NULL"), nullable=True),
        sa.Column("parent_chunk_id", sa.BigInteger(), sa.ForeignKey("repository_knowledge_chunks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=True),
        sa.Column("end_line", sa.Integer(), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("embedding_model", sa.String(200), nullable=False),
        sa.Column("embedding", EmbeddingVector(2560), nullable=True),
        sa.Column("embedding_status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("original_content", sa.Text(), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("embedding_status IN ('pending','completed','failed','parent_only','skipped_secret')", name="ck_repository_knowledge_embedding_status"),
        sa.UniqueConstraint("repository_import_id", "branch_name", "commit_sha", "embedding_model", "content_hash", name="uq_repository_knowledge_chunk_snapshot_hash"),
    )
    for column in ("build_id", "repository_import_id", "project_id", "module_id", "parent_chunk_id"):
        op.create_index(f"ix_repository_knowledge_chunks_{column}", "repository_knowledge_chunks", [column])
    op.create_index("ix_repository_knowledge_scope", "repository_knowledge_chunks", ["repository_import_id", "branch_name", "commit_sha", "embedding_status"])
    op.create_index("ix_repository_knowledge_project", "repository_knowledge_chunks", ["project_id"])
    op.create_index("ix_repository_knowledge_module", "repository_knowledge_chunks", ["module_id"])
    op.execute("CREATE INDEX ix_repository_knowledge_embedding_hnsw ON repository_knowledge_chunks USING hnsw ((embedding::halfvec(2560)) halfvec_cosine_ops) WITH (m=16, ef_construction=64) WHERE embedding IS NOT NULL")
    op.execute("CREATE INDEX ix_repository_knowledge_search_gin ON repository_knowledge_chunks USING gin (to_tsvector('simple', search_text))")


def downgrade():
    op.drop_table("repository_knowledge_chunks")
    op.drop_table("knowledge_base_builds")
