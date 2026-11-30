"""allow user-owned repository metadata without a project

Revision ID: c4e1d780a912
Revises: efd6bc25c646
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa


revision = "c4e1d780a912"
down_revision = "efd6bc25c646"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("repository_imports", "project_id", existing_type=sa.Integer(), nullable=True)
    op.create_index(
        "uq_repository_imports_user_repo_unassigned",
        "repository_imports",
        ["connected_by_user_id", "github_repository_id"],
        unique=True,
        postgresql_where=sa.text("project_id IS NULL AND connected_by_user_id IS NOT NULL"),
        sqlite_where=sa.text("project_id IS NULL AND connected_by_user_id IS NOT NULL"),
    )


def downgrade():
    op.drop_index("uq_repository_imports_user_repo_unassigned", table_name="repository_imports")
    op.alter_column("repository_imports", "project_id", existing_type=sa.Integer(), nullable=False)
