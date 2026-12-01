"""add optional project reference to imported repository files

Revision ID: d37fa82c9150
Revises: a91b4f2d7c63
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa


revision = "d37fa82c9150"
down_revision = "a91b4f2d7c63"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("imported_repository_files") as batch_op:
        batch_op.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_imported_repository_files_project_id_projects",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.create_index("ix_imported_repository_files_project_id", ["project_id"], unique=False)

    bind = op.get_bind()
    file_rows = sa.table(
        "imported_repository_files",
        sa.column("id", sa.BigInteger()),
        sa.column("repository_import_id", sa.Integer()),
        sa.column("project_id", sa.Integer()),
    )
    repositories = sa.table(
        "repository_imports",
        sa.column("id", sa.Integer()),
        sa.column("project_id", sa.Integer()),
    )
    existing_associations = bind.execute(
        sa.select(file_rows.c.id, repositories.c.project_id)
        .select_from(file_rows.join(repositories, file_rows.c.repository_import_id == repositories.c.id))
        .where(repositories.c.project_id.is_not(None))
    ).all()
    for file_id, project_id in existing_associations:
        bind.execute(sa.update(file_rows).where(file_rows.c.id == file_id).values(project_id=project_id))


def downgrade():
    with op.batch_alter_table("imported_repository_files") as batch_op:
        batch_op.drop_index("ix_imported_repository_files_project_id")
        batch_op.drop_constraint("fk_imported_repository_files_project_id_projects", type_="foreignkey")
        batch_op.drop_column("project_id")
