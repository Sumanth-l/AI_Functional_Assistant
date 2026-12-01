"""Dimension-checked cosine search using pgvector halfvec HNSW expression index."""
import math
import re

from flask import current_app
from sqlalchemy import text

from ..extensions import db
from ..models import RepositoryKnowledgeChunk


def _literal(vector):
    return "[" + ",".join(format(float(value), ".9g") for value in vector) + "]"


def database_vector_dimensions():
    """Return the deployed embedding column dimension without assuming migrations ran."""
    if db.engine.dialect.name != "postgresql":
        return RepositoryKnowledgeChunk.embedding.type.dimensions
    vector_type = db.session.execute(text("""
        SELECT format_type(a.atttypid, a.atttypmod)
        FROM pg_attribute a
        JOIN pg_class t ON t.oid = a.attrelid
        WHERE t.relname = 'repository_knowledge_chunks'
          AND a.attname = 'embedding' AND NOT a.attisdropped
    """)).scalar()
    match = re.fullmatch(r"vector\((\d+)\)", vector_type or "")
    return int(match.group(1)) if match else None


def dense_search(repository_id, branch_name, commit_sha, model, vector, limit):
    dimensions = int(current_app.config["RAG_EMBEDDING_DIMENSIONS"])
    database_dimensions = database_vector_dimensions()
    if dimensions != database_dimensions:
        raise ValueError(f"Configured embedding dimensions ({dimensions}) do not match the database vector column ({database_dimensions}). Apply the pending embedding-dimension migration.")
    if len(vector) != dimensions:
        raise ValueError(f"Query embedding dimension mismatch: expected {dimensions}, got {len(vector)}.")
    if db.engine.dialect.name == "postgresql":
        # The dimension comes from application configuration and is checked
        # against the schema by the route and embedding adapter before use.
        statement = text(f"""
            SELECT id, (embedding::halfvec({dimensions}) <=> CAST(:query_vector AS halfvec({dimensions}))) AS distance
            FROM repository_knowledge_chunks
            WHERE repository_import_id = :repository_id AND branch_name = :branch_name
              AND commit_sha = :commit_sha AND embedding_model = :model
              AND embedding_status = 'completed' AND embedding IS NOT NULL
            ORDER BY embedding::halfvec({dimensions}) <=> CAST(:query_vector AS halfvec({dimensions})), id ASC
            LIMIT :limit
        """)
        rows = db.session.execute(statement, {"repository_id": repository_id, "branch_name": branch_name,
            "commit_sha": commit_sha, "model": model, "query_vector": _literal(vector), "limit": limit}).all()
        ids = [row.id for row in rows]
        chunks = {item.id: item for item in RepositoryKnowledgeChunk.query.filter(RepositoryKnowledgeChunk.id.in_(ids)).all()} if ids else {}
        return [{"chunk": chunks[row.id], "dense_distance": float(row.distance), "rank": rank}
                for rank, row in enumerate(rows, start=1) if row.id in chunks]

    candidates = RepositoryKnowledgeChunk.query.filter_by(repository_import_id=repository_id,
        branch_name=branch_name, commit_sha=commit_sha, embedding_model=model, embedding_status="completed").all()
    ranked = []
    query_norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    for chunk in candidates:
        stored = chunk.embedding or []
        if len(stored) != len(vector):
            continue
        norm = math.sqrt(sum(value * value for value in stored)) or 1.0
        similarity = sum(left * right for left, right in zip(vector, stored)) / (norm * query_norm)
        ranked.append((1 - similarity, chunk))
    ranked.sort(key=lambda item: (item[0], item[1].id))
    return [{"chunk": chunk, "dense_distance": distance, "rank": rank}
            for rank, (distance, chunk) in enumerate(ranked[:limit], start=1)]
