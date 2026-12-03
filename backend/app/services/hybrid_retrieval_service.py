"""Dense + exact-token retrieval, reciprocal-rank fusion and optional reranking."""
from flask import current_app
import re

from ..models import RepositoryKnowledgeChunk
from .answer_generation_service import (AnswerGenerationError, generate_grounded_answer,
    insufficient_evidence_answer)
from .context_reconstruction_service import reconstruct_context
from .embedding_service import ModelProviderError, embed_texts, embedding_is_configured
from .keyword_search_service import keyword_search, overview_fallback_search
from .query_understanding_service import understand_query
from .reranking_service import rerank_candidates, reranker_is_configured
from .retrieval_utils import (are_near_duplicate_documents, is_application_source_chunk,
    is_document_chunk, lexical_terms)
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


def search_knowledge_base(repository, build, question):
    understood = understand_query(question)
    model = build.embedding_model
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
    for query in understood["queries"]:
        keyword_lists.append(keyword_search(repository.id, build.branch_name, build.commit_sha, model,
            query, int(current_app.config["RAG_KEYWORD_CANDIDATE_COUNT"]), understood.get("intents", [])))

    candidates = reciprocal_rank_fusion(dense_lists, keyword_lists)[:candidate_count]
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
    context = reconstruct_context(build, ranked,
        max_chunks=int(current_app.config["RAG_FINAL_CONTEXT_COUNT"]),
        max_tokens=int(current_app.config["RAG_CONTEXT_MAX_TOKENS"]),
        question=question, intents=understood["intents"], query_variants=understood["queries"])
    if overview_context_fallback:
        for item in context:
            item["retrieval_relationship"] = "overview_context"
    hits = []
    for item in context:
        hits.append(item)
    evidence_strength = evaluate_evidence(question, understood["queries"], hits)
    evidence_gaps = workflow_evidence_gaps(question, hits)
    if evidence_strength == "strong" and evidence_gaps:
        evidence_strength = "partial"
    overview_has_context = understood["category"] == "application_overview" and overview_context_fallback and bool(hits)
    insufficient_evidence = evidence_strength in {"none", "weak"} and not overview_has_context
    for item in hits:
        item["evidence_strength"] = "sufficient" if overview_has_context else evidence_strength
        item["evidence_gaps"] = evidence_gaps
    answer, answer_error = None, None
    if insufficient_evidence:
        answer = insufficient_evidence_answer()
    elif hits:
        try:
            answer = generate_grounded_answer(question, hits)
        except AnswerGenerationError as exc:
            answer_error = str(exc)
            answer = "I couldn't generate an answer right now. Please try again."
            warnings.append(answer_error)
            current_app.logger.warning("Repository answer generation unavailable repository_id=%s error_type=%s reason=%s",
                repository.id, type(exc).__name__, str(exc))
    current_app.logger.info("Repository question completed repository_id=%s commit=%s category=%s mode=%s evidence_strength=%s candidates=%s evidence=%s answer_generated=%s",
        repository.id, build.commit_sha, understood["category"], "hybrid" if semantic_search_completed else "keyword_only",
        "sufficient" if overview_has_context else evidence_strength, len(candidates), len(hits), bool(answer))
    return {"question": question, "answer": answer, "answer_error": answer_error,
        "query_category": understood["category"],
        "query_variants": len(understood["queries"]), "repository_id": repository.id,
        "project_id": repository.project_id, "commit_sha": build.commit_sha, "branch_name": build.branch_name,
        "retrieval_mode": "hybrid" if semantic_search_completed else "keyword_only",
        "embedding_model": model, "reranker_model": rerank_status["model"],
        "reranker_used": rerank_status["used"], "candidate_count": len(candidates),
        "insufficient_evidence": insufficient_evidence,
        "evidence_strength": "sufficient" if overview_has_context else evidence_strength,
        "evidence_gaps": evidence_gaps,
        "semantic_fallback_reason": warnings[0] if not semantic_search_completed and warnings else None,
        "message": ("No direct keyword match was found; showing repository source context instead." if overview_context_fallback
            else "No indexed evidence matched this question for the selected repository commit." if not hits else None),
        "warnings": warnings, "results": hits}
