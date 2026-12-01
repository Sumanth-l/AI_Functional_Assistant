"""Qwen3-Reranker-4B adapter with configurable TEI or Cohere-style HTTP protocol."""
import requests
from flask import current_app


def reranker_is_configured():
    return bool(current_app.config.get("RAG_RERANK_BASE_URL"))


def rerank_candidates(question, candidates):
    if not candidates:
        return [], {"used": False, "model": current_app.config["RAG_RERANKER_MODEL"], "warning": None}
    if not reranker_is_configured():
        ordered = sorted(candidates, key=lambda item: item.get("rrf_score", 0), reverse=True)
        for item in ordered:
            item["reranker_score"] = None
        return ordered, {"used": False, "model": current_app.config["RAG_RERANKER_MODEL"],
                         "warning": "Reranker endpoint is not configured; results are ordered by reciprocal-rank fusion."}
    base_url = current_app.config["RAG_RERANK_BASE_URL"].rstrip("/")
    url = base_url if base_url.endswith("/rerank") else f"{base_url}/rerank"
    documents = [f"Type: {item['chunk_type']}\nPath: {item.get('file_path') or ''}\nName: {item.get('entity_name') or ''}\n{item['original_content']}" for item in candidates]
    style = current_app.config.get("RAG_RERANK_API_STYLE", "tei")
    if style == "cohere":
        payload = {"model": current_app.config["RAG_RERANKER_MODEL"], "query": question, "documents": documents}
    else:
        payload = {"query": question, "texts": documents, "truncate": True}
    headers = {"Content-Type": "application/json"}
    if current_app.config.get("RAG_RERANK_API_KEY"):
        headers["Authorization"] = f"Bearer {current_app.config['RAG_RERANK_API_KEY']}"
    try:
        response = requests.post(url, headers=headers, json=payload,
            timeout=current_app.config["RAG_RERANK_TIMEOUT_SECONDS"])
        response.raise_for_status()
        data = response.json()
        rows = data.get("results", data) if isinstance(data, dict) else data
        scored = {}
        for row in rows:
            index = row.get("index")
            score = row.get("relevance_score", row.get("score"))
            if isinstance(index, int) and 0 <= index < len(candidates) and score is not None:
                scored[index] = float(score)
        if len(scored) != len(candidates):
            raise ValueError("incomplete reranking response")
        ranked = []
        for index, candidate in enumerate(candidates):
            candidate["reranker_score"] = scored[index]
            ranked.append(candidate)
        ranked.sort(key=lambda item: item["reranker_score"], reverse=True)
        return ranked, {"used": True, "model": current_app.config["RAG_RERANKER_MODEL"], "warning": None}
    except (requests.RequestException, ValueError, TypeError, KeyError):
        ordered = sorted(candidates, key=lambda item: item.get("rrf_score", 0), reverse=True)
        for item in ordered:
            item["reranker_score"] = None
        return ordered, {"used": False, "model": current_app.config["RAG_RERANKER_MODEL"],
                         "warning": "Reranker request failed; results are ordered by reciprocal-rank fusion."}
