"""resize repository embeddings for local Qwen3 embedding model

Revision ID: d870c4f29a61
Revises: b27e6a41c905
Create Date: 2026-12-01
"""
from alembic import op

from app.models.github import EmbeddingVector


revision = "d870c4f29a61"
down_revision = "b27e6a41c905"
branch_labels = None
depends_on = None


def upgrade():
    # Preserve chunk rows, metadata, paths, and commit scope. Old vectors use a
    # different model space and cannot be compared with the new 1024D vectors.
    op.execute("DROP INDEX IF EXISTS ix_repository_knowledge_embedding_hnsw")
    op.execute("""
        UPDATE repository_knowledge_chunks
        SET embedding = NULL,
            embedding_status = CASE
                WHEN embedding_status IN ('completed', 'processing', 'rate_limited') THEN 'pending'
                ELSE embedding_status
            END
        WHERE embedding IS NOT NULL
           OR embedding_status IN ('completed', 'processing', 'rate_limited')
    """)
    op.alter_column(
        "repository_knowledge_chunks", "embedding",
        existing_type=EmbeddingVector(3072),
        type_=EmbeddingVector(1024),
        postgresql_using="NULL::vector(1024)",
        existing_nullable=True,
    )
    op.execute(
        "CREATE INDEX ix_repository_knowledge_embedding_hnsw "
        "ON repository_knowledge_chunks USING hnsw "
        "((embedding::halfvec(1024)) halfvec_cosine_ops) "
        "WITH (m=16, ef_construction=64) WHERE embedding IS NOT NULL"
    )


def downgrade():
    # A downgrade cannot recreate old-model vectors. Keep chunks and mark them
    # pending so the selected old provider can re-embed them after rollback.
    op.execute("DROP INDEX IF EXISTS ix_repository_knowledge_embedding_hnsw")
    op.execute("""
        UPDATE repository_knowledge_chunks
        SET embedding = NULL,
            embedding_status = CASE
                WHEN embedding_status IN ('completed', 'processing', 'rate_limited') THEN 'pending'
                ELSE embedding_status
            END
        WHERE embedding IS NOT NULL
           OR embedding_status IN ('completed', 'processing', 'rate_limited')
    """)
    op.alter_column(
        "repository_knowledge_chunks", "embedding",
        existing_type=EmbeddingVector(1024),
        type_=EmbeddingVector(3072),
        postgresql_using="NULL::vector(3072)",
        existing_nullable=True,
    )
    op.execute(
        "CREATE INDEX ix_repository_knowledge_embedding_hnsw "
        "ON repository_knowledge_chunks USING hnsw "
        "((embedding::halfvec(3072)) halfvec_cosine_ops) "
        "WITH (m=16, ef_construction=64) WHERE embedding IS NOT NULL"
    )
