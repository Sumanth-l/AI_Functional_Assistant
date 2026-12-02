from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import KnowledgeBaseBuild, RepositoryAnalysis, RepositoryImport, RepositoryKnowledgeChunk, RepositoryProcessingRun
from ..services.embedding_service import ModelProviderError, ollama_connection_status
from ..services.knowledge_base_service import (ACTIVE_BUILD_STATES, knowledge_base_statistics, latest_build,
    resume_if_worker_lease_expired, start_knowledge_build)
from ..services.hybrid_retrieval_service import search_knowledge_base
from ..services.vector_search_service import database_vector_dimensions
from .github_routes import _actor, _repository_for_actor


knowledge_blueprint = Blueprint("repository_knowledge", __name__)


def _repository(repository_id, *, admin=False):
    actor = _actor()
    if not actor:
        return None, None, (jsonify(status="error", message="The authenticated user is no longer available."), 401)
    repository, error = _repository_for_actor(repository_id, actor,
        require_admin=admin, admin_message="build the repository knowledge base")
    return actor, repository, error


@knowledge_blueprint.post("/<int:repository_id>/knowledge-base/build")
@jwt_required()
def build_knowledge_base(repository_id):
    actor, repository, error = _repository(repository_id, admin=True)
    if error:
        return error
    # Serialize concurrent build requests for the repository on PostgreSQL so
    # two callers cannot both create active builds for the same commit.
    repository = RepositoryImport.query.filter_by(id=repository.id).with_for_update().one()
    if repository.ingestion_status != "completed" or not repository.last_imported_commit_sha:
        return jsonify(status="error", message="Ingest repository files before building the knowledge base."), 409
    commit_sha = repository.last_imported_commit_sha
    technical = RepositoryAnalysis.query.filter_by(repository_import_id=repository.id,
        commit_sha=commit_sha, status="completed").first()
    if not technical:
        return jsonify(status="error", message="Complete technical repository analysis for this commit first."), 409
    configured_dimensions = int(current_app.config["RAG_EMBEDDING_DIMENSIONS"])
    column_dimensions = database_vector_dimensions()
    if configured_dimensions != column_dimensions or configured_dimensions != current_app.config["RAG_VECTOR_DIMENSIONS"]:
        return jsonify(status="error", message=f"Embedding dimensions ({configured_dimensions}) do not match the database vector column ({column_dimensions}). Apply the pending embedding-dimension migration before indexing."), 503
    body = request.get_json(silent=True) or {}
    force = isinstance(body, dict) and body.get("force") is True
    existing = latest_build(repository.id, commit_sha)
    if existing and existing.status in ACTIVE_BUILD_STATES:
        return jsonify(status="success", message="Knowledge indexing is already running.", build=existing.to_dict()), 202
    if existing and existing.status == "completed" and not force:
        return jsonify(status="success", message="This commit already has a completed knowledge base.", build=existing.to_dict()), 200
    try:
        build = KnowledgeBaseBuild(repository_import_id=repository.id, project_id=repository.project_id,
            created_by_user_id=actor.id, technical_analysis_id=technical.id,
            branch_name=repository.selected_branch, commit_sha=commit_sha,
            version=(existing.version + 1) if existing else 1,
            embedding_model=current_app.config["RAG_EMBEDDING_MODEL"],
            embedding_dimensions=current_app.config["RAG_EMBEDDING_DIMENSIONS"],
            reranker_model=current_app.config["RAG_RERANKER_MODEL"], status="queued", stage="queued", progress=0)
        db.session.add(build)
        db.session.commit()
        start_knowledge_build(current_app._get_current_object(), build.id)
        return jsonify(status="success", message="Knowledge-base indexing started.", build=build.to_dict()), 202
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not start knowledge base build repository_id=%s", repository_id)
        return jsonify(status="error", message="Knowledge indexing could not be started."), 503


@knowledge_blueprint.get("/<int:repository_id>/knowledge-base/status")
@jwt_required()
def get_knowledge_base_status(repository_id):
    _, repository, error = _repository(repository_id)
    if error:
        return error
    build = latest_build(repository.id, repository.last_imported_commit_sha)
    resume_if_worker_lease_expired(current_app._get_current_object(), build)
    return jsonify(status="success", build=build.to_dict() if build else None,
        statistics=knowledge_base_statistics(repository, build)), 200


@knowledge_blueprint.get("/<int:repository_id>/knowledge-base/statistics")
@jwt_required()
def get_knowledge_base_statistics(repository_id):
    _, repository, error = _repository(repository_id)
    if error:
        return error
    build = latest_build(repository.id, repository.last_imported_commit_sha)
    return jsonify(status="success", statistics=knowledge_base_statistics(repository, build)), 200


@knowledge_blueprint.post("/<int:repository_id>/search")
@jwt_required()
def search_repository_knowledge(repository_id):
    _, repository, error = _repository(repository_id)
    if error:
        return error
    configured_dimensions = int(current_app.config["RAG_EMBEDDING_DIMENSIONS"])
    column_dimensions = database_vector_dimensions()
    if configured_dimensions != column_dimensions:
        return jsonify(status="error", message=f"Embedding dimensions ({configured_dimensions}) do not match the database vector column ({column_dimensions}). Apply the pending embedding-dimension migration before semantic search."), 503
    if current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama":
        ollama = ollama_connection_status()
        if not ollama["connected"] or not ollama["model_available"] or not ollama["answer_model_available"]:
            return jsonify(status="error", message=ollama["message"] or "The required Ollama models are unavailable."), 503
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(status="error", message="A JSON object containing a question is required."), 400
    question = body.get("question")
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        return jsonify(status="error", message="Enter a question between 1 and 2000 characters."), 400
    build = latest_build(repository.id, repository.last_imported_commit_sha)
    if not build:
        return jsonify(status="error", message="Build the knowledge base for this ingested commit before searching."), 409
    processing_run = RepositoryProcessingRun.query.filter_by(repository_import_id=repository.id,
        commit_sha=repository.last_imported_commit_sha, status="ready").first()
    configured_model = current_app.config["RAG_EMBEDDING_MODEL"]
    if (not processing_run or build.status != "completed" or build.embedding_model != configured_model
            or build.embedding_dimensions != configured_dimensions):
        return jsonify(status="error", message="Repository processing is not ready for questions. Complete all processing stages and embedding generation for this commit first."), 409
    incomplete_embeddings = RepositoryKnowledgeChunk.query.filter_by(build_id=build.id).filter(
        (RepositoryKnowledgeChunk.embedding_status.in_(["pending", "processing", "failed", "rate_limited"]))
        | ((RepositoryKnowledgeChunk.embedding_status == "completed") & RepositoryKnowledgeChunk.embedding.is_(None))
        | (RepositoryKnowledgeChunk.embedding_model != configured_model)).count()
    if incomplete_embeddings or build.failed_chunks:
        return jsonify(status="error", message="The repository embedding index is incomplete. Retry knowledge-base processing before asking questions."), 409
    try:
        result = search_knowledge_base(repository, build, question.strip())
        return jsonify(status="success", **result), 200
    except ModelProviderError as exc:
        return jsonify(status="error", message=str(exc), insufficient_evidence=True, results=[]), 503
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Knowledge search failed repository_id=%s", repository_id)
        return jsonify(status="error", message="The repository knowledge search failed."), 503
