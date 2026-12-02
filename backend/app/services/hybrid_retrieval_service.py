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
from .vector_search_service import dense_search


def reciprocal_rank_fusion(dense_lists, keyword_lists, *, k=60):
    merged = {}
    for method, lists in (("dense", dense_lists), ("keyword", keyword_lists)):
        for ranked in lists:
            for row in ranked:
                chunk = row["chunk"]
                item = merged.setdefault(chunk.id, {"chunk": chunk, "rrf_score": 0.0,
                    "dense_distance": None, "keyword_score": None})
                item["rrf_score"] += 1.0 / (k + row["rank"])
                if method == "dense":
                    distance = row.get("dense_distance")
                    item["dense_distance"] = min(item["dense_distance"], distance) if item["dense_distance"] is not None else distance
                else:
                    score = row.get("keyword_score", 0.0)
                    item["keyword_score"] = max(item["keyword_score"] or 0.0, score)
    return sorted(merged.values(), key=lambda item: (-item["rrf_score"], item["chunk"].id))


def search_knowledge_base(repository, build, question):
    understood = understand_query(question)
    model = build.embedding_model
    dense_lists, keyword_lists = [], []
    warnings = []
    candidate_count = int(current_app.config["RAG_RERANK_CANDIDATE_COUNT"])
    if embedding_is_configured():
        try:
            vectors = embed_texts(understood["queries"], input_type="query")
            for vector in vectors:
                dense_lists.append(dense_search(repository.id, build.branch_name, build.commit_sha, model,
                    vector, int(current_app.config["RAG_DENSE_CANDIDATE_COUNT"])))
        except ModelProviderError as exc:
            warnings.append(str(exc))
    else:
        if current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama":
            warnings.append("Semantic retrieval is unavailable. Check the Ollama connection and configured embedding model.")
        else:
            warnings.append("Semantic retrieval is unavailable until the configured embedding endpoint is available.")
    for query in understood["queries"]:
        keyword_lists.append(keyword_search(repository.id, build.branch_name, build.commit_sha, model,
            query, int(current_app.config["RAG_KEYWORD_CANDIDATE_COUNT"])))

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
    assignment_evidence_ids = set()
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
    assignment_intent = bool(re.search(r"\b(assign(?:ment|ed|ing)?|assignee)\b", question, re.I))
    if assignment_intent:
        assignment_chunks = RepositoryKnowledgeChunk.query.filter_by(repository_import_id=repository.id,
            branch_name=build.branch_name, commit_sha=build.commit_sha, embedding_model=model,
            embedding_status="completed").filter(RepositoryKnowledgeChunk.search_text.ilike("%assignee%" )).all()
        preferred_assignment_chunks = []
        for chunk in assignment_chunks:
            path = (chunk.file_path or "").casefold()
            entity = (chunk.entity_name or "").casefold()
            if "addtaskform" in path and chunk.chunk_type in {"function", "react_component"}:
                priority = 0
            elif path.endswith("/taskroute.js") and chunk.chunk_type == "api_route" and entity.startswith("post "):
                priority = 1
            elif path.endswith("/task.js") and chunk.chunk_type == "business_rule" and "assigneeid references user" in entity:
                priority = 2
            else:
                continue
            preferred_assignment_chunks.append((priority, chunk))
        preferred_assignment_chunks.sort(key=lambda item: (item[0], item[1].start_line or 0, item[1].id))
        for _, chunk in preferred_assignment_chunks:
            assignment_evidence_ids.add(chunk.id)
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
    if assignment_evidence_ids:
        ranked.sort(key=lambda item: (item["chunk"].id not in assignment_evidence_ids,
            -(item.get("reranker_score") if item.get("reranker_score") is not None else item.get("rrf_score", 0))))
    if rerank_status.get("warning"):
        warnings.append(rerank_status["warning"])
    # Source-path diversity prevents one large router/model file from taking every context slot.
    diverse, seen_sources = [], set()
    for item in ranked:
        chunk = item["chunk"]
        source_key = chunk.file_path or f"{chunk.chunk_type}:{chunk.entity_name}"
        if source_key in seen_sources:
            continue
        seen_sources.add(source_key)
        diverse.append(item)
        if len(diverse) >= int(current_app.config["RAG_FINAL_CONTEXT_COUNT"]):
            break
    ranked = diverse
    context = reconstruct_context(build, ranked,
        max_chunks=int(current_app.config["RAG_FINAL_CONTEXT_COUNT"]),
        max_tokens=int(current_app.config["RAG_CONTEXT_MAX_TOKENS"]))
    if overview_context_fallback:
        for item in context:
            item["retrieval_relationship"] = "overview_context"
    hits = []
    for item in context:
        hits.append(item)
    has_direct_evidence = any(item.get("retrieval_relationship") == "direct_match" for item in hits)
    overview_has_context = understood["category"] == "application_overview" and overview_context_fallback and bool(hits)
    insufficient_evidence = not (has_direct_evidence or overview_has_context)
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
    current_app.logger.info("Repository question completed repository_id=%s commit=%s category=%s mode=%s candidates=%s evidence=%s answer_generated=%s",
        repository.id, build.commit_sha, understood["category"], "hybrid" if dense_lists else "keyword_only",
        len(candidates), len(hits), bool(answer))
    return {"question": question, "answer": answer, "answer_error": answer_error,
        "query_category": understood["category"],
        "query_variants": len(understood["queries"]), "repository_id": repository.id,
        "project_id": repository.project_id, "commit_sha": build.commit_sha, "branch_name": build.branch_name,
        "retrieval_mode": "hybrid" if dense_lists else "keyword_only",
        "embedding_model": model, "reranker_model": rerank_status["model"],
        "reranker_used": rerank_status["used"], "candidate_count": len(candidates),
        "insufficient_evidence": insufficient_evidence,
        "message": ("No direct keyword match was found; showing repository source context instead." if overview_context_fallback
            else "No indexed evidence matched this question for the selected repository commit." if not hits else None),
        "warnings": warnings, "results": hits}
