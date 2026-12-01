"""persist repository processing orchestration state

Revision ID: e3a4b9c72d10
Revises: 8ac37d2e51b4
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa


revision = "e3a4b9c72d10"
# Keep this additive orchestration-table migration independent from the
# Gemini vector-resize migration. Existing databases can create the status
# table without first clearing/rebuilding their 2560-dimensional embeddings.
down_revision = "8ac37d2e51b4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "repository_processing_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("branch_name", sa.String(512), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("current_stage", sa.String(32), nullable=False, server_default="metadata"),
        sa.Column("failure_stage", sa.String(32), nullable=True),
        sa.Column("stages_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("worker_token", sa.String(36), nullable=True),
        sa.Column("worker_lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('queued','processing','failed','ready')", name="ck_repository_processing_status"),
        sa.UniqueConstraint("repository_import_id", "commit_sha", name="uq_repository_processing_repo_commit"),
    )
    op.create_index("ix_repository_processing_runs_repository_import_id", "repository_processing_runs", ["repository_import_id"])
    op.create_index("ix_repository_processing_runs_project_id", "repository_processing_runs", ["project_id"])
    op.create_index("ix_repository_processing_project_commit", "repository_processing_runs", ["project_id", "commit_sha"])


def downgrade():
    op.drop_table("repository_processing_runs")
