"""Commit-scoped, resumable orchestration for repository readiness."""
import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from flask import current_app
from sqlalchemy import and_, func, or_, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..extensions import db
from ..models import (CodeEntity, FunctionalAnalysis, KnowledgeBaseBuild, RepositoryAnalysis, RepositoryImport,
                      RepositoryKnowledgeChunk, RepositoryProcessingRun)
from .embedding_service import embedding_is_configured, ollama_connection_status
from .functional_analysis_service import latest_functional_analysis, start_functional_analysis
from .knowledge_base_service import latest_build, start_knowledge_build
from .repository_analysis_service import start_repository_analysis
from .repository_ingestion_service import start_repository_ingestion
from .vector_search_service import database_vector_dimensions
from .processing_cancellation import (CANCELLED_MESSAGE, CANCEL_REQUESTED_MESSAGE,
    ProcessingCancelled, raise_if_processing_cancelled)


STAGES = ("metadata", "ingestion", "code_analysis", "functional_analysis", "knowledge_base")
_RUN_LOCK = threading.Lock()
_LOCAL_WORKERS = set()


class ProcessingStageError(RuntimeError):
    def __init__(self, stage, message):
        self.stage = stage
        super().__init__(message)


def _empty_stages():
    return {key: {"status": "waiting", "progress": 0, "message": None, "error_message": None, "metrics": {}}
            for key in STAGES}


def _stage(run_id, token, key, *, status, progress=0, message=None, error_message=None, metrics=None):
    run = db.session.get(RepositoryProcessingRun, run_id)
    if not run or run.worker_token != token:
        return
    now = datetime.now(timezone.utc)
    stages = dict(run.stages_json or _empty_stages())
    value = dict(stages.get(key) or {})
    previous_value = dict(value)
    previous_stage = run.current_stage
    normalized_progress = max(0, min(100, int(progress or 0)))
    value.update({"status": status, "progress": normalized_progress,
                  "message": message, "error_message": error_message, "metrics": metrics or {}})
    stages[key] = value
    lease_expiry = run.worker_lease_expires_at
    if lease_expiry and lease_expiry.tzinfo is None:
        lease_expiry = lease_expiry.replace(tzinfo=timezone.utc)
    lease_needs_refresh = not lease_expiry or lease_expiry <= now + timedelta(seconds=30)
    if (previous_value == value and run.current_stage == key and run.status == "processing"
            and not lease_needs_refresh):
        return
    run.stages_json = stages
    run.current_stage = key
    if lease_needs_refresh:
        run.worker_lease_expires_at = now + timedelta(seconds=90)
    run.status = "processing"
    db.session.commit()
    previous_bucket = int(previous_value.get("progress", 0) or 0) // 10
    current_bucket = normalized_progress // 10
    if (previous_stage != key or previous_value.get("status") != status
            or previous_bucket != current_bucket):
        current_app.logger.info(
            "Repository processing stage run_id=%s repository_id=%s commit=%s stage=%s status=%s progress=%s metrics=%s",
            run.id, run.repository_import_id, run.commit_sha, key, status, normalized_progress, metrics or {},
        )


def _metrics_ingestion(repository):
    return {"files_discovered": repository.files_discovered, "files_supported": repository.files_supported,
            "files_processed": repository.files_downloaded, "files_skipped": repository.files_skipped,
            "total_bytes": repository.total_bytes}


def _metrics_analysis(analysis):
    function_count = CodeEntity.query.filter_by(analysis_id=analysis.id).filter(
        CodeEntity.entity_type.in_(["function", "method", "controller", "service"])).count()
    return {"files_discovered": analysis.total_files, "files_processed": analysis.analyzed_files,
            "files_failed": analysis.failed_files, "functions_identified": function_count}


def _poll(run_id, token, key, read, start, *, message, interval=2.0):
    started = False
    while True:
        state, progress, detail, metrics, failure = read()
        if state == "completed":
            _stage(run_id, token, key, status="completed", progress=100, message=message, metrics=metrics)
            return detail
        if state == "failed":
            reason = failure or f"{message} failed."
            _stage(run_id, token, key, status="failed", progress=progress, error_message=reason, metrics=metrics)
            raise ProcessingStageError(key, reason)
        _stage(run_id, token, key, status="in_progress", progress=progress,
               message=detail if isinstance(detail, str) and detail else message, metrics=metrics)
        if not started:
            start()
            started = True
        time.sleep(interval)


def _run_ingestion(app, run, token):
    repository = db.session.get(RepositoryImport, run.repository_import_id)
    user_id = run.created_by_user_id or repository.connected_by_user_id
    if not user_id:
        raise ProcessingStageError("ingestion", "The repository has no connected owner for GitHub access.")
    if repository.ingestion_status == "completed" and repository.last_imported_commit_sha == run.commit_sha:
        _stage(run.id, token, "ingestion", status="completed", progress=100,
               message="Source files are already ingested for this commit.", metrics=_metrics_ingestion(repository))
        return
    if repository.ingestion_status in {"completed", "failed"}:
        repository.ingestion_status, repository.ingestion_stage = "not_started", None
        repository.ingestion_progress, repository.error_message = 0, None
        db.session.commit()

    def read():
        db.session.expire_all()
        current = db.session.get(RepositoryImport, repository.id)
        status = current.ingestion_status
        if status == "completed":
            return "completed", 100, current.last_imported_commit_sha, _metrics_ingestion(current), None
        if status == "failed":
            return "failed", current.ingestion_progress, None, _metrics_ingestion(current), current.error_message
        return "in_progress", current.ingestion_progress, None, _metrics_ingestion(current), None

    return _poll(run.id, token, "ingestion", read,
        lambda: start_repository_ingestion(app, repository.id, user_id), message="Ingesting repository files")


def _run_code_analysis(app, run, token):
    repository = db.session.get(RepositoryImport, run.repository_import_id)
    analysis = RepositoryAnalysis.query.filter_by(repository_import_id=repository.id, commit_sha=run.commit_sha).first()
    if analysis and analysis.status == "completed":
        _stage(run.id, token, "code_analysis", status="completed", progress=100,
               message="Code structure is already analyzed for this commit.", metrics=_metrics_analysis(analysis))
        return analysis
    if analysis and analysis.status == "failed":
        analysis.status, analysis.stage, analysis.progress = "queued", "queued", 0
        analysis.error_message = None
        db.session.commit()
    user_id = run.created_by_user_id or repository.connected_by_user_id
    if not user_id:
        raise ProcessingStageError("code_analysis", "The repository owner could not be resolved for code analysis.")
    if analysis is None:
        analysis = RepositoryAnalysis(repository_import_id=repository.id, project_id=repository.project_id,
            commit_sha=run.commit_sha, branch_name=run.branch_name, status="queued", stage="queued")
        db.session.add(analysis)
        db.session.commit()
    analysis_id = analysis.id

    def read():
        db.session.expire_all()
        current = db.session.get(RepositoryAnalysis, analysis_id)
        if current.status == "completed":
            return "completed", 100, current, _metrics_analysis(current), None
        if current.status == "failed":
            return "failed", current.progress, current, _metrics_analysis(current), current.error_message
        return "in_progress", current.progress, current, _metrics_analysis(current), None

    def start():
        current = db.session.get(RepositoryAnalysis, analysis_id)
        current.status, current.stage, current.progress = "queued", "queued", 0
        current.error_message = None
        db.session.commit()
        start_repository_analysis(app, repository.id, run.commit_sha, user_id)

    return _poll(run.id, token, "code_analysis", read, start, message="Analyzing code structure")


def _run_functional_analysis(app, run, token):
    analysis = latest_functional_analysis(run.repository_import_id, run.commit_sha)
    if analysis and analysis.status == "completed":
        _stage(run.id, token, "functional_analysis", status="completed", progress=100,
               message="Functional analysis is already complete for this commit.",
               metrics={"files_processed": analysis.files_examined, "features_extracted": analysis.feature_count,
                        "business_rules": analysis.rule_count, "workflows": analysis.workflow_count})
        return analysis
    technical = RepositoryAnalysis.query.filter_by(repository_import_id=run.repository_import_id,
        commit_sha=run.commit_sha, status="completed").first()
    if not technical:
        raise ProcessingStageError("functional_analysis", "Code structure analysis must complete for this commit first.")
    if analysis is None or analysis.status == "failed":
        latest = analysis
        analysis = FunctionalAnalysis(repository_import_id=run.repository_import_id,
            project_id=run.project_id, technical_analysis_id=technical.id, commit_sha=run.commit_sha,
            branch_name=run.branch_name, version=(latest.version + 1) if latest else 1,
            status="queued", stage="queued", progress=0)
        db.session.add(analysis)
        db.session.commit()
    analysis_id = analysis.id

    def read():
        db.session.expire_all()
        current = db.session.get(FunctionalAnalysis, analysis_id)
        metrics = {"files_processed": current.files_examined, "features_extracted": current.feature_count,
                   "business_rules": current.rule_count, "workflows": current.workflow_count}
        if current.status == "completed":
            return "completed", 100, current, metrics, None
        if current.status == "failed":
            return "failed", current.progress, current, metrics, current.error_message
        return "in_progress", current.progress, current, metrics, None

    def start():
        start_functional_analysis(app, analysis_id)

    return _poll(run.id, token, "functional_analysis", read, start,
                 message="Extracting application features and workflows")


def _knowledge_metrics(build):
    counts = dict(db.session.query(RepositoryKnowledgeChunk.embedding_status,
        func.count(RepositoryKnowledgeChunk.id)).filter_by(build_id=build.id).group_by(
        RepositoryKnowledgeChunk.embedding_status).all())
    return {"source_chunks": build.source_chunk_count or 0,
            "functional_chunks": build.functional_chunk_count or 0,
            "embeddable_chunks": sum(counts.get(state, 0) for state in ("pending", "processing", "completed", "failed", "rate_limited")),
            "pending_embeddings": counts.get("pending", 0),
            "processing_embeddings": counts.get("processing", 0),
            "rate_limited_embeddings": counts.get("rate_limited", 0),
            "embeddings_generated": counts.get("completed", 0),
            "failed_embeddings": counts.get("failed", 0)}


def _build_ready(build):
    if not build or build.status != "completed" or build.failed_chunks:
        return False
    incomplete = RepositoryKnowledgeChunk.query.filter_by(build_id=build.id).filter(or_(
        RepositoryKnowledgeChunk.embedding_status.in_(["pending", "processing", "failed", "rate_limited"]),
        and_(RepositoryKnowledgeChunk.embedding_status == "completed", RepositoryKnowledgeChunk.embedding.is_(None)))).count()
    embeddable = RepositoryKnowledgeChunk.query.filter_by(build_id=build.id).filter(
        RepositoryKnowledgeChunk.embedding_status != "parent_only").count()
    return (build.source_chunk_count + build.functional_chunk_count > 0 and embeddable > 0
            and incomplete == 0 and build.embeddings_generated >= embeddable)


def _run_knowledge_build(app, run, token):
    config = app.config
    dimensions = int(config["RAG_EMBEDDING_DIMENSIONS"])
    actual_dimensions = database_vector_dimensions()
    if dimensions != actual_dimensions or dimensions != int(config["RAG_VECTOR_DIMENSIONS"]):
        raise ProcessingStageError("knowledge_base", f"Knowledge indexing needs a {dimensions}-dimension database column, but PostgreSQL has {actual_dimensions}. Apply the pending embedding migration, then retry.")
    if config.get("RAG_EMBEDDING_PROVIDER") == "ollama" and not embedding_is_configured():
        raise ProcessingStageError("knowledge_base", "Ollama embeddings are not configured. Set OLLAMA_BASE_URL and RAG_EMBEDDING_MODEL in the backend environment, then restart Flask.")
    if config.get("RAG_EMBEDDING_PROVIDER") == "cloudflare" and not embedding_is_configured():
        raise ProcessingStageError("knowledge_base", "Cloudflare Workers AI embeddings are not configured. Check the backend account ID, API token, model, and 1024-dimension settings, then restart Flask.")
    if config.get("RAG_EMBEDDING_PROVIDER") == "ollama":
        ollama = ollama_connection_status()
        if not ollama["connected"] or not ollama["model_available"] or not ollama["answer_model_available"]:
            raise ProcessingStageError("knowledge_base", ollama["message"] or "The required Ollama models are unavailable.")
    existing = latest_build(run.repository_import_id, run.commit_sha)
    if (existing and existing.embedding_model == config["RAG_EMBEDDING_MODEL"]
            and existing.embedding_dimensions == dimensions and _build_ready(existing)):
        _stage(run.id, token, "knowledge_base", status="completed", progress=100,
               message="The commit already has a complete embedding index.", metrics=_knowledge_metrics(existing))
        return existing
    if existing and existing.status in {"queued", "processing"}:
        build = existing
    else:
        technical = RepositoryAnalysis.query.filter_by(repository_import_id=run.repository_import_id,
            commit_sha=run.commit_sha, status="completed").first()
        functional = latest_functional_analysis(run.repository_import_id, run.commit_sha)
        if not technical or not functional or functional.status != "completed":
            raise ProcessingStageError("knowledge_base", "Code and functional analysis must complete for this commit before indexing.")
        build = KnowledgeBaseBuild(repository_import_id=run.repository_import_id, project_id=run.project_id,
            created_by_user_id=run.created_by_user_id, technical_analysis_id=technical.id,
            functional_analysis_id=functional.id, branch_name=run.branch_name, commit_sha=run.commit_sha,
            version=(existing.version + 1) if existing else 1, embedding_model=config["RAG_EMBEDDING_MODEL"],
            embedding_dimensions=dimensions, reranker_model=config["RAG_RERANKER_MODEL"],
            status="queued", stage="queued", progress=0)
        db.session.add(build)
        db.session.commit()
    build_id = build.id

    def read():
        db.session.expire_all()
        current = db.session.get(KnowledgeBaseBuild, build_id)
        metrics = _knowledge_metrics(current)
        if _build_ready(current):
            return "completed", 100, current, metrics, None
        if current.status in {"failed", "partial", "paused", "waiting_for_provider"}:
            return "failed", current.progress, current, metrics, current.error_message or "The embedding index is incomplete."
        lease = current.worker_lease_expires_at
        if lease and lease.tzinfo is None:
            lease = lease.replace(tzinfo=timezone.utc)
        if current.status == "processing" and (not lease or lease <= datetime.now(timezone.utc)):
            start_knowledge_build(app, build_id)
        progress_message = current.error_message if current.stage == "rate_limited" else None
        return "in_progress", current.progress, progress_message, metrics, None

    def start():
        start_knowledge_build(app, build_id)

    return _poll(run.id, token, "knowledge_base", read, start, message="Building the Ollama knowledge index")


def _claim_worker(run_id, token):
    now = datetime.now(timezone.utc)
    result = db.session.execute(update(RepositoryProcessingRun).where(
        RepositoryProcessingRun.id == run_id,
        RepositoryProcessingRun.status.in_(["queued", "processing"]),
        or_(RepositoryProcessingRun.worker_lease_expires_at.is_(None),
            RepositoryProcessingRun.worker_lease_expires_at <= now),
    ).values(worker_token=token, worker_lease_expires_at=now + timedelta(seconds=90), status="processing"))
    db.session.commit()
    return result.rowcount == 1


def _launch_worker(app, run_id):
    with _RUN_LOCK:
        if run_id in _LOCAL_WORKERS:
            return False
        _LOCAL_WORKERS.add(run_id)
    token = str(uuid4())
    worker = threading.Thread(target=_run_pipeline, args=(app, run_id, token),
        name=f"repository-processing-{run_id}", daemon=True)
    worker.start()
    app.logger.info("Repository processing worker started run_id=%s", run_id)
    return True


def _run_pipeline(app, run_id, token):
    with app.app_context():
        claimed = False
        try:
            claimed = _claim_worker(run_id, token)
            if not claimed:
                return
            run = db.session.get(RepositoryProcessingRun, run_id)
            repository = db.session.get(RepositoryImport, run.repository_import_id)
            if not repository:
                raise ProcessingStageError("metadata", "The connected repository no longer exists.")
            raise_if_processing_cancelled(repository.id, run.commit_sha)
            run.started_at = run.started_at or datetime.now(timezone.utc)
            if not (run.error_message or "").startswith("Processing stop requested by user."):
                run.error_message = None
            db.session.commit()

            if not repository.github_repository_id or not repository.repository_url or not repository.selected_branch:
                raise ProcessingStageError("metadata", "Repository metadata is incomplete. Reconnect and validate the repository.")
            _stage(run.id, token, "metadata", status="completed", progress=100,
                   message="Repository metadata is validated and saved.")

            _run_ingestion(app, run, token)
            raise_if_processing_cancelled(repository.id, run.commit_sha)
            repository = db.session.get(RepositoryImport, run.repository_import_id)
            if not repository.last_imported_commit_sha:
                raise ProcessingStageError("ingestion", "Ingestion completed without a source commit SHA.")
            if repository.last_imported_commit_sha != run.commit_sha:
                run.commit_sha = repository.last_imported_commit_sha
                run.branch_name = repository.selected_branch
                db.session.commit()

            _run_code_analysis(app, run, token)
            raise_if_processing_cancelled(repository.id, run.commit_sha)
            _run_functional_analysis(app, run, token)
            raise_if_processing_cancelled(repository.id, run.commit_sha)
            build = _run_knowledge_build(app, run, token)
            raise_if_processing_cancelled(repository.id, run.commit_sha)
            run = db.session.get(RepositoryProcessingRun, run_id)
            run.status, run.current_stage, run.failure_stage = "ready", "knowledge_base", None
            run.error_message = None
            run.completed_at = datetime.now(timezone.utc)
            run.worker_token, run.worker_lease_expires_at = None, None
            stages = dict(run.stages_json or {})
            stages["knowledge_base"] = {"status": "completed", "progress": 100,
                "message": "Embeddings and vector indexing completed.", "error_message": None,
                "metrics": _knowledge_metrics(build)}
            run.stages_json = stages
            db.session.commit()
            app.logger.info("Repository processing ready repository_id=%s commit=%s", repository.id, run.commit_sha)
        except ProcessingCancelled as exc:
            db.session.rollback()
            run = db.session.get(RepositoryProcessingRun, run_id)
            if run:
                stage = run.current_stage
                stages = dict(run.stages_json or _empty_stages())
                current = dict(stages.get(stage) or {})
                current.update({"status": "failed", "error_message": str(exc), "message": "Stopped by user."})
                stages[stage] = current
                run.stages_json = stages
                run.status, run.failure_stage, run.current_stage = "failed", stage, stage
                run.error_message = str(exc)[:500]
                run.worker_token, run.worker_lease_expires_at = None, None
                run.completed_at = datetime.now(timezone.utc)
                db.session.commit()
            app.logger.info("Repository processing stopped repository_id=%s run_id=%s stage=%s",
                run.repository_import_id if run else None, run_id, run.current_stage if run else "unknown")
        except ProcessingStageError as exc:
            db.session.rollback()
            run = db.session.get(RepositoryProcessingRun, run_id)
            if run:
                stopped = (run.error_message or "").startswith(CANCEL_REQUESTED_MESSAGE)
                error_message = CANCELLED_MESSAGE if stopped else str(exc)
                stages = dict(run.stages_json or _empty_stages())
                current = dict(stages.get(exc.stage) or {})
                current.update({"status": "failed", "error_message": error_message,
                    "message": "Stopped by user." if stopped else current.get("message"),
                    "progress": current.get("progress", 0)})
                stages[exc.stage] = current
                run.stages_json = stages
                run.status, run.failure_stage, run.current_stage = "failed", exc.stage, exc.stage
                run.error_message = error_message[:500]
                run.worker_token, run.worker_lease_expires_at = None, None
                db.session.commit()
            app.logger.warning("Repository processing failed repository_id=%s stage=%s error_type=%s",
                run.repository_import_id if run else None, exc.stage, type(exc).__name__)
        except Exception as exc:
            db.session.rollback()
            run = db.session.get(RepositoryProcessingRun, run_id)
            if run:
                run.status, run.failure_stage = "failed", run.current_stage
                run.error_message = "Repository processing failed unexpectedly. Retry this stage or check backend logs."
                stages = dict(run.stages_json or _empty_stages())
                current = dict(stages.get(run.current_stage) or {})
                current.update({"status": "failed", "error_message": run.error_message})
                stages[run.current_stage] = current
                run.stages_json = stages
                run.worker_token, run.worker_lease_expires_at = None, None
                db.session.commit()
            app.logger.exception("Repository processing failed unexpectedly run_id=%s error_type=%s", run_id, type(exc).__name__)
        finally:
            db.session.remove()
            with _RUN_LOCK:
                _LOCAL_WORKERS.discard(run_id)


def create_or_resume_processing(app, repository, user_id, *, retry_failed=False):
    commit_sha = repository.latest_commit_sha or repository.last_imported_commit_sha
    if not commit_sha:
        raise ValueError("No repository commit is available. Refresh the saved repository metadata and try again.")
    run = RepositoryProcessingRun.query.filter_by(repository_import_id=repository.id, commit_sha=commit_sha).with_for_update().first()
    if run is None:
        run = RepositoryProcessingRun(repository_import_id=repository.id, project_id=repository.project_id,
            created_by_user_id=user_id, commit_sha=commit_sha, branch_name=repository.selected_branch,
            status="queued", current_stage="metadata", stages_json=_empty_stages())
        db.session.add(run)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            run = RepositoryProcessingRun.query.filter_by(repository_import_id=repository.id, commit_sha=commit_sha).first()
    elif run.status == "failed" and retry_failed:
        stages = dict(run.stages_json or _empty_stages())
        failed_at = run.failure_stage or run.current_stage
        reset = False
        for key in STAGES:
            if key == failed_at:
                reset = True
            if reset:
                stages[key] = {"status": "waiting", "progress": 0, "message": None, "error_message": None, "metrics": {}}
        run.stages_json, run.status, run.failure_stage, run.error_message = stages, "queued", None, None
        run.current_stage, run.completed_at = failed_at, None
        run.branch_name, run.project_id = repository.selected_branch, repository.project_id
        db.session.commit()
    if run.status in {"queued", "processing"}:
        _launch_worker(app, run.id)
    return run


def processing_run_for_repository(repository):
    commit_sha = repository.latest_commit_sha or repository.last_imported_commit_sha
    if not commit_sha:
        return None
    run = RepositoryProcessingRun.query.filter_by(repository_import_id=repository.id, commit_sha=commit_sha).first()
    # Ingestion can discover and pin a newer branch tip than the metadata
    # snapshot recorded when the repository was connected. Keep polling that
    # active run, but never surface a ready result from an older commit.
    if run is None:
        run = RepositoryProcessingRun.query.filter_by(repository_import_id=repository.id).filter(
            RepositoryProcessingRun.status.in_(["queued", "processing"])
        ).order_by(RepositoryProcessingRun.updated_at.desc()).first()
    if run and run.status in {"queued", "processing"}:
        _launch_worker(current_app._get_current_object(), run.id)
    return run
