from pathlib import Path

from app.models import RepositoryKnowledgeChunk


def test_ollama_migration_resizes_column_and_rebuilds_supported_halfvec_index():
    path = Path(__file__).parents[1] / "migrations" / "versions" / "d870c4f29a61_use_ollama_embedding_dimensions.py"
    source = path.read_text(encoding="utf-8")
    assert 'revision = "d870c4f29a61"' in source
    assert 'down_revision = "b27e6a41c905"' in source
    assert "EmbeddingVector(3072)" in source
    assert "EmbeddingVector(1024)" in source
    assert "NULL::vector(1024)" in source
    assert "NULL::vector(3072)" in source
    assert "embedding::halfvec(1024)" in source
    assert "halfvec_cosine_ops" in source
    assert "DELETE FROM" not in source.upper()
    assert "UPDATE repository_knowledge_chunks" in source
    assert RepositoryKnowledgeChunk.embedding.type.dimensions == 1024


def test_embedding_column_uses_1024_dimensions_in_application_model():
    assert RepositoryKnowledgeChunk.embedding.type.dimensions == 1024
