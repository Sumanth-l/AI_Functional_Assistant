"""Dense + exact-token retrieval, reciprocal-rank fusion and optional reranking."""
from flask import current_app
import re

from ..extensions import db
from ..models import RepositoryKnowledgeChunk
from .answer_generation_service import (AnswerGenerationError, generate_grounded_answer,
    insufficient_evidence_answer)
from .application_context_service import get_application_context
from .context_reconstruction_service import reconstruct_context
from .chunking_service import estimate_tokens
from .embedding_service import ModelProviderError, embed_texts, embedding_is_configured
from .keyword_search_service import keyword_search, overview_fallback_search
from .module_inventory_service import format_module_inventory_answer, get_module_inventory
from .query_understanding_service import understand_query
from .reranking_service import rerank_candidates, reranker_is_configured
from .retrieval_utils import (are_near_duplicate_documents, is_application_source_chunk,
    is_document_chunk, lexical_terms, select_diverse_candidates)
from .vector_search_service import dense_search


def reciprocal_rank_fusion(dense_lists, keyword_lists, *, k=60):
    merged = {}
    document_representatives = []
    for method, lists in (("dense", dense_lists), ("keyword", keyword_lists)):
        for ranked in lists:
            for row in ranked:
                chunk = row["chunk"]
                target_id = chunk.id
                if is_document_chunk(chunk):
                    duplicate = next((item for item in document_representatives
                        if are_near_duplicate_documents(chunk, item)), None)
                    if duplicate is not None:
                        target_id = duplicate.id
                    else:
                        document_representatives.append(chunk)
                item = merged.setdefault(target_id, {"chunk": chunk if target_id == chunk.id else duplicate,
                    "rrf_score": 0.0,
                    "dense_distance": None, "keyword_score": None})
                item["rrf_score"] += 1.0 / (k + row["rank"])
                if method == "dense":
                    distance = row.get("dense_distance")
                    item["dense_distance"] = min(item["dense_distance"], distance) if item["dense_distance"] is not None else distance
                else:
                    score = row.get("keyword_score", 0.0)
                    item["keyword_score"] = max(item["keyword_score"] or 0.0, score)
    return sorted(merged.values(), key=lambda item: (-item["rrf_score"], item["chunk"].id))


_GENERIC_EVIDENCE_TERMS = {
    "action", "api", "application", "backend", "business", "call", "client", "code",
    "component", "controller", "create", "database", "endpoint", "event", "feature",
    "file", "flow", "frontend", "function", "handler", "implementation", "integration",
    "model", "module", "process", "request", "response", "route", "service", "system",
    "receive", "real", "time", "another", "sends", "user", "workflow", "workflows",
}


def evaluate_evidence(question, query_variants, hits):
    """Classify evidence conservatively; retrieval rank alone is not proof."""
    if not hits:
        return "none"
    question_terms = lexical_terms(question)
    expanded_terms = lexical_terms(" ".join(query_variants or []))
    discriminators = {term for term in expanded_terms if term not in _GENERIC_EVIDENCE_TERMS
        and len(term) >= 4}
    discriminators.update(term for term in question_terms if term not in _GENERIC_EVIDENCE_TERMS
        and len(term) >= 4)
    identifiers = {term.casefold() for term in re.findall(
        r"\b(?:[A-Za-z]+[A-Z][A-Za-z0-9]*|[A-Za-z0-9]+_[A-Za-z0-9_]+)\b", question)}
    direct = [item for item in hits if item.get("retrieval_relationship", "direct_match") == "direct_match"]
    best_partial = False
    best_strong = False
    for item in direct:
        text = " ".join(str(item.get(key) or "") for key in
            ("file_path", "entity_name", "chunk_type", "original_content")).casefold()
        matched = {term for term in discriminators if term in text}
        exact_identifier = any(identifier in text for identifier in identifiers)
        source = is_application_source_chunk(item)
        keyword_score = float(item.get("keyword_score") or 0)
        distance = item.get("dense_distance")
        semantic_match = distance is not None and float(distance) <= 0.28
        if source and (exact_identifier or (len(matched) >= 2 and
                (keyword_score >= 2.5 or semantic_match))):
            best_strong = True
        if source and len(matched) >= 1 and (keyword_score >= 2.25 or semantic_match):
            best_partial = True
    return "strong" if best_strong else "partial" if best_partial else "weak"


def workflow_evidence_gaps(question, hits):
    """Report requested workflow layers not actually represented in evidence."""
    if not re.search(r"\b(complete|entire|full|end.to.end|trace|through)\b", question or "", re.I):
        return []
    text = " ".join(" ".join(str(item.get(key) or "") for key in
        ("file_path", "chunk_type", "entity_name", "original_content")) for item in hits).casefold()
    requested = []
    if re.search(r"\b(frontend|front end|client|screen|browser)\b", question, re.I):
        requested.append(("frontend_action", bool(re.search(r"frontend|client|components?|pages?/|ui/|browser", text))))
    if re.search(r"\b(backend|api|endpoint|route|controller|service)\b", question, re.I):
        requested.append(("backend_request_handling", bool(re.search(r"backend|server|api|route|controller|service|/api/|http", text))))
    if re.search(r"\b(socket(?:\.io)?|real[ -]?time|websocket|live delivery)\b", question, re.I):
        requested.append(("real_time_delivery", bool(re.search(r"socket|websocket|\.emit|\.on\b|newmessage|subscribe", text))))
    if re.search(r"\b(database|stored|storage|persist(?:ed|ence)?)\b", question, re.I):
        persistence_evidence = (re.search(r"database_model|database_table", text)
            or re.search(r"(?:\.save|\.create|\.insert|\.upsert|\.execute)\s*\(|insert\s+into|prisma\.[a-z_]+|db\.session", text))
        requested.append(("database_persistence", bool(persistence_evidence)))
    if re.search(r"\b(receiv(?:e|ing)|recipient|receiver|deliver(?:y|ed))\b", question, re.I):
        requested.append(("receiving_side", bool(re.search(r"recipient|receiver|receiv|newmessage|subscribe|socket\.on|listener", text))))
    return [name for name, present in requested if not present]


def _trace_item(item):
    chunk = item.get("chunk") if isinstance(item, dict) else None
    get = chunk.get if isinstance(chunk, dict) else lambda key, default=None: getattr(chunk, key, default)
    return {"path": item.get("file_path") or get("file_path"),
        "chunk_type": item.get("chunk_type") or get("chunk_type"),
        "module": item.get("module_name") or item.get("module_id") or get("module_id"),
        "rank": item.get("rank"), "score": item.get("keyword_score"),
        "distance": item.get("dense_distance"),
        "relationship": item.get("retrieval_relationship")}


def _debug_trace(question, plan, keyword_lists, dense_lists, fused, reconstructed, final):
    if not current_app.config.get("RAG_RETRIEVAL_DEBUG", False):
        return
    current_app.logger.info("RAG retrieval debug intent=%s scope=%s strategy=%s topic_terms=%s expansions=%s",
        plan.get("intent"), plan.get("scope"), plan.get("strategy"), plan.get("topic_terms"),
        plan.get("queries", [])[1:])
    for index, rows in enumerate(keyword_lists):
        current_app.logger.info("RAG retrieval debug stage=keyword query_index=%s hits=%s",
            index, [_trace_item(row) for row in rows[:10]])
    for index, rows in enumerate(dense_lists):
        current_app.logger.info("RAG retrieval debug stage=dense query_index=%s hits=%s",
            index, [_trace_item(row) for row in rows[:10]])
    if not dense_lists:
        current_app.logger.info("RAG retrieval debug stage=dense hits=[] reason=embedding_unavailable_or_no_query_vector")
    if not keyword_lists:
        current_app.logger.info("RAG retrieval debug stage=keyword hits=[] reason=no_query_terms")
    current_app.logger.info("RAG retrieval debug stage=rrf top10=%s",
        [_trace_item(row) for row in fused[:10]])
    current_app.logger.info("RAG retrieval debug stage=reconstruction additions=%s",
        [_trace_item(row) for row in reconstructed if row.get("retrieval_relationship") != "direct_match"])
    current_app.logger.info("RAG retrieval debug stage=final_evidence=%s", [_trace_item(row) for row in final])


def search_knowledge_base(repository, build, question):
    understood = understand_query(question)
    repository_id = repository.id
    project_id = repository.project_id
    branch_name = build.branch_name
    commit_sha = build.commit_sha
    model = build.embedding_model
    if understood["category"] == "module_inventory":
        # Module inventory is already persisted as commit-scoped analysis data.
        # Use that authoritative list directly instead of asking semantic search
        # to reconstruct an inventory from arbitrary code/document chunks.
        hits = get_module_inventory(repository, build)
        insufficient = not bool(hits)
        answer = format_module_inventory_answer(hits)
        current_app.logger.info(
            "Repository module inventory answered repository_id=%s commit=%s modules=%s sufficient=%s",
            repository.id, build.commit_sha, len(hits), not insufficient)
        return {"question": question, "answer": answer, "answer_error": None,
            "query_category": "module_inventory", "query_variants": len(understood["queries"]),
            "retrieval_plan": {key: understood[key] for key in ("intent", "scope", "topic_terms", "strategy")},
            "repository_id": repository.id, "project_id": repository.project_id,
            "commit_sha": build.commit_sha, "branch_name": build.branch_name,
            "retrieval_mode": "analysis_records", "embedding_model": model,
            "reranker_model": None, "reranker_used": False, "candidate_count": len(hits),
            "insufficient_evidence": insufficient,
            "evidence_strength": "sufficient" if hits else "none", "evidence_gaps": [],
            "semantic_fallback_reason": None, "message": None, "warnings": [], "results": hits}
    dense_lists, keyword_lists = [], []
    warnings = []
    semantic_search_completed = False
    candidate_count = int(current_app.config["RAG_RERANK_CANDIDATE_COUNT"])
    if embedding_is_configured():
        try:
            vectors = embed_texts(understood["queries"], input_type="query")
            for vector in vectors:
                dense_lists.append(dense_search(repository.id, build.branch_name, build.commit_sha, model,
                    vector, int(current_app.config["RAG_DENSE_CANDIDATE_COUNT"])))
            semantic_search_completed = True
        except ModelProviderError as exc:
            warnings.append(str(exc))
    else:
        if current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama":
            warnings.append("Semantic retrieval is unavailable. Check the Ollama connection and configured embedding model.")
        else:
            warnings.append("Semantic retrieval is unavailable until the configured embedding endpoint is available.")
    keyword_limit = int(current_app.config["RAG_KEYWORD_CANDIDATE_COUNT"])
    if understood["scope"] in {"broad_overview", "architecture", "enhancement"}:
        keyword_limit = max(keyword_limit, int(current_app.config["RAG_RERANK_CANDIDATE_COUNT"]) * 2)
    for query in understood["queries"]:
        keyword_lists.append(keyword_search(repository.id, build.branch_name, build.commit_sha, model,
            query, keyword_limit, understood.get("intents", [])))

    fused = reciprocal_rank_fusion(dense_lists, keyword_lists)
    candidates = fused[:candidate_count]
    if understood["category"] != "application_overview":
        # Generated overview summaries and lockfiles describe repository
        # purpose, not how a specific feature is implemented. Keep them out
        # when source/workflow evidence is available for a focused question.
        implementation_candidates = [item for item in candidates
            if item["chunk"].chunk_type != "application_overview"
            and not (item["chunk"].file_path or "").casefold().endswith(("package-lock.json", "yarn.lock", "pnpm-lock.yaml"))]
        if implementation_candidates:
            candidates = implementation_candidates
    creation_route_ids = set()
    creation_intent = bool(re.search(r"\b(creat(?:e|es|ed|ing|ion)|new|add|submit)\b", question, re.I))
    if understood["category"] == "api_behaviour" and creation_intent:
        generic_terms = {"what", "which", "where", "when", "why", "how", "does", "the", "use", "of",
            "creation", "create", "created", "creating", "route", "routes", "endpoint", "api", "post"}
        subject_terms = [term.casefold() for term in re.findall(r"[A-Za-z0-9_]+", question)
            if len(term) > 2 and term.casefold() not in generic_terms]
        # Exact POST route chunks can rank below list/update routes because the
        # shared file path contains generic words like "task" and "route".
        # Add the source-declared create endpoint for the asked subject so the
        # answer is grounded in its handler instead of a neighboring GET route.
        route_chunks = RepositoryKnowledgeChunk.query.filter_by(repository_import_id=repository.id,
            branch_name=build.branch_name, commit_sha=build.commit_sha, embedding_model=model,
            chunk_type="api_route", embedding_status="completed").all()
        for chunk in route_chunks:
            if not (chunk.entity_name or "").upper().startswith("POST "):
                continue
            if subject_terms and not any(term in (chunk.file_path or "").casefold() for term in subject_terms):
                continue
            creation_route_ids.add(chunk.id)
            if not any(item["chunk"].id == chunk.id for item in candidates):
                candidates.insert(0, {"chunk": chunk, "rrf_score": 1.0, "dense_distance": None,
                    "keyword_score": None, "rank": 0})
    candidates = candidates[:candidate_count]
    overview_context_fallback = False
    # Broad overview questions often contain generic words that produce weak
    # lexical hits in arbitrary source files. Prefer README/config overview
    # evidence for those questions, and use it as a traceable fallback when a
    # specific query has no direct retrieval hits.
    if understood["category"] == "application_overview" or not candidates:
        fallback = overview_fallback_search(repository.id, build.branch_name, build.commit_sha,
            model, int(current_app.config["RAG_KEYWORD_CANDIDATE_COUNT"]))
        if fallback:
            candidates = [{"chunk": item["chunk"], "rrf_score": 0.0,
                "dense_distance": None, "keyword_score": item.get("keyword_score", 0.0),
                "retrieval_relationship": "overview_context"} for item in fallback]
            overview_context_fallback = True
    ranked, rerank_status = rerank_candidates(question, candidates)
    if creation_route_ids:
        # Keep the explicit create handler first even when an optional
        # reranker is configured; endpoint intent is a hard retrieval signal.
        ranked.sort(key=lambda item: (item["chunk"].id not in creation_route_ids,
            -(item.get("reranker_score") if item.get("reranker_score") is not None else item.get("rrf_score", 0))))
    if rerank_status.get("warning"):
        warnings.append(rerank_status["warning"])
    # Source-path diversity prevents one large router/model file from taking every context slot.
    diverse, source_counts = [], {}
    for item in ranked:
        chunk = item["chunk"]
        source_key = chunk.file_path or f"{chunk.chunk_type}:{chunk.entity_name}"
        per_source_limit = max(1, int(current_app.config.get("RAG_MAX_DIRECT_CHUNKS_PER_FILE", 2)))
        if source_counts.get(source_key, 0) >= per_source_limit:
            continue
        source_counts[source_key] = source_counts.get(source_key, 0) + 1
        diverse.append(item)
        if len(diverse) >= int(current_app.config["RAG_RERANK_CANDIDATE_COUNT"]):
            break
    ranked = diverse
    broad_scope = understood["scope"] in {"broad_overview", "architecture", "enhancement"}
    structured = get_application_context(repository, build,
        max_items=max(1, (int(current_app.config["RAG_FINAL_CONTEXT_COUNT"]) * 3 + 4) // 5),
        max_tokens=max(1, int(current_app.config["RAG_CONTEXT_MAX_TOKENS"] * 0.6)),
        include_signals=understood["intent"] == "enhancement_impact",
        min_modules=int(current_app.config.get("RAG_BROAD_MIN_MODULES", 3)),
        aggregate_signals=True) if broad_scope else []

    # A focused topic must have either direct textual support or a strong
    # semantic/keyword score. Generic ranking alone is not enough to answer.
    topic_terms = understood.get("topic_terms") or []
    topic_candidates = []
    for item in candidates:
        chunk = item["chunk"]
        candidate_text = " ".join(str(getattr(chunk, field, "") or "") for field in
            ("file_path", "entity_name", "chunk_type", "original_content", "search_text")).casefold()
        direct_topic = any(term.casefold() in candidate_text for term in topic_terms)
        dense_relevant = item.get("dense_distance") is not None and float(item["dense_distance"]) <= float(
            current_app.config.get("RAG_RELEVANCE_MAX_DENSE_DISTANCE", 0.22))
        keyword_relevant = float(item.get("keyword_score") or 0) >= float(
            current_app.config.get("RAG_RELEVANCE_MIN_KEYWORD_SCORE", 5.0))
        if direct_topic or dense_relevant or keyword_relevant:
            topic_candidates.append(item)
    structured_topic_match = any(any(term.casefold() in str(item.get("original_content", "")).casefold()
        or term.casefold() in str(item.get("entity_name", "")).casefold() for term in topic_terms)
        for item in structured)
    no_relevant_evidence = bool(topic_terms) and not topic_candidates and not structured_topic_match
    if no_relevant_evidence:
        _debug_trace(question, understood, keyword_lists, dense_lists, fused, [], [])
        answer = insufficient_evidence_answer()
        current_app.logger.info("Repository question has no relevant evidence repository_id=%s commit=%s scope=%s topics=%s",
            repository.id, build.commit_sha, understood["scope"], topic_terms)
        return {"question": question, "answer": answer, "answer_error": None,
            "query_category": understood["category"], "query_variants": len(understood["queries"]),
            "retrieval_plan": {key: understood[key] for key in ("intent", "scope", "topic_terms", "strategy")},
            "repository_id": repository.id, "project_id": repository.project_id,
            "commit_sha": build.commit_sha, "branch_name": build.branch_name,
            "retrieval_mode": "hybrid" if semantic_search_completed else "keyword_only",
            "embedding_model": model, "reranker_model": rerank_status["model"],
            "reranker_used": rerank_status["used"], "candidate_count": len(candidates),
            "retrieval_status": "no_relevant_evidence", "insufficient_evidence": True,
            "evidence_strength": "weak" if candidates else "none", "evidence_gaps": [],
            "semantic_fallback_reason": warnings[0] if not semantic_search_completed and warnings else None,
            "message": "No indexed evidence matched this question for the selected repository commit.",
            "warnings": warnings, "results": []}

    direct_candidates = ranked
    if broad_scope:
        direct_candidates = select_diverse_candidates(ranked,
            max_count=int(current_app.config["RAG_RERANK_CANDIDATE_COUNT"]),
            max_per_file=int(current_app.config.get("RAG_BROAD_MAX_CHUNKS_PER_FILE", 2)),
            max_per_module=int(current_app.config.get("RAG_BROAD_MAX_CHUNKS_PER_MODULE", 2)),
            min_modules=int(current_app.config.get("RAG_BROAD_MIN_MODULES", 3)),
            mmr_penalty=float(current_app.config.get("RAG_BROAD_MMR_PENALTY", 0.35)))

    max_chunks = int(current_app.config["RAG_FINAL_CONTEXT_COUNT"])
    max_tokens = int(current_app.config["RAG_CONTEXT_MAX_TOKENS"])
    structured = structured[:max_chunks]
    structured_tokens = sum(estimate_tokens(item.get("original_content", "")) for item in structured)
    source_chunk_limit = max(0, max_chunks - len(structured)) if broad_scope else max_chunks
    source_token_limit = max(0, max_tokens - structured_tokens) if broad_scope else max_tokens
    reconstructed = reconstruct_context(build, direct_candidates,
        max_chunks=source_chunk_limit, max_tokens=source_token_limit,
        question=question, intents=understood["intents"], query_variants=understood["queries"],
        broad_scope=broad_scope)
    context = [*structured, *reconstructed] if broad_scope else reconstructed
    if overview_context_fallback:
        for item in context:
            item["retrieval_relationship"] = "overview_context"
    hits = []
    for item in context:
        hits.append(item)
    _debug_trace(question, understood, keyword_lists, dense_lists, fused, reconstructed, hits)
    evidence_strength = evaluate_evidence(question, understood["queries"], hits)
    evidence_gaps = workflow_evidence_gaps(question, hits)
    if evidence_strength == "strong" and evidence_gaps:
        evidence_strength = "partial"
    overview_has_context = understood["category"] == "application_overview" and overview_context_fallback and bool(hits)
    structured_has_context = broad_scope and any(item.get("evidence_strength") == "strong" for item in structured)
    insufficient_evidence = evidence_strength in {"none", "weak"} and not overview_has_context
    if structured_has_context:
        insufficient_evidence = False
        evidence_strength = "partial" if any(item.get("evidence_strength") == "partial" for item in structured) else "strong"
    for item in hits:
        if overview_has_context:
            item["evidence_strength"] = "sufficient"
        elif not broad_scope or not item.get("evidence_strength"):
            item["evidence_strength"] = evidence_strength
        item["evidence_gaps"] = list(dict.fromkeys([*(item.get("evidence_gaps") or []), *evidence_gaps]))
    answer, answer_error = None, None
    if insufficient_evidence:
        answer = insufficient_evidence_answer()
    elif hits:
        try:
            # Retrieval above is read-only. Release its implicit SQLAlchemy
            # transaction before waiting on the answer model so a remote
            # PostgreSQL connection (for example Neon) is not held idle for
            # the full model-generation timeout.
            db.session.rollback()
            answer = generate_grounded_answer(question, hits)
        except AnswerGenerationError as exc:
            answer_error = str(exc)
            answer = "I couldn't generate an answer right now. Please try again."
            warnings.append(answer_error)
            current_app.logger.warning("Repository answer generation unavailable repository_id=%s error_type=%s reason=%s",
                repository_id, type(exc).__name__, str(exc))
    current_app.logger.info("Repository question completed repository_id=%s commit=%s category=%s mode=%s evidence_strength=%s candidates=%s evidence=%s answer_generated=%s",
        repository_id, commit_sha, understood["category"], "hybrid" if semantic_search_completed else "keyword_only",
        "sufficient" if overview_has_context else evidence_strength, len(candidates), len(hits), bool(answer))
    return {"question": question, "answer": answer, "answer_error": answer_error,
        "query_category": understood["category"],
        "retrieval_plan": {key: understood[key] for key in ("intent", "scope", "topic_terms", "strategy")},
        "query_variants": len(understood["queries"]), "repository_id": repository_id,
        "project_id": project_id, "commit_sha": commit_sha, "branch_name": branch_name,
        "retrieval_mode": "hybrid" if semantic_search_completed else "keyword_only",
        "embedding_model": model, "reranker_model": rerank_status["model"],
        "reranker_used": rerank_status["used"], "candidate_count": len(candidates),
        "retrieval_status": "no_relevant_evidence" if insufficient_evidence else "completed",
        "insufficient_evidence": insufficient_evidence,
        "evidence_strength": "sufficient" if overview_has_context else evidence_strength,
        "evidence_gaps": evidence_gaps,
        "semantic_fallback_reason": warnings[0] if not semantic_search_completed and warnings else None,
        "message": ("No direct keyword match was found; showing repository source context instead." if overview_context_fallback
            else "No indexed evidence matched this question for the selected repository commit." if not hits else None),
        "warnings": warnings, "results": hits}
