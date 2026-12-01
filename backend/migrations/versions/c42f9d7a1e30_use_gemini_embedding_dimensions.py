"""resize repository embeddings for Gemini embedding 001

Revision ID: c42f9d7a1e30
Revises: 8ac37d2e51b4
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa

from app.models.github import EmbeddingVector


revision = "c42f9d7a1e30"
down_revision = "8ac37d2e51b4"
branch_labels = None
depends_on = None


def _resize_embeddings(dimensions):
    op.execute("DROP INDEX IF EXISTS ix_repository_knowledge_embedding_hnsw")
    # Vector spaces from different models/dimensions are not comparable. Keep
    # source chunks, but force every completed vector to be regenerated.
    op.execute("""
        UPDATE repository_knowledge_chunks
        SET embedding = NULL,
            embedding_status = CASE WHEN embedding_status = 'completed' THEN 'pending' ELSE embedding_status END
        WHERE embedding IS NOT NULL OR embedding_status = 'completed'
    """)
    op.alter_column("repository_knowledge_chunks", "embedding",
        existing_type=EmbeddingVector(2560 if dimensions == 3072 else 3072),
        type_=EmbeddingVector(dimensions),
        postgresql_using=f"NULL::vector({dimensions})", existing_nullable=True)
    op.execute(
        "CREATE INDEX ix_repository_knowledge_embedding_hnsw "
        "ON repository_knowledge_chunks USING hnsw "
        f"((embedding::halfvec({dimensions})) halfvec_cosine_ops) "
        "WITH (m=16, ef_construction=64) WHERE embedding IS NOT NULL"
    )


def upgrade():
    _resize_embeddings(3072)


def downgrade():
    _resize_embeddings(2560)
