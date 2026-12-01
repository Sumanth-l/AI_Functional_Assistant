"""persist rate-limit state and resumable embedding chunk statuses

Revision ID: b27e6a41c905
Revises: f6b91d03c527
Create Date: 2026-12-01
"""

from alembic import op
import sqlalchemy as sa


revision = "b27e6a41c905"
down_revision = "f6b91d03c527"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_repository_knowledge_embedding_status", "repository_knowledge_chunks", type_="check")
    op.create_check_constraint(
        "ck_repository_knowledge_embedding_status",
        "repository_knowledge_chunks",
        "embedding_status IN ('pending','processing','completed','failed','rate_limited','parent_only','skipped_secret')",
    )
    op.drop_constraint("ck_knowledge_base_build_status", "knowledge_base_builds", type_="check")
    op.create_check_constraint(
        "ck_knowledge_base_build_status",
        "knowledge_base_builds",
        "status IN ('queued','processing','completed','partial','failed','paused','waiting_for_provider')",
    )
    op.add_column("knowledge_base_builds", sa.Column("worker_token", sa.String(length=36), nullable=True))
    op.add_column("knowledge_base_builds", sa.Column("worker_lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "embedding_request_events",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_embedding_request_events_scope_time",
        "embedding_request_events",
        ["provider", "model", "created_at"],
    )


def downgrade():
    op.execute("UPDATE repository_knowledge_chunks SET embedding_status='pending' WHERE embedding_status IN ('processing','rate_limited')")
    op.execute("UPDATE knowledge_base_builds SET status='partial' WHERE status='paused'")
    op.drop_index("ix_embedding_request_events_scope_time", table_name="embedding_request_events")
    op.drop_table("embedding_request_events")
    op.drop_column("knowledge_base_builds", "worker_lease_expires_at")
    op.drop_column("knowledge_base_builds", "worker_token")
    op.drop_constraint("ck_repository_knowledge_embedding_status", "repository_knowledge_chunks", type_="check")
    op.create_check_constraint(
        "ck_repository_knowledge_embedding_status",
        "repository_knowledge_chunks",
        "embedding_status IN ('pending','completed','failed','parent_only','skipped_secret')",
    )
    op.drop_constraint("ck_knowledge_base_build_status", "knowledge_base_builds", type_="check")
    op.create_check_constraint(
        "ck_knowledge_base_build_status",
        "knowledge_base_builds",
        "status IN ('queued','processing','completed','partial','failed','waiting_for_provider')",
    )
