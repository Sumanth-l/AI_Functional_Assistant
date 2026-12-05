"""Resumable, commit-scoped knowledge indexing."""
import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from flask import current_app
from sqlalchemy import and_, func, or_, update
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import (FunctionalAnalysis, KnowledgeBaseBuild, RepositoryAnalysis, RepositoryImport,
                      RepositoryKnowledgeChunk, CodeEntity, ImportedRepositoryFile, RepositoryModule)
from .chunking_service import build_chunk_candidates
from .embedding_service import (ModelProviderError, embed_texts, embedding_batch_ranges,
                                estimate_embedding_tokens, embedding_is_configured,
                                embedding_worker_lease_seconds, ollama_connection_status)
from .processing_cancellation import ProcessingCancelled, raise_if_processing_cancelled


ACTIVE_BUILD_STATES = {"queued", "processing"}
_BUILD_LOCK = threading.Lock()
_LOCAL_BUILD_WORKERS = set()


def latest_build(repository_id, commit_sha=None):
    query = KnowledgeBaseBuild.query.filter_by(repository_import_id=repository_id)
    if commit_sha:
        query = query.filter_by(commit_sha=commit_sha)
    return query.order_by(KnowledgeBaseBuild.version.desc(), KnowledgeBaseBuild.created_at.desc()).first()


def resume_if_worker_lease_expired(app, build):
    if not build or build.status != "processing":
        return False
    lease = build.worker_lease_expires_at
    if lease and lease.tzinfo is None:
        lease = lease.replace(tzinfo=timezone.utc)
    if not lease or lease <= datetime.now(timezone.utc):
        return start_knowledge_build(app, build.id)
    return False


def start_knowledge_build(app, build_id):
    with _BUILD_LOCK:
        if build_id in _LOCAL_BUILD_WORKERS:
            return False
        _LOCAL_BUILD_WORKERS.add(build_id)
    thread = threading.Thread(target=_run_build, args=(app, build_id), name=f"repository-rag-index-{build_id}", daemon=True)
    thread.start()
    return True


def _set_progress(build_id, stage, progress):
    build = db.session.get(KnowledgeBaseBuild, build_id)
    if build:
        build.status, build.stage, build.progress = "processing", stage, progress
        db.session.commit()


def _claim_build(build_id, worker_token, *, now=None, lease_seconds=120):
    now = now or datetime.now(timezone.utc)
    claim = KnowledgeBaseBuild.query.filter(
        KnowledgeBaseBuild.id == build_id,
        or_(
            KnowledgeBaseBuild.status == "queued",
            and_(KnowledgeBaseBuild.status == "processing", or_(
                KnowledgeBaseBuild.worker_lease_expires_at.is_(None),
                KnowledgeBaseBuild.worker_lease_expires_at <= now)),
        ),
    ).update({"status": "processing", "worker_token": worker_token,
        "worker_lease_expires_at": now + timedelta(seconds=lease_seconds)}, synchronize_session=False)
    db.session.commit()
    return claim == 1


def _run_build(app, build_id):
    with app.app_context():
        build_started = time.monotonic()
        worker_token = str(uuid4())
        try:
            if not _claim_build(build_id, worker_token, lease_seconds=embedding_worker_lease_seconds()):
                return
            build = db.session.get(KnowledgeBaseBuild, build_id)
            repository = db.session.get(RepositoryImport, build.repository_import_id) if build else None
            if not build or not repository:
                return
            raise_if_processing_cancelled(repository.id, build.commit_sha)
            technical = db.session.get(RepositoryAnalysis, build.technical_analysis_id) if build.technical_analysis_id else None
            if not technical or technical.status != "completed" or technical.commit_sha != build.commit_sha:
                raise ValueError("Complete technical analysis for this exact ingested commit before building the knowledge base.")
            build.status, build.stage, build.progress = "processing", "chunking_source_and_functional_evidence", 5
            build.started_at, build.error_message = datetime.now(timezone.utc), None
            db.session.commit()

            files = ImportedRepositoryFile.query.filter_by(repository_import_id=repository.id,
                branch_name=build.branch_name, commit_sha=build.commit_sha).order_by(ImportedRepositoryFile.path).all()
            if not files:
                raise ValueError("No ingested source files were found for the selected commit and branch.")
            entities = CodeEntity.query.filter_by(analysis_id=technical.id).order_by(CodeEntity.file_path, CodeEntity.line_start).all()
            modules = RepositoryModule.query.filter_by(analysis_id=technical.id).order_by(RepositoryModule.module_key).all()
            functional = FunctionalAnalysis.query.filter_by(repository_import_id=repository.id, commit_sha=build.commit_sha, status="completed").order_by(FunctionalAnalysis.version.desc()).first()
            build.functional_analysis_id = functional.id if functional else None
            candidates = build_chunk_candidates(files, entities, modules, functional,
            max_tokens=min(current_app.config["RAG_MAX_CHUNK_TOKENS"],
                max(100, int(current_app.config.get("RAG_EMBEDDING_MAX_INPUT_TOKENS", 1800)) - 200)),
                overlap_tokens=current_app.config["RAG_CHUNK_OVERLAP_TOKENS"])
            raise_if_processing_cancelled(repository.id, build.commit_sha)
            app.logger.info("Knowledge-base chunking completed build_id=%s repository_id=%s files=%s entities=%s chunks=%s elapsed_seconds=%.2f",
                build.id, repository.id, len(files), len(entities), len(candidates["chunks"]), time.monotonic() - build_started)
            _set_progress(build.id, "saving_hierarchical_chunks", 20)

            existing_rows = db.session.query(RepositoryKnowledgeChunk.id, RepositoryKnowledgeChunk.content_hash,
                RepositoryKnowledgeChunk.embedding_status, RepositoryKnowledgeChunk.embedding.is_not(None)).filter_by(repository_import_id=repository.id,
                branch_name=build.branch_name, commit_sha=build.commit_sha, embedding_model=build.embedding_model).all()
            by_hash = {row.content_hash: (row.id, row.embedding_status, row[3]) for row in existing_rows}
            by_key, current_entries, parent_links = {}, [], []
            existing_updates, clear_embedding_updates = [], []
            for item in candidates["chunks"]:
                previous = by_hash.get(item["content_hash"])
                if previous is None:
                    row = RepositoryKnowledgeChunk(build_id=build.id, repository_import_id=repository.id,
                        project_id=repository.project_id, branch_name=build.branch_name, commit_sha=build.commit_sha,
                        file_path=item["file_path"], chunk_type=item["chunk_type"], entity_name=item["entity_name"],
                        module_id=item["module_id"], start_line=item["start_line"], end_line=item["end_line"],
                        content_hash=item["content_hash"], embedding_model=build.embedding_model,
                        embedding_status=item["embedding_status"], original_content=item["original_content"],
                        search_text=item["search_text"], metadata_json=item["metadata"])
                    db.session.add(row)
                    row_id = row.id
                    status = item["embedding_status"]
                    current_entries.append((row, status))
                else:
                    row_id, previous_status, has_embedding = previous
                    if item["embedding_status"] == "parent_only":
                        status, embedding_value = "parent_only", None
                    elif previous_status == "completed" and has_embedding:
                        status, embedding_value = "completed", "preserve"
                    else:
                        status, embedding_value = "pending", "preserve"
                    values = {"id": row_id, "build_id": build.id, "project_id": repository.project_id,
                        "file_path": item["file_path"], "chunk_type": item["chunk_type"],
                        "entity_name": item["entity_name"], "module_id": item["module_id"],
                        "start_line": item["start_line"], "end_line": item["end_line"],
                        "original_content": item["original_content"], "search_text": item["search_text"],
                        "metadata_json": item["metadata"], "embedding_status": status}
                    if embedding_value is None:
                        values["embedding"] = None
                    (clear_embedding_updates if embedding_value is None else existing_updates).append(values)
                    current_entries.append((row_id, status))
                    row = row_id
                by_key[item["key"]] = row
                parent_links.append((row, item.get("parent_ref")))
            if existing_updates:
                db.session.execute(update(RepositoryKnowledgeChunk), existing_updates)
            if clear_embedding_updates:
                db.session.execute(update(RepositoryKnowledgeChunk), clear_embedding_updates)
            db.session.flush()
            key_lookup = {key: value.id if isinstance(value, RepositoryKnowledgeChunk) else value for key, value in by_key.items()}
            parent_updates = []
            for row, parent_ref in parent_links:
                row_id = row.id if isinstance(row, RepositoryKnowledgeChunk) else row
                parent_id = key_lookup.get(parent_ref) if parent_ref else None
                if isinstance(row, RepositoryKnowledgeChunk):
                    row.parent_chunk_id = parent_id
                else:
                    parent_updates.append({"id": row_id, "parent_chunk_id": parent_id})
            if parent_updates:
                db.session.execute(update(RepositoryKnowledgeChunk), parent_updates)
            current_ids = [row.id if isinstance(row, RepositoryKnowledgeChunk) else row for row, _ in current_entries]
            if current_ids:
                RepositoryKnowledgeChunk.query.filter_by(repository_import_id=repository.id,
                    branch_name=build.branch_name, commit_sha=build.commit_sha, embedding_model=build.embedding_model).filter(
                    ~RepositoryKnowledgeChunk.id.in_(current_ids)).delete(synchronize_session=False)
            build.source_chunk_count = candidates["source_count"]
            build.functional_chunk_count = candidates["functional_count"]
            build.skipped_chunks = candidates["skipped_secret_files"]
            db.session.commit()
            app.logger.info("Knowledge-base chunks saved build_id=%s repository_id=%s chunks=%s elapsed_seconds=%.2f",
                build.id, repository.id, len(current_entries), time.monotonic() - build_started)

            missing_ids = [row.id if isinstance(row, RepositoryKnowledgeChunk) else row
                for row, state in current_entries if state in {"pending", "failed", "rate_limited", "processing"}]
            if missing_ids and not embedding_is_configured():
                build.status, build.stage, build.progress = "waiting_for_provider", "waiting_for_embedding_provider", 25
                if current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama":
                    build.error_message = "Source chunks were saved. Start Ollama and confirm OLLAMA_BASE_URL and the embedding model, then resume indexing."
                elif current_app.config.get("RAG_EMBEDDING_PROVIDER") == "cloudflare":
                    build.error_message = "Source chunks were saved. Configure CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN, then resume indexing."
                else:
                    build.error_message = "Source chunks were saved. Configure the selected embedding endpoint, then resume indexing."
                build.embeddings_generated = RepositoryKnowledgeChunk.query.filter_by(build_id=build.id, embedding_status="completed").count()
                build.completed_at = datetime.now(timezone.utc)
                build.worker_token = build.worker_lease_expires_at = None
                db.session.commit()
                app.logger.warning("Knowledge chunks saved; build is waiting for embedding provider build_id=%s repository_id=%s commit=%s chunks=%s elapsed_seconds=%.2f",
                    build.id, repository.id, build.commit_sha, len(missing_ids), time.monotonic() - build_started)
                return

            completed_before = sum(1 for _, state in current_entries if state == "completed")
            missing_rows = [row for row in RepositoryKnowledgeChunk.query.filter(
                RepositoryKnowledgeChunk.id.in_(missing_ids)).order_by(RepositoryKnowledgeChunk.id).all()]
            try:
                batch_ranges = embedding_batch_ranges([row.search_text for row in missing_rows])
            except ModelProviderError as exc:
                item_limit = int(current_app.config.get("RAG_EMBEDDING_MAX_INPUT_TOKENS", 1800))
                batch_limit = int(current_app.config.get("RAG_EMBEDDING_MAX_BATCH_TOKENS", 12000))
                minute_limit = int(current_app.config.get("RAG_EMBEDDING_TOKENS_PER_MINUTE", 0))
                if minute_limit:
                    batch_limit = min(batch_limit, minute_limit)
                too_large = [row for row in missing_rows if row.embedding_status != "completed"
                    and estimate_embedding_tokens(row.search_text) > min(item_limit, batch_limit)]
                if not too_large:
                    too_large = missing_rows[:1]
                for row in too_large:
                    row.embedding_status = "failed"
                build.status, build.stage = "partial", "embedding_input_error"
                build.error_message = str(exc)[:500]
                build.failed_chunks = len(too_large)
                build.completed_at = datetime.now(timezone.utc)
                build.worker_token = build.worker_lease_expires_at = None
                db.session.commit()
                return
            completed_this_build = completed_before
            for start_index, end_index in batch_ranges:
                raise_if_processing_cancelled(repository.id, build.commit_sha)
                batch = missing_rows[start_index:end_index]
                batch_ids = [row.id for row in batch]
                try:
                    for row in batch:
                        row.embedding_status = "processing"
                    build.status, build.stage, build.error_message = "processing", "generating_embeddings", None
                    build.worker_lease_expires_at = datetime.now(timezone.utc) + timedelta(
                        seconds=embedding_worker_lease_seconds())
                    db.session.commit()

                    def report_retry(scope, delay, attempt, max_retries):
                        current_build = db.session.get(KnowledgeBaseBuild, build_id)
                        current_build.status, current_build.stage = "processing", "rate_limited"
                        current_build.error_message = (
                            f"The embedding provider is busy ({scope}). Retry {attempt}/{max_retries} "
                            f"scheduled in {int(delay)} seconds."
                        )[:500]
                        current_build.worker_lease_expires_at = datetime.now(timezone.utc) + timedelta(
                            seconds=max(embedding_worker_lease_seconds(), int(delay + 30)))
                        db.session.commit()

                    vectors = embed_texts([row.search_text for row in batch], input_type="document",
                                          on_retry=report_retry)
                    raise_if_processing_cancelled(repository.id, build.commit_sha)
                    if len(vectors) != len(batch):
                        raise ModelProviderError(
                            "The embedding provider returned a different number of vectors than requested.",
                            permanent=True,
                        )
                    for row, vector in zip(batch, vectors):
                        row.embedding, row.embedding_status = vector, "completed"
                    completed_this_build += len(batch)
                    build.embeddings_generated = completed_this_build
                    build.stage = "generating_embeddings"
                    build.error_message = None
                    build.progress = min(95, 30 + int((end_index) * 65 / max(1, len(missing_rows))))
                    db.session.commit()
                except ModelProviderError as exc:
                    db.session.rollback()
                    build = db.session.get(KnowledgeBaseBuild, build_id)
                    for row_id in batch_ids:
                        row = db.session.get(RepositoryKnowledgeChunk, row_id)
                        if row and row.embedding is None:
                            row.embedding_status = "rate_limited" if exc.rate_limited else "failed"
                    build.failed_chunks = RepositoryKnowledgeChunk.query.filter_by(build_id=build.id).filter(
                        RepositoryKnowledgeChunk.embedding_status.in_(["failed", "rate_limited"])).count()
                    build.status, build.stage = ("paused", "quota_paused") if exc.rate_limited else ("partial", "embedding_provider_error")
                    build.error_message = str(exc)[:500]
                    build.completed_at = datetime.now(timezone.utc)
                    build.worker_token = build.worker_lease_expires_at = None
                    db.session.commit()
                    app.logger.warning("Knowledge embedding batch stopped repository_id=%s error_type=%s rate_limited=%s quota_scope=%s",
                        repository.id, type(exc).__name__, exc.rate_limited, exc.quota_scope)
                    return

            build = db.session.get(KnowledgeBaseBuild, build_id)
            build.embeddings_generated = RepositoryKnowledgeChunk.query.filter_by(build_id=build.id, embedding_status="completed").count()
            build.failed_chunks = RepositoryKnowledgeChunk.query.filter_by(build_id=build.id, embedding_status="failed").count()
            build.status = "partial" if build.failed_chunks else "completed"
            build.stage, build.progress = build.status, 100
            build.completed_at = datetime.now(timezone.utc)
            build.worker_token = build.worker_lease_expires_at = None
            db.session.commit()
            app.logger.info("Knowledge base build completed repository_id=%s commit=%s chunks=%s embedded=%s failed=%s", repository.id, build.commit_sha, len(current_entries), build.embeddings_generated, build.failed_chunks)
        except ProcessingCancelled as exc:
            db.session.rollback()
            build = db.session.get(KnowledgeBaseBuild, build_id)
            if build:
                RepositoryKnowledgeChunk.query.filter_by(build_id=build.id, embedding_status="processing").update(
                    {"embedding_status": "pending"}, synchronize_session=False)
                build.status, build.stage = "paused", "stopped_by_user"
                build.error_message = str(exc)[:500]
                build.failed_chunks = RepositoryKnowledgeChunk.query.filter_by(build_id=build.id,
                    embedding_status="failed").count()
                build.completed_at = datetime.now(timezone.utc)
                build.worker_token = build.worker_lease_expires_at = None
                db.session.commit()
            app.logger.info("Knowledge-base build stopped build_id=%s", build_id)
        except (ValueError, SQLAlchemyError) as exc:
            db.session.rollback()
            build = db.session.get(KnowledgeBaseBuild, build_id)
            if build:
                build.status, build.stage = "failed", "failed"
                build.error_message = (str(exc) if isinstance(exc, ValueError) else "Knowledge base records could not be saved to PostgreSQL.")[:500]
                build.completed_at = datetime.now(timezone.utc)
                build.worker_token = build.worker_lease_expires_at = None
                db.session.commit()
            app.logger.exception("Knowledge base build failed build_id=%s", build_id)
        except Exception:
            db.session.rollback()
            build = db.session.get(KnowledgeBaseBuild, build_id)
            if build:
                build.status, build.stage = "failed", "failed"
                build.error_message = "Knowledge base build failed unexpectedly. Check the backend log."
                build.completed_at = datetime.now(timezone.utc)
                build.worker_token = build.worker_lease_expires_at = None
                db.session.commit()
            app.logger.exception("Knowledge base build failed unexpectedly build_id=%s", build_id)
        finally:
            db.session.remove()
            with _BUILD_LOCK:
                _LOCAL_BUILD_WORKERS.discard(build_id)


def knowledge_base_status(repository_id, commit_sha=None):
    build = latest_build(repository_id, commit_sha)
    if not build:
        return None
    resume_if_worker_lease_expired(current_app._get_current_object(), build)
    return build.to_dict()


def knowledge_base_statistics(repository, build):
    commit_sha = build.commit_sha if build else repository.last_imported_commit_sha
    branch = build.branch_name if build else repository.selected_branch
    query = RepositoryKnowledgeChunk.query.filter_by(repository_import_id=repository.id, commit_sha=commit_sha, branch_name=branch)
    if build:
        query = query.filter_by(embedding_model=build.embedding_model)
    grouped = query.with_entities(RepositoryKnowledgeChunk.chunk_type, RepositoryKnowledgeChunk.embedding_status,
        func.count(RepositoryKnowledgeChunk.id)).group_by(RepositoryKnowledgeChunk.chunk_type,
        RepositoryKnowledgeChunk.embedding_status).all() if commit_sha else []
    code_types = {"file_context", "file_section", *{"function", "method", "class", "react_component", "api_route", "database_model", "database_table", "database_relationship", "middleware", "authentication", "import", "export"}}
    functional_types = {"functional_feature", "business_rule", "user_role", "workflow", "workflow_step", "module_relationship", "application_overview"}
    source_count = sum(count for chunk_type, _, count in grouped if chunk_type in code_types)
    functional_count = sum(count for chunk_type, _, count in grouped if chunk_type in functional_types)
    embedded_count = sum(count for _, state, count in grouped if state == "completed")
    failed_count = sum(count for _, state, count in grouped if state == "failed")
    rate_limited_count = sum(count for _, state, count in grouped if state == "rate_limited")
    pending_count = sum(count for _, state, count in grouped if state == "pending")
    processing_count = sum(count for _, state, count in grouped if state == "processing")
    return {
        "repository_id": repository.id, "project_id": repository.project_id, "branch_name": branch,
        "commit_sha": commit_sha, "status": build.status if build else "not_built",
        "source_code_chunks": source_count,
        "functional_knowledge_chunks": functional_count,
        "embeddings_generated": embedded_count,
        "failed_chunks": failed_count,
        "rate_limited_chunks": rate_limited_count,
        "pending_chunks": pending_count,
        "processing_chunks": processing_count,
        "skipped_secret_files": build.skipped_chunks if build else 0,
        "embedding_provider": current_app.config.get("RAG_EMBEDDING_PROVIDER", "ollama"),
        "embedding_model": build.embedding_model if build else current_app.config["RAG_EMBEDDING_MODEL"],
        "embedding_dimensions": build.embedding_dimensions if build else current_app.config["RAG_EMBEDDING_DIMENSIONS"],
        "answer_model": current_app.config.get("OLLAMA_CHAT_MODEL", "qwen3:4b"),
        "reranker_model": build.reranker_model if build else current_app.config["RAG_RERANKER_MODEL"],
        "embedding_provider_configured": embedding_is_configured(),
        "ollama_connection": (ollama_connection_status()
            if current_app.config.get("RAG_EMBEDDING_PROVIDER") == "ollama" else None),
        "reranker_provider_configured": bool(current_app.config.get("RAG_RERANK_BASE_URL")),
        "last_indexed_at": build.completed_at.isoformat() if build and build.completed_at else None,
        "error_message": build.error_message if build else None,
    }
