"""add repository source ingestion fields and file metadata

Revision ID: a91b4f2d7c63
Revises: c4e1d780a912
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa


revision = "a91b4f2d7c63"
down_revision = "c4e1d780a912"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("repository_imports") as batch_op:
        batch_op.add_column(sa.Column("ingestion_status", sa.String(length=24), nullable=False, server_default="not_started"))
        batch_op.add_column(sa.Column("ingestion_stage", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("files_discovered", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("files_supported", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("files_downloaded", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("files_skipped", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("ingestion_progress", sa.Integer(), nullable=False, server_default="0"))
        batch_op.create_check_constraint(
            "ck_repository_imports_ingestion_status",
            "ingestion_status IN ('not_started', 'preparing', 'fetching_tree', 'downloading', 'saving', 'completed', 'failed')",
        )

    with op.batch_alter_table("imported_repository_files") as batch_op:
        batch_op.drop_constraint("uq_imported_repository_files_import_path", type_="unique")
        batch_op.add_column(sa.Column("file_name", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("file_extension", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("language", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("github_blob_sha", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("branch_name", sa.String(length=512), nullable=True))
        batch_op.add_column(sa.Column("commit_sha", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
        batch_op.create_unique_constraint(
            "uq_imported_repository_files_repo_branch_commit_path",
            ["repository_import_id", "branch_name", "commit_sha", "path"],
        )
        batch_op.create_index(
            "ix_imported_repository_files_branch_commit",
            ["repository_import_id", "branch_name", "commit_sha"],
            unique=False,
        )


def downgrade():
    with op.batch_alter_table("imported_repository_files") as batch_op:
        batch_op.drop_index("ix_imported_repository_files_branch_commit")
        batch_op.drop_constraint("uq_imported_repository_files_repo_branch_commit_path", type_="unique")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("commit_sha")
        batch_op.drop_column("branch_name")
        batch_op.drop_column("github_blob_sha")
        batch_op.drop_column("language")
        batch_op.drop_column("file_extension")
        batch_op.drop_column("file_name")
        batch_op.create_unique_constraint(
            "uq_imported_repository_files_import_path",
            ["repository_import_id", "path"],
        )

    with op.batch_alter_table("repository_imports") as batch_op:
        batch_op.drop_constraint("ck_repository_imports_ingestion_status", type_="check")
        batch_op.drop_column("ingestion_progress")
        batch_op.drop_column("files_skipped")
        batch_op.drop_column("files_downloaded")
        batch_op.drop_column("files_supported")
        batch_op.drop_column("files_discovered")
        batch_op.drop_column("ingestion_stage")
        batch_op.drop_column("ingestion_status")
