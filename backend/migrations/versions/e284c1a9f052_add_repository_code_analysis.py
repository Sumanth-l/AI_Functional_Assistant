"""add commit-scoped repository code analysis

Revision ID: e284c1a9f052
Revises: d37fa82c9150
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa


revision = "e284c1a9f052"
down_revision = "d37fa82c9150"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "repository_analyses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("branch_name", sa.String(512), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(48), nullable=True),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("analyzed_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("language_counts", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("technologies", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("file_results", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("repository_import_id", "commit_sha", name="uq_repository_analyses_repository_commit"),
    )
    op.create_index("ix_repository_analyses_repository_import_id", "repository_analyses", ["repository_import_id"])
    op.create_index("ix_repository_analyses_project_id", "repository_analyses", ["project_id"])
    op.create_index("ix_repository_analyses_project_commit", "repository_analyses", ["project_id", "commit_sha"])

    op.create_table(
        "repository_modules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("analysis_id", sa.Integer(), sa.ForeignKey("repository_analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("module_key", sa.String(512), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("evidence_files", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("analysis_id", "module_key", name="uq_repository_modules_analysis_key"),
    )
    op.create_index("ix_repository_modules_analysis_id", "repository_modules", ["analysis_id"])
    op.create_index("ix_repository_modules_repository_import_id", "repository_modules", ["repository_import_id"])
    op.create_index("ix_repository_modules_project_id", "repository_modules", ["project_id"])
    op.create_index("ix_repository_modules_project", "repository_modules", ["project_id"])

    op.create_table(
        "code_entities",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True),
        sa.Column("analysis_id", sa.Integer(), sa.ForeignKey("repository_analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("file_path", sa.String(2048), nullable=False),
        sa.Column("entity_type", sa.String(48), nullable=False),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("line_start", sa.Integer(), nullable=False),
        sa.Column("line_end", sa.Integer(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("module_id", sa.Integer(), sa.ForeignKey("repository_modules.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("analysis_id", "file_path", "entity_type", "name", "line_start", "line_end", name="uq_code_entities_analysis_file_span"),
    )
    op.create_index("ix_code_entities_analysis_id", "code_entities", ["analysis_id"])
    op.create_index("ix_code_entities_repository_import_id", "code_entities", ["repository_import_id"])
    op.create_index("ix_code_entities_project_id", "code_entities", ["project_id"])
    op.create_index("ix_code_entities_module_id", "code_entities", ["module_id"])
    op.create_index("ix_code_entities_analysis_type", "code_entities", ["analysis_id", "entity_type"])
    op.create_index("ix_code_entities_project", "code_entities", ["project_id"])


def downgrade():
    op.drop_table("code_entities")
    op.drop_table("repository_modules")
    op.drop_table("repository_analyses")
