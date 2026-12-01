"""Expand retrieved hits only through stored hierarchy and recorded module relationships."""
from ..models import FunctionalModuleRelationship, RepositoryKnowledgeChunk
from ..extensions import db
from .chunking_service import estimate_tokens


FUNCTIONAL_TYPES = {"functional_feature", "business_rule", "user_role", "workflow", "workflow_step", "module_relationship", "application_overview"}


def reconstruct_context(build, ranked, *, max_chunks, max_tokens):
    if not ranked:
        return []
    seen = set()
    result = []
    used_tokens = 0

    def append(chunk, *, relationship, score_data=None):
        nonlocal used_tokens
        if not chunk or chunk.id in seen:
            return
        tokens = estimate_tokens(chunk.original_content)
        if result and used_tokens + tokens > max_tokens:
            return
        seen.add(chunk.id)
        used_tokens += tokens
        item = chunk.to_dict()
        item["retrieval_relationship"] = relationship
        if score_data:
            item.update(score_data)
        result.append(item)

    for hit in ranked:
        append(hit["chunk"], relationship=hit.get("retrieval_relationship", "direct_match"), score_data={
            "dense_distance": hit.get("dense_distance"), "keyword_score": hit.get("keyword_score"),
            "rrf_score": hit.get("rrf_score"), "reranker_score": hit.get("reranker_score")})
        if len(result) >= max_chunks:
            break

    # Preserve all direct evidence first; only spend remaining context slots on expansions.
    for hit in ranked:
        if len(result) >= max_chunks:
            break
        current = hit["chunk"]
        if current.parent_chunk_id:
            parent = db.session.get(RepositoryKnowledgeChunk, current.parent_chunk_id)
            if parent and parent.repository_import_id == build.repository_import_id and parent.commit_sha == build.commit_sha and parent.branch_name == build.branch_name:
                append(parent, relationship="hierarchical_parent")

    for hit in ranked:
        if len(result) >= max_chunks:
            break
        current = hit["chunk"]
        if current.module_id and build.functional_analysis_id:
            relationships = FunctionalModuleRelationship.query.filter_by(analysis_id=build.functional_analysis_id).filter(
                (FunctionalModuleRelationship.source_module_id == current.module_id) |
                (FunctionalModuleRelationship.target_module_id == current.module_id)).limit(8).all()
            linked_module_ids = set()
            for relation in relationships:
                linked_module_ids.add(relation.target_module_id if relation.source_module_id == current.module_id else relation.source_module_id)
            for module_id in linked_module_ids:
                related = RepositoryKnowledgeChunk.query.filter_by(repository_import_id=build.repository_import_id,
                    branch_name=build.branch_name, commit_sha=build.commit_sha, module_id=module_id,
                    embedding_model=build.embedding_model, embedding_status="completed").order_by(
                    RepositoryKnowledgeChunk.start_line.asc().nullslast()).limit(1).first()
                if related:
                    append(related, relationship="recorded_module_relationship")
                if len(result) >= max_chunks:
                    break
    return result
