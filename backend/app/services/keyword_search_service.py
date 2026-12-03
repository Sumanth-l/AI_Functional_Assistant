"""PostgreSQL simple-config full-text search with a SQLite test fallback."""
from sqlalchemy import text

from ..extensions import db
from ..models import RepositoryKnowledgeChunk
from .retrieval_utils import deduplicate_document_candidates, keyword_relevance, lexical_terms


def keyword_search(repository_id, branch_name, commit_sha, model, query, limit, intent=None):
    terms = lexical_terms(query)[:32]
    if not terms:
        return []
    limit = max(1, int(limit))
    # Oversampling lets source-quality scoring and duplicate suppression run
    # before the fixed hybrid candidate limit is applied.
    fetch_limit = min(max(limit * 4, limit), 1000)
    if db.engine.dialect.name == "postgresql":
        ts_query = " | ".join(terms)
        statement = text("""
            SELECT id, ts_rank_cd(to_tsvector('simple', search_text), to_tsquery('simple', :query)) AS score
            FROM repository_knowledge_chunks
            WHERE repository_import_id = :repository_id AND branch_name = :branch_name
              AND commit_sha = :commit_sha AND embedding_model = :model
              AND embedding_status IN ('completed','pending','failed')
              AND to_tsvector('simple', search_text) @@ to_tsquery('simple', :query)
            ORDER BY score DESC, id ASC LIMIT :limit
        """)
        rows = db.session.execute(statement, {"repository_id": repository_id, "branch_name": branch_name,
            "commit_sha": commit_sha, "model": model, "query": ts_query, "limit": fetch_limit}).all()
        ids = [row.id for row in rows]
        chunks = {item.id: item for item in RepositoryKnowledgeChunk.query.filter(RepositoryKnowledgeChunk.id.in_(ids)).all()} if ids else {}
        ranked = []
        for row in rows:
            chunk = chunks.get(row.id)
            if chunk is None:
                continue
            raw_score = float(row.score)
            ranked.append((keyword_relevance(raw_score, chunk, query, intent), raw_score, chunk))
    else:
        candidates = RepositoryKnowledgeChunk.query.filter_by(repository_import_id=repository_id,
            branch_name=branch_name, commit_sha=commit_sha, embedding_model=model).filter(
            RepositoryKnowledgeChunk.embedding_status.in_(["completed", "pending", "failed"])).all()
        ranked = []
        for chunk in candidates:
            text_value = chunk.search_text.casefold()
            score = sum(text_value.count(term) / (1 + text_value.count(term) * 0.15) for term in terms)
            if score:
                ranked.append((keyword_relevance(score, chunk, query, intent), score, chunk))

    ranked.sort(key=lambda item: (-item[0], -item[1], item[2].id))
    candidates = [{"chunk": chunk, "keyword_score": adjusted_score, "rank": rank}
                  for rank, (adjusted_score, _raw_score, chunk) in enumerate(ranked, start=1)]
    candidates = deduplicate_document_candidates(candidates)
    return [{**item, "rank": rank} for rank, item in enumerate(candidates[:limit], start=1)]


def overview_fallback_search(repository_id, branch_name, commit_sha, model, limit):
    """Return traceable repository context when an overview question has no lexical hit.

    This is deliberately marked as contextual retrieval by the caller; it does not
    represent a direct query match or a generated application summary.
    """
    rows = RepositoryKnowledgeChunk.query.filter_by(repository_import_id=repository_id,
        branch_name=branch_name, commit_sha=commit_sha, embedding_model=model).filter(
        RepositoryKnowledgeChunk.embedding_status.in_(["completed", "pending", "failed"]),
        RepositoryKnowledgeChunk.chunk_type.in_(["application_overview", "file_context", "file_section"])).all()
    if not rows:
        return []

    def score(chunk):
        path = (chunk.file_path or "").casefold()
        text_value = (chunk.search_text or "").casefold()
        priority = 0
        if path.rsplit("/", 1)[-1] in {"readme", "readme.md", "readme.txt"}:
            priority += 100
        elif path.rsplit("/", 1)[-1] in {"package.json", "pyproject.toml", "requirements.txt", "index.html"}:
            priority += 50
        if chunk.chunk_type == "application_overview":
            priority += 80
        priority += sum(5 for term in ("application", "purpose", "video", "booking", "task", "user", "workflow", "feature", "server") if term in text_value)
        priority += min(len(chunk.original_content or ""), 4000) / 4000
        return priority

    rows.sort(key=lambda item: (-score(item), item.file_path or "", item.start_line or 0, item.id))
    return [{"chunk": chunk, "keyword_score": 0.0, "rank": rank}
            for rank, chunk in enumerate(rows[:limit], start=1)]
