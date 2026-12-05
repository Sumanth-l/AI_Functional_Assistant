from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import RepositoryProcessingRun
from ..services.repository_processing_service import create_or_resume_processing, processing_run_for_repository
from ..services.processing_cancellation import CANCEL_REQUESTED_MESSAGE
from ..services.embedding_service import ollama_connection_status
from .github_routes import _actor, _repository_for_actor


processing_blueprint = Blueprint("repository_processing", __name__)


def _owned_repository(repository_id, *, admin=False):
    actor = _actor()
    if not actor:
        return None, None, (jsonify(status="error", message="The authenticated user is no longer available."), 401)
    repository, error = _repository_for_actor(repository_id, actor, require_admin=admin,
        admin_message="process this repository")
    return actor, repository, error


def _processing_schema_missing(error):
    original = getattr(error, "orig", None)
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    message = str(original or error).lower()
    return sqlstate == "42P01" or ("repository_processing_runs" in message and "does not exist" in message)


def _database_error_response(error):
    db.session.rollback()
    if _processing_schema_missing(error):
        return jsonify(status="error", code="processing_schema_missing",
            message="Repository processing status is not installed in PostgreSQL. Apply the additive migration e3a4b9c72d10, then reload this page."), 503
    return jsonify(status="error", message="Repository processing could not access PostgreSQL. Check the backend logs and database connection."), 503


@processing_blueprint.post("/<int:repository_id>/processing")
@jwt_required()
def start_processing(repository_id):
    actor, repository, error = _owned_repository(repository_id, admin=True)
    if error:
        return error
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify(status="error", message="A JSON object is required."), 400
    try:
        run = create_or_resume_processing(current_app._get_current_object(), repository, actor.id,
            retry_failed=body.get("retry_failed") is True)
        code = 202 if run.status in {"queued", "processing"} else 200
        return jsonify(status="success", processing=run.to_dict()), code
    except ValueError as exc:
        return jsonify(status="error", message=str(exc)), 409
    except SQLAlchemyError as exc:
        current_app.logger.exception("Could not start repository processing repository_id=%s", repository_id)
        return _database_error_response(exc)


@processing_blueprint.post("/<int:repository_id>/processing/cancel")
@jwt_required()
def cancel_processing(repository_id):
    actor, repository, error = _owned_repository(repository_id, admin=True)
    if error:
        return error
    try:
        run = RepositoryProcessingRun.query.filter_by(repository_import_id=repository.id).filter(
            RepositoryProcessingRun.status.in_(["queued", "processing"])
        ).order_by(RepositoryProcessingRun.updated_at.desc()).with_for_update().first()
        if not run:
            return jsonify(status="error", message="There is no active processing run to stop."), 409
        if not (run.error_message or "").startswith(CANCEL_REQUESTED_MESSAGE):
            run.error_message = CANCEL_REQUESTED_MESSAGE
            stages = dict(run.stages_json or {})
            current = dict(stages.get(run.current_stage) or {})
            current["message"] = "Stopping this stage safely…"
            stages[run.current_stage] = current
            run.stages_json = stages
            db.session.commit()
            current_app.logger.info("Repository processing stop requested repository_id=%s run_id=%s stage=%s user_id=%s",
                repository.id, run.id, run.current_stage, actor.id)
        return jsonify(status="success", message="Stop requested. The current stage will stop at its next safe checkpoint.",
            processing=run.to_dict()), 202
    except SQLAlchemyError as exc:
        current_app.logger.exception("Could not stop repository processing repository_id=%s", repository_id)
        return _database_error_response(exc)


@processing_blueprint.get("/<int:repository_id>/processing-status")
@jwt_required()
def get_processing_status(repository_id):
    _, repository, error = _owned_repository(repository_id)
    if error:
        return error
    try:
        run = processing_run_for_repository(repository)
        return jsonify(status="success", processing=run.to_dict() if run else None,
            ollama_connection=(ollama_connection_status() if current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama" else None),
            embedding_model=current_app.config.get("RAG_EMBEDDING_MODEL"),
            embedding_dimensions=current_app.config.get("RAG_EMBEDDING_DIMENSIONS"),
            answer_model=current_app.config.get("OLLAMA_CHAT_MODEL"),
            repository={"id": repository.id, "full_name": f"{repository.github_owner}/{repository.repository_name}",
                "commit_sha": repository.last_imported_commit_sha or repository.latest_commit_sha,
                "branch_name": repository.selected_branch}), 200
    except SQLAlchemyError as exc:
        current_app.logger.exception("Could not load repository processing status repository_id=%s", repository_id)
        return _database_error_response(exc)
