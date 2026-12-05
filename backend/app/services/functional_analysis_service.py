"""Commit-scoped functional analysis built from source evidence; no repository code is executed."""
import threading
from datetime import datetime, timezone

from flask import current_app
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import (BusinessRule, CodeEntity, FunctionalAnalysis, FunctionalFeature,
    FunctionalModuleRelationship, FunctionalUserRole, FunctionalWorkflow, FunctionalWorkflowStep,
    ImportedRepositoryFile, RepositoryAnalysis, RepositoryImport, RepositoryModule)
from .application_overview_service import analyze_application_overview
from .business_rule_service import analyze_business_rules
from .feature_analysis_service import analyze_features, _model_definitions
from .module_relationship_service import analyze_module_relationships
from .role_analysis_service import analyze_roles
from .workflow_analysis_service import analyze_workflows
from .processing_cancellation import ProcessingCancelled, raise_if_processing_cancelled


ACTIVE_FUNCTIONAL_STATES = {"queued", "processing"}


def _progress(analysis_id, stage, progress):
    analysis = db.session.get(FunctionalAnalysis, analysis_id)
    if analysis:
        analysis.status = "processing"
        analysis.stage = stage
        analysis.progress = progress
        db.session.commit()


def start_functional_analysis(app, analysis_id):
    thread = threading.Thread(target=_run_functional_analysis, args=(app, analysis_id),
        name=f"repository-functional-analysis-{analysis_id}", daemon=True)
    thread.start()


def _run_functional_analysis(app, analysis_id):
    with app.app_context():
        try:
            analysis = db.session.get(FunctionalAnalysis, analysis_id)
            if not analysis:
                return
            repository = db.session.get(RepositoryImport, analysis.repository_import_id)
            technical = db.session.get(RepositoryAnalysis, analysis.technical_analysis_id)
            if not repository or not technical or technical.commit_sha != analysis.commit_sha or technical.status != "completed":
                raise ValueError("A completed technical analysis for this exact commit is required.")

            analysis.status, analysis.stage, analysis.progress = "processing", "loading_source_evidence", 2
            analysis.started_at = datetime.now(timezone.utc)
            analysis.error_message = None
            db.session.commit()
            files = ImportedRepositoryFile.query.filter_by(repository_import_id=repository.id,
                branch_name=analysis.branch_name, commit_sha=analysis.commit_sha).order_by(ImportedRepositoryFile.path).all()
            modules = RepositoryModule.query.filter_by(analysis_id=technical.id).order_by(RepositoryModule.module_key).all()
            entities = CodeEntity.query.filter_by(analysis_id=technical.id).order_by(CodeEntity.file_path, CodeEntity.line_start).all()

            _progress(analysis.id, "tracing_roles_and_access", 12)
            role_summary = analyze_roles(files)
            raise_if_processing_cancelled(repository.id, analysis.commit_sha)
            _progress(analysis.id, "extracting_business_rules", 26)
            rules = analyze_business_rules(files, modules)
            raise_if_processing_cancelled(repository.id, analysis.commit_sha)
            _progress(analysis.id, "mapping_features_and_models", 43)
            features, endpoints = analyze_features(files, modules, entities, rules)
            raise_if_processing_cancelled(repository.id, analysis.commit_sha)
            _progress(analysis.id, "linking_modules_and_apis", 60)
            relationships = analyze_module_relationships(files, modules, endpoints)
            raise_if_processing_cancelled(repository.id, analysis.commit_sha)
            _progress(analysis.id, "tracing_user_workflows", 74)
            workflows = analyze_workflows(files, modules, endpoints, features)
            raise_if_processing_cancelled(repository.id, analysis.commit_sha)
            _progress(analysis.id, "building_application_overview", 87)
            models = _model_definitions(files)
            overview = analyze_application_overview(repository, files, modules, features, relationships,
                technical.technologies or [], models, role_summary)
            raise_if_processing_cancelled(repository.id, analysis.commit_sha)

            warnings = []
            for item in technical.file_results or []:
                if item.get("status") != "parsed":
                    warnings.append({"file_path": item.get("file_path"), "status": item.get("status"),
                                     "message": item.get("error")})
            if warnings:
                overview["analysis_warnings"] = warnings

            analysis.application_purpose = overview["application_purpose"]
            analysis.business_domain = overview.get("business_domain")
            analysis.overview_json = overview
            analysis.role_summary = role_summary
            analysis.files_examined = len(files)

            for item in features:
                db.session.add(FunctionalFeature(analysis_id=analysis.id, repository_import_id=repository.id,
                    project_id=repository.project_id, commit_sha=analysis.commit_sha, module_id=item["module_id"],
                    feature_key=item["feature_key"], name=item["name"], description=item["description"],
                    user_actions=item["user_actions"], frontend_components=item["frontend_components"],
                    api_endpoints=item["api_endpoints"], backend_services=item["backend_services"],
                    database_models=item["database_models"], validations=item["validations"],
                    evidence=item["evidence"], evidence_status=item["evidence_status"], confidence=item["confidence"]))
            for item in rules:
                db.session.add(BusinessRule(analysis_id=analysis.id, repository_import_id=repository.id,
                    project_id=repository.project_id, commit_sha=analysis.commit_sha, module_id=item["module_id"],
                    rule_key=item["rule_key"], name=item["name"], description=item["description"], rule_type=item["rule_type"],
                    evidence_status=item["evidence_status"], confidence=item["confidence"], evidence=item["evidence"]))
            for item in role_summary["roles"]:
                db.session.add(FunctionalUserRole(analysis_id=analysis.id, repository_import_id=repository.id,
                    project_id=repository.project_id, commit_sha=analysis.commit_sha, role_name=item["role_name"],
                    description=item["description"], permissions=item["permissions"], evidence=item["evidence"],
                    evidence_status=item["evidence_status"]))
            workflow_rows = []
            for item in workflows:
                workflow = FunctionalWorkflow(analysis_id=analysis.id, repository_import_id=repository.id,
                    project_id=repository.project_id, commit_sha=analysis.commit_sha, module_id=item["module_id"],
                    workflow_key=item["workflow_key"], name=item["name"], description=item["description"],
                    trigger=item["trigger"], evidence_status=item["evidence_status"], evidence=item["evidence"])
                db.session.add(workflow)
                workflow_rows.append((workflow, item["steps"]))
            for workflow, steps in workflow_rows:
                db.session.flush()
                for step_order, item in enumerate(steps, start=1):
                    db.session.add(FunctionalWorkflowStep(workflow_id=workflow.id, repository_import_id=repository.id,
                        project_id=repository.project_id, commit_sha=analysis.commit_sha, step_order=step_order,
                        actor_action=item["actor_action"], system_action=item["system_action"],
                        api_endpoint=item.get("api_endpoint"), evidence=item["evidence"]))
            for item in relationships:
                db.session.add(FunctionalModuleRelationship(analysis_id=analysis.id,
                    repository_import_id=repository.id, project_id=repository.project_id, commit_sha=analysis.commit_sha,
                    source_module_id=item["source_module_id"], target_module_id=item["target_module_id"],
                    relationship_type=item["relationship_type"], evidence=item["evidence"]))

            analysis.feature_count = len(features)
            analysis.rule_count = len(rules)
            analysis.workflow_count = len(workflows)
            analysis.relationship_count = len(relationships)
            analysis.status, analysis.stage, analysis.progress = "completed", "completed", 100
            analysis.completed_at = datetime.now(timezone.utc)
            db.session.commit()
            app.logger.info("Functional analysis completed repository_id=%s commit=%s version=%s files=%s features=%s rules=%s roles=%s workflows=%s",
                repository.id, analysis.commit_sha, analysis.version, len(files), len(features), len(rules),
                len(role_summary["roles"]), len(workflows))
        except ProcessingCancelled as error:
            db.session.rollback()
            analysis = db.session.get(FunctionalAnalysis, analysis_id)
            if analysis:
                analysis.status, analysis.stage = "failed", "stopped_by_user"
                analysis.error_message = str(error)[:500]
                db.session.commit()
            app.logger.info("Functional analysis stopped analysis_id=%s", analysis_id)
        except (ValueError, SQLAlchemyError) as error:
            db.session.rollback()
            analysis = db.session.get(FunctionalAnalysis, analysis_id)
            if analysis:
                analysis.status, analysis.stage = "failed", "failed"
                analysis.error_message = (str(error) if isinstance(error, ValueError) else "Functional results could not be saved to PostgreSQL.")[:500]
                db.session.commit()
            app.logger.exception("Functional analysis failed analysis_id=%s", analysis_id)
        except Exception:
            db.session.rollback()
            analysis = db.session.get(FunctionalAnalysis, analysis_id)
            if analysis:
                analysis.status, analysis.stage = "failed", "failed"
                analysis.error_message = "Functional analysis failed unexpectedly. Check the backend log."
                db.session.commit()
            app.logger.exception("Functional analysis failed unexpectedly analysis_id=%s", analysis_id)
        finally:
            db.session.remove()


def latest_functional_analysis(repository_id, commit_sha=None):
    query = FunctionalAnalysis.query.filter_by(repository_import_id=repository_id)
    if commit_sha:
        query = query.filter_by(commit_sha=commit_sha)
    return query.order_by(FunctionalAnalysis.version.desc(), FunctionalAnalysis.created_at.desc()).first()


def functional_analysis_snapshot(analysis):
    return analysis.to_dict() if analysis else None
