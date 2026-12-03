from io import BytesIO

from flask import Blueprint, current_app, jsonify, send_file
from flask_jwt_extended import jwt_required
from sqlalchemy.exc import SQLAlchemyError

from ..models import (BusinessRule, CodeEntity, FunctionalAnalysis, FunctionalFeature,
    FunctionalModuleRelationship, FunctionalUserRole, FunctionalWorkflow, FunctionalWorkflowStep,
    ImportedRepositoryFile, RepositoryAnalysis, RepositoryModule, RepositoryProcessingRun)
from ..services.dependency_graph_service import build_dependency_graph
from ..services.documentation_service import generate_project_documentation
from .github_routes import _actor, _repository_for_actor


documentation_blueprint = Blueprint("repository_documentation", __name__)


@documentation_blueprint.get("/<int:repository_id>/documentation.pdf")
@jwt_required()
def download_repository_documentation(repository_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, error = _repository_for_actor(repository_id, actor)
    if error:
        return error

    commit_sha = repository.last_imported_commit_sha
    if not commit_sha:
        return jsonify(status="error", message="Ingest and analyze a repository commit before generating its documentation."), 409

    try:
        run = RepositoryProcessingRun.query.filter_by(repository_import_id=repository.id,
            project_id=repository.project_id, commit_sha=commit_sha, status="ready").first()
        if not run:
            return jsonify(status="error", message="Repository processing must complete successfully before documentation can be generated."), 409

        technical = RepositoryAnalysis.query.filter_by(repository_import_id=repository.id,
            project_id=repository.project_id, commit_sha=commit_sha, status="completed").first()
        functional = FunctionalAnalysis.query.filter_by(repository_import_id=repository.id,
            project_id=repository.project_id, commit_sha=commit_sha, status="completed").order_by(
                FunctionalAnalysis.version.desc()).first()
        if not technical or not functional:
            return jsonify(status="error", message="Completed technical and functional analysis records are required for this commit."), 409

        scope = {"repository_import_id": repository.id, "project_id": repository.project_id, "commit_sha": commit_sha}
        modules = RepositoryModule.query.filter_by(analysis_id=technical.id, **scope).order_by(RepositoryModule.module_key).all()
        entities = CodeEntity.query.filter_by(analysis_id=technical.id, **scope).order_by(CodeEntity.file_path, CodeEntity.line_start).all()
        features = FunctionalFeature.query.filter_by(analysis_id=functional.id, **scope).order_by(FunctionalFeature.name).all()
        rules = BusinessRule.query.filter_by(analysis_id=functional.id, **scope).order_by(BusinessRule.rule_type, BusinessRule.name).all()
        roles = FunctionalUserRole.query.filter_by(analysis_id=functional.id, **scope).order_by(FunctionalUserRole.role_name).all()
        workflows = FunctionalWorkflow.query.filter_by(analysis_id=functional.id, **scope).order_by(FunctionalWorkflow.name).all()
        relationships = FunctionalModuleRelationship.query.filter_by(analysis_id=functional.id, **scope).all()
        workflow_ids = [item.id for item in workflows]
        steps = FunctionalWorkflowStep.query.filter_by(**scope).filter(
            FunctionalWorkflowStep.workflow_id.in_(workflow_ids)).order_by(
                FunctionalWorkflowStep.workflow_id, FunctionalWorkflowStep.step_order).all() if workflow_ids else []
        source_files = ImportedRepositoryFile.query.filter_by(repository_import_id=repository.id,
            project_id=repository.project_id, branch_name=repository.selected_branch, commit_sha=commit_sha).all()

        graph = build_dependency_graph(repository_id=repository.id, project_id=repository.project_id,
            commit_sha=commit_sha, code_entities=entities, modules=modules,
            module_relationships=relationships, source_files=source_files,
            features=features, workflows=workflows, workflow_steps=steps)
        pdf_bytes, filename = generate_project_documentation(repository=repository,
            technical_analysis=technical, functional_analysis=functional, modules=modules,
            entities=entities, features=features, rules=rules, roles=roles,
            workflows=workflows, module_relationships=relationships, dependency_graph=graph)
        return send_file(BytesIO(pdf_bytes), mimetype="application/pdf", as_attachment=True,
            download_name=filename, max_age=0)
    except (ValueError, RuntimeError) as exc:
        current_app.logger.info("Documentation unavailable repository_id=%s commit=%s reason=%s",
            repository.id, commit_sha[:12], type(exc).__name__)
        return jsonify(status="error", message=str(exc)), 409
    except SQLAlchemyError:
        current_app.logger.exception("Could not load documentation analysis records repository_id=%s commit=%s",
            repository.id, commit_sha[:12])
        return jsonify(status="error", message="The repository analysis records could not be loaded."), 503
    except Exception:
        current_app.logger.exception("Could not generate repository documentation repository_id=%s commit=%s",
            repository.id, commit_sha[:12])
        return jsonify(status="error", message="Project documentation could not be generated. Please retry."), 500
