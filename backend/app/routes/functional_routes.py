from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import (BusinessRule, FunctionalAnalysis, FunctionalFeature, FunctionalModuleRelationship,
    FunctionalUserRole, FunctionalWorkflow, RepositoryAnalysis)
from ..services.functional_analysis_service import (ACTIVE_FUNCTIONAL_STATES, latest_functional_analysis,
    start_functional_analysis)
from .github_routes import _actor, _repository_for_actor


functional_blueprint = Blueprint("functional_analysis", __name__)


def _context(repository_id, *, require_analysis=True):
    actor = _actor()
    if not actor:
        return None, None, (jsonify(status="error", message="The authenticated user is no longer available."), 401)
    repository, error = _repository_for_actor(repository_id, actor)
    if error:
        return None, None, error
    commit_sha = request.args.get("commit_sha") or repository.last_imported_commit_sha
    analysis = latest_functional_analysis(repository.id, commit_sha) if commit_sha else None
    if require_analysis and not analysis:
        return repository, None, None
    return repository, analysis, None


@functional_blueprint.post("/<int:repository_id>/functional-analysis")
@jwt_required()
def start_analysis(repository_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, error = _repository_for_actor(repository_id, actor, require_admin=True, admin_message="run functional analysis")
    if error:
        return error
    commit_sha = repository.last_imported_commit_sha
    if repository.ingestion_status != "completed" or not commit_sha:
        return jsonify(status="error", message="Ingest repository files before starting functional analysis."), 409
    technical = RepositoryAnalysis.query.filter_by(repository_import_id=repository.id, commit_sha=commit_sha, status="completed").first()
    if not technical:
        return jsonify(status="error", message="Complete technical code analysis for this commit first."), 409
    body = request.get_json(silent=True) or {}
    force = isinstance(body, dict) and body.get("force") is True
    existing = latest_functional_analysis(repository.id, commit_sha)
    if existing and existing.status in ACTIVE_FUNCTIONAL_STATES:
        return jsonify(status="success", message="Functional analysis is already running.", analysis=existing.to_dict()), 202
    if existing and existing.status == "completed" and not force:
        return jsonify(status="success", message="This commit already has functional analysis results.", analysis=existing.to_dict()), 200
    try:
        version = (existing.version + 1) if existing else 1
        analysis = FunctionalAnalysis(repository_import_id=repository.id, project_id=repository.project_id,
            technical_analysis_id=technical.id, commit_sha=commit_sha, branch_name=repository.selected_branch,
            version=version, status="queued", stage="queued", progress=0)
        db.session.add(analysis)
        db.session.commit()
        start_functional_analysis(current_app._get_current_object(), analysis.id)
        return jsonify(status="success", message="Functional analysis started.", analysis=analysis.to_dict()), 202
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not start functional analysis repository_id=%s error=%s", repository_id, type(error).__name__)
        return jsonify(status="error", message="Functional analysis could not be started."), 503


@functional_blueprint.get("/<int:repository_id>/functional-analysis")
@jwt_required()
def get_analysis(repository_id):
    repository, analysis, error = _context(repository_id, require_analysis=False)
    if error:
        return error
    if not analysis:
        return jsonify(status="success", analysis=None), 200
    result = analysis.to_dict()
    result["features"] = [item.to_dict() for item in FunctionalFeature.query.filter_by(analysis_id=analysis.id).order_by(FunctionalFeature.name).all()]
    result["business_rules"] = [item.to_dict() for item in BusinessRule.query.filter_by(analysis_id=analysis.id).order_by(BusinessRule.rule_type, BusinessRule.name).all()]
    result["workflows"] = [item.to_dict(include_steps=False) for item in FunctionalWorkflow.query.filter_by(analysis_id=analysis.id).order_by(FunctionalWorkflow.name).all()]
    result["roles"] = [item.to_dict() for item in FunctionalUserRole.query.filter_by(analysis_id=analysis.id).order_by(FunctionalUserRole.role_name).all()]
    result["module_relationships"] = [item.to_dict() for item in FunctionalModuleRelationship.query.filter_by(analysis_id=analysis.id).all()]
    return jsonify(status="success", analysis=result), 200


def _list_response(repository_id, model, data_key, order_by):
    repository, analysis, error = _context(repository_id, require_analysis=False)
    if error:
        return error
    if not analysis:
        return jsonify(status="success", analysis=None, **{data_key: []}), 200
    if analysis.status != "completed":
        return jsonify(status="success", analysis=analysis.to_dict(), **{data_key: []}), 200
    rows = model.query.filter_by(analysis_id=analysis.id).order_by(order_by).all()
    if model is FunctionalWorkflow:
        serialized = [row.to_dict() for row in rows]
    else:
        serialized = [row.to_dict() for row in rows]
    return jsonify(status="success", commit_sha=analysis.commit_sha, version=analysis.version,
                   analysis_status=analysis.status, **{data_key: serialized}), 200


@functional_blueprint.get("/<int:repository_id>/features")
@jwt_required()
def list_features(repository_id):
    return _list_response(repository_id, FunctionalFeature, "features", FunctionalFeature.name.asc())


@functional_blueprint.get("/<int:repository_id>/business-rules")
@jwt_required()
def list_business_rules(repository_id):
    return _list_response(repository_id, BusinessRule, "business_rules", BusinessRule.name.asc())


@functional_blueprint.get("/<int:repository_id>/workflows")
@jwt_required()
def list_workflows(repository_id):
    return _list_response(repository_id, FunctionalWorkflow, "workflows", FunctionalWorkflow.name.asc())


@functional_blueprint.get("/<int:repository_id>/roles")
@jwt_required()
def list_roles(repository_id):
    repository, analysis, error = _context(repository_id, require_analysis=False)
    if error:
        return error
    if not analysis:
        return jsonify(status="success", analysis=None, roles=[], role_summary={}), 200
    roles = [item.to_dict() for item in FunctionalUserRole.query.filter_by(analysis_id=analysis.id).order_by(FunctionalUserRole.role_name).all()]
    return jsonify(status="success", commit_sha=analysis.commit_sha, version=analysis.version,
        analysis_status=analysis.status, roles=roles, role_summary=analysis.role_summary or {}), 200
