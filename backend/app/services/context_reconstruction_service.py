"""Reconstruct focused, commit-scoped evidence around ranked retrieval hits."""
from flask import current_app

from ..extensions import db
from ..models import FunctionalModuleRelationship, RepositoryKnowledgeChunk
from .chunking_service import estimate_tokens
from .retrieval_utils import (is_application_source_chunk, is_document_chunk,
    keyword_relevance, lexical_terms)


_EXPANSION_EXCLUDED_STATUSES = {"parent_only", "skipped_secret"}
_BROAD_CONTEXT_TERMS = {
    "application", "backend", "component", "controller", "database", "endpoint", "feature",
    "file", "frontend", "function", "handler", "implementation", "integration", "model",
    "module", "process", "request", "response", "route", "service", "store", "system", "user",
    "workflow", "workflows", "complete", "entire", "full", "trace", "through", "real", "time",
}


def _component_layers(chunk):
    path = (getattr(chunk, "file_path", None) or "").casefold()
    name = (getattr(chunk, "entity_name", None) or "").casefold()
    kind = (getattr(chunk, "chunk_type", None) or "").casefold()
    content = (getattr(chunk, "original_content", None) or "").casefold()
    text = " ".join((path, name, content))
    layers = set()
    if ("socket" in text or "websocket" in text or "realtime" in text
            or "real-time" in text or ".emit(" in content or ".on(" in content):
        layers.add("realtime")
    if (kind in {"database_model", "database_table", "database_relationship"}
            or any(part in path for part in ("/models/", "/model/", "/schema/", "/schemas/", "/database/", "/db/"))
            or "prisma." in content):
        layers.add("database")
    if ("frontend" in path or "client/" in path or "/components/" in path or "/pages/" in path
            or kind in {"react_component", "frontend_action"}):
        layers.add("frontend")
    if ("backend" in path or "/server/" in path or "/routes/" in path or "/controllers/" in path
            or "/services/" in path or kind in {"api_route", "controller", "service", "middleware"}):
        layers.add("backend")
    return layers


def _requested_layers(question):
    value = (question or "").casefold()
    requested = []
    if any(term in value for term in ("frontend", "front end", "client", "screen", "browser")):
        requested.append("frontend")
    if any(term in value for term in ("backend", "api", "route", "controller", "service")):
        requested.append("backend")
    if any(term in value for term in ("socket", "real-time", "realtime", "websocket", "receiving user")):
        requested.append("realtime")
    if any(term in value for term in ("database", "stored", "storage", "persist")):
        requested.append("database")
    return requested


def _in_build_scope(chunk, build):
    return bool(chunk) and (chunk.repository_import_id == build.repository_import_id
        and chunk.branch_name == build.branch_name
        and chunk.commit_sha == build.commit_sha
        and chunk.embedding_model == build.embedding_model
        and (build.project_id is None or chunk.project_id == build.project_id))


def _fit_content(content, budget):
    """Return complete leading lines that fit the remaining estimated-token budget."""
    if budget <= 0:
        return ""
    if estimate_tokens(content) <= budget:
        return content
    lines = []
    for line in str(content or "").splitlines():
        candidate = "\n".join([*lines, line])
        if estimate_tokens(candidate) > budget:
            break
        lines.append(line)
    if lines:
        return "\n".join(lines)
    # A minified/single-line chunk can exceed the entire remaining budget.
    # Clip a prefix by the same estimator rather than exceeding the budget.
    value = str(content or "")
    low, high, best = 0, len(value), 0
    while low <= high:
        middle = (low + high) // 2
        if estimate_tokens(value[:middle]) <= budget:
            best = middle
            low = middle + 1
        else:
            high = middle - 1
    return value[:best].rstrip()


def reconstruct_context(build, ranked, *, max_chunks, max_tokens, question="", intents=None, query_variants=None,
                        broad_scope=False):
    """Select direct and explicitly related chunks without crossing build scope.

    Direct evidence is preferred, with a configurable portion reserved for
    complementary same-file and recorded module evidence. Token counting uses
    the same conservative lexical/UTF-8 estimate as repository chunking.
    """
    if not ranked or max_chunks <= 0 or max_tokens <= 0:
        return []

    max_chunks = int(max_chunks)
    max_tokens = int(max_tokens)
    effective_query = " ".join([question or ""] + list(query_variants or []))
    query_terms = [term for term in lexical_terms(effective_query) if term not in _BROAD_CONTEXT_TERMS]
    direct_limit = max_chunks if broad_scope else max(1, min(max_chunks, int(current_app.config.get(
        "RAG_CONTEXT_DIRECT_CHUNK_COUNT", max_chunks - min(4, max_chunks - 1)))))
    seen = set()
    result = []
    used_tokens = 0

    def append(chunk, *, relationship, score_data=None):
        nonlocal used_tokens
        if not chunk or chunk.id in seen or not _in_build_scope(chunk, build):
            return False
        remaining = max_tokens - used_tokens
        content = _fit_content(chunk.original_content or "", remaining)
        if not content:
            return False
        tokens = estimate_tokens(content)
        item = chunk.to_dict()
        item["original_content"] = content
        item["context_truncated"] = content != (chunk.original_content or "")
        item["retrieval_relationship"] = relationship
        if score_data:
            item.update(score_data)
        seen.add(chunk.id)
        used_tokens += tokens
        result.append(item)
        return True

    # Preserve retrieved ordering for direct evidence, but limit it so reliable
    # hierarchy/module edges can contribute complementary implementation layers.
    for hit in ranked[:direct_limit]:
        append(hit["chunk"], relationship=hit.get("retrieval_relationship", "direct_match"), score_data={
            "dense_distance": hit.get("dense_distance"), "keyword_score": hit.get("keyword_score"),
            "rrf_score": hit.get("rrf_score"), "reranker_score": hit.get("reranker_score")})
        if len(result) >= max_chunks or used_tokens >= max_tokens:
            return result

    # Broad questions already receive structured summaries and diversified
    # direct evidence. Expanding siblings/parents here would let one popular
    # feature dominate the rest of the application context.
    if broad_scope:
        return result

    scoped_hits = [hit for hit in ranked if _in_build_scope(hit.get("chunk"), build)]
    source_hits = scoped_hits[:direct_limit]
    direct_paths = {}
    for item in result:
        path = item.get("file_path") or ""
        direct_paths[path] = direct_paths.get(path, 0) + 1

    # Fill remaining direct slots with complementary, independently retrieved
    # source evidence. This links layers through shared query evidence without
    # asserting an unrecorded dependency edge.
    complementary_limit = max(0, int(current_app.config.get(
        "RAG_CONTEXT_COMPLEMENTARY_CHUNK_COUNT", max_chunks - direct_limit)))
    complementary_added = 0
    max_per_file = max(1, int(current_app.config.get("RAG_MAX_CONTEXT_CHUNKS_PER_FILE", 2)))
    remaining_hits = scoped_hits[direct_limit:]
    requested_layers = _requested_layers(question)
    covered_layers = set().union(*(_component_layers(hit["chunk"]) for hit in scoped_hits[:direct_limit])) if scoped_hits[:direct_limit] else set()

    def add_complementary(hit):
        nonlocal complementary_added
        chunk = hit["chunk"]
        path = chunk.file_path or ""
        if (not is_application_source_chunk(chunk) or is_document_chunk(chunk)
                or direct_paths.get(path, 0) >= max_per_file):
            return False
        text = " ".join((path, chunk.entity_name or "", chunk.original_content or "")).casefold()
        matched_terms = {term for term in query_terms if len(term) >= 4 and term not in _BROAD_CONTEXT_TERMS
            and term in text}
        if not matched_terms:
            return False
        appended = append(chunk, relationship="direct_match", score_data={
            "context_role": "complementary_retrieval", "dense_distance": hit.get("dense_distance"),
            "keyword_score": hit.get("keyword_score"), "rrf_score": hit.get("rrf_score"),
            "reranker_score": hit.get("reranker_score")})
        if appended:
            direct_paths[path] = direct_paths.get(path, 0) + 1
            complementary_added += 1
            return True
        return False

    # For explicit end-to-end questions, prefer verified retrieved chunks from
    # any requested layers that are missing from the initial rank slice.
    for layer in requested_layers:
        if layer in covered_layers:
            continue
        for hit in remaining_hits:
            if layer not in _component_layers(hit["chunk"]):
                continue
            if add_complementary(hit):
                covered_layers.add(layer)
                break
        if complementary_added >= complementary_limit or len(result) >= max_chunks:
            break

    for hit in remaining_hits:
        if complementary_added >= complementary_limit or len(result) >= max_chunks or used_tokens >= max_tokens:
            break
        if add_complementary(hit):
            covered_layers.update(_component_layers(hit["chunk"]))

    # Add relevant sibling chunks, including multiple functions from one file.
    # This preserves distinct code evidence rather than applying document dedupe.
    sibling_rows = {}
    sibling_counts = {}
    explicit_parent_ids = {hit["chunk"].parent_chunk_id for hit in source_hits
        if hit["chunk"].parent_chunk_id}
    sibling_paths = set()
    for hit in source_hits:
        source = hit["chunk"]
        if not source.file_path or source.file_path in sibling_paths:
            continue
        sibling_paths.add(source.file_path)
        rows = RepositoryKnowledgeChunk.query.filter_by(
            repository_import_id=build.repository_import_id, branch_name=build.branch_name,
            commit_sha=build.commit_sha, embedding_model=build.embedding_model,
            file_path=source.file_path).filter(
                RepositoryKnowledgeChunk.embedding_status.notin_(_EXPANSION_EXCLUDED_STATUSES)).all()
        for chunk in rows:
            if chunk.id not in seen and chunk.id not in explicit_parent_ids and _in_build_scope(chunk, build):
                text = " ".join((chunk.file_path or "", chunk.entity_name or "",
                    chunk.original_content or "")).casefold()
                if any(term in text for term in query_terms):
                    score = keyword_relevance(0, chunk, effective_query, intents)
                    sibling_rows[chunk.id] = (score, chunk)
    siblings = sorted(sibling_rows.values(), key=lambda row: (-row[0], row[1].start_line or 0, row[1].id))
    for score, chunk in siblings:
        path = chunk.file_path or ""
        if sibling_counts.get(path, 0) >= int(current_app.config.get("RAG_CONTEXT_SAME_FILE_MAX_EXTRA", 1)):
            continue
        before = len(result)
        append(chunk, relationship="same_file_relevance", score_data={"context_relevance": score})
        if len(result) > before:
            sibling_counts[path] = sibling_counts.get(path, 0) + 1
        if len(result) >= max_chunks or used_tokens >= max_tokens:
            return result

    # Parent evidence is usually the closest safe explanation of a function or
    # route. Include the explicit parent chain before broader module neighbors.
    for hit in source_hits:
        parent_id = hit["chunk"].parent_chunk_id
        visited_parents = set()
        while parent_id and parent_id not in visited_parents and len(result) < max_chunks:
            visited_parents.add(parent_id)
            parent = db.session.get(RepositoryKnowledgeChunk, parent_id)
            if not parent or not _in_build_scope(parent, build):
                break
            append(parent, relationship="hierarchical_parent")
            parent_id = parent.parent_chunk_id
            if used_tokens >= max_tokens:
                return result

    # Follow only persisted module relationships tied to this build's analysis.
    analysis_id = build.functional_analysis_id
    if analysis_id:
        module_ids = {hit["chunk"].module_id for hit in source_hits if hit["chunk"].module_id}
        related_module_ids = set()
        if module_ids:
            relations = FunctionalModuleRelationship.query.filter_by(
                analysis_id=analysis_id, repository_import_id=build.repository_import_id,
                commit_sha=build.commit_sha).filter(
                (FunctionalModuleRelationship.source_module_id.in_(module_ids)) |
                (FunctionalModuleRelationship.target_module_id.in_(module_ids))).all()
            if build.project_id is not None:
                relations = [relation for relation in relations if relation.project_id == build.project_id]
            for relation in relations:
                related_module_ids.add(relation.target_module_id)
                related_module_ids.add(relation.source_module_id)
        related_module_ids -= module_ids
        if related_module_ids:
            related_chunks = RepositoryKnowledgeChunk.query.filter_by(
                repository_import_id=build.repository_import_id, branch_name=build.branch_name,
                commit_sha=build.commit_sha, embedding_model=build.embedding_model).filter(
                RepositoryKnowledgeChunk.module_id.in_(related_module_ids),
                RepositoryKnowledgeChunk.embedding_status.notin_(_EXPANSION_EXCLUDED_STATUSES)).all()
            related = sorted(((keyword_relevance(0, chunk, effective_query, intents), chunk)
                for chunk in related_chunks if _in_build_scope(chunk, build)
                and any(term in " ".join((chunk.file_path or "", chunk.entity_name or "",
                    chunk.original_content or "")).casefold() for term in query_terms)),
                key=lambda row: (-row[0], row[1].start_line or 0, row[1].id))
            min_score = float(current_app.config.get("RAG_CONTEXT_RELATED_MIN_SCORE", 0.5))
            for score, chunk in related:
                if score < min_score:
                    continue
                append(chunk, relationship="recorded_module_relationship",
                    score_data={"context_relevance": score})
                if len(result) >= max_chunks or used_tokens >= max_tokens:
                    return result

    return result
