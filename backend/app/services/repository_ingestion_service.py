import hashlib
import re
import threading
from datetime import datetime, timezone
from pathlib import PurePosixPath

from flask import current_app
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import GitHubConnection, ImportedRepositoryFile, RepositoryImport
from .github_service import GitHubClient, GitHubServiceError
from .processing_cancellation import ProcessingCancelled, raise_if_processing_cancelled


SOURCE_LANGUAGES = {
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".py": "Python",
    ".java": "Java",
    ".html": "HTML",
    ".css": "CSS",
    ".json": "JSON",
    ".md": "Markdown",
    ".sql": "SQL",
    ".yml": "YAML",
    ".yaml": "YAML",
    ".prisma": "Prisma",
}

SKIP_DIRECTORIES = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build",
    "coverage", ".next", ".nuxt", ".pytest_cache", ".mypy_cache", ".tox",
    ".agents", ".claude", ".cursor", ".devin",
}
SECRET_FILE_NAMES = {
    ".npmrc", ".pypirc", ".netrc", "id_rsa", "id_ed25519", "credentials",
    "credentials.json", "service-account.json", "secrets.json", "secrets.yml", "secrets.yaml",
}
SECRET_EXTENSIONS = {".pem", ".key", ".p12", ".pfx", ".keystore"}
ACTIVE_INGESTION_STATES = {"preparing", "fetching_tree", "downloading", "saving"}
SECRET_CONTENT_PATTERNS = (
    re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(rb"\bAKIA[0-9A-Z]{16}\b"),
)


def _path_details(path):
    if not isinstance(path, str) or not path or "\\" in path:
        return None
    parts = PurePosixPath(path).parts
    if not parts or path.startswith("/") or ".." in parts or any(part in {"", "."} for part in parts):
        return None
    if len(path) > 2048 or len(parts[-1]) > 255:
        return None
    if any(part.casefold() in SKIP_DIRECTORIES for part in parts[:-1]):
        return None
    basename = parts[-1]
    lowered = basename.casefold()
    if lowered.startswith(".env") or lowered.endswith(".env") or lowered in SECRET_FILE_NAMES:
        return None
    if lowered.startswith(("secret.", "secrets.", "credentials.")):
        return None
    if PurePosixPath(lowered).suffix in SECRET_EXTENSIONS:
        return None
    if lowered.endswith((".min.js", ".min.css", ".bundle.js", ".bundle.css")):
        return None
    if re.search(r"(?:^|[._-])generated(?:[._-]|$)", lowered):
        return None
    extension = PurePosixPath(lowered).suffix
    language = SOURCE_LANGUAGES.get(extension)
    if not language:
        return None
    return {
        "path": PurePosixPath(*parts).as_posix(),
        "file_name": basename,
        "file_extension": extension,
        "language": language,
    }


def _snapshot(repository):
    return {
        "repository_id": repository.id,
        "branch_name": repository.selected_branch,
        "commit_sha": repository.last_imported_commit_sha or repository.latest_commit_sha,
        "ingestion_status": repository.ingestion_status,
        "ingestion_stage": repository.ingestion_stage,
        "progress_percent": repository.ingestion_progress,
        "files_discovered": repository.files_discovered,
        "files_supported": repository.files_supported,
        "files_downloaded": repository.files_downloaded,
        "files_skipped": repository.files_skipped,
        "total_source_bytes": repository.total_bytes,
        "files_saved": repository.file_count,
        "error_message": repository.error_message,
        "updated_at": repository.updated_at.isoformat() if repository.updated_at else None,
    }


def start_repository_ingestion(app, repository_id, user_id):
    worker = threading.Thread(
        target=_run_ingestion,
        args=(app, repository_id, user_id),
        name=f"repository-ingestion-{repository_id}",
        daemon=True,
    )
    worker.start()


def _set_progress(repository_id, **values):
    repository = db.session.get(RepositoryImport, repository_id)
    if repository is None:
        raise GitHubServiceError("The connected repository was removed during ingestion.", 404)
    for key, value in values.items():
        setattr(repository, key, value)
    db.session.commit()
    return repository


def _store_file(repository_id, project_id, branch_name, commit_sha, details, raw_content, blob_sha, existing):
    file_sha = hashlib.sha256(raw_content).hexdigest()
    content = raw_content.decode("utf-8")
    if existing is None:
        existing = ImportedRepositoryFile(
            repository_import_id=repository_id,
            project_id=project_id,
            branch_name=branch_name,
            commit_sha=commit_sha,
            path=details["path"],
        )
        db.session.add(existing)
    existing.file_name = details["file_name"]
    existing.project_id = project_id
    existing.file_extension = details["file_extension"]
    existing.language = details["language"]
    existing.sha256 = file_sha
    existing.github_blob_sha = blob_sha
    existing.size_bytes = len(raw_content)
    existing.content = content
    existing.branch_name = branch_name
    existing.commit_sha = commit_sha
    return existing


def _run_ingestion(app, repository_id, user_id):
    with app.app_context():
        try:
            repository = db.session.get(RepositoryImport, repository_id)
            if repository is None:
                return
            raise_if_processing_cancelled(repository_id,
                repository.last_imported_commit_sha or repository.latest_commit_sha)
            previously_imported_commit = repository.last_imported_commit_sha
            previously_imported_at = repository.last_imported_at
            connection = GitHubConnection.query.filter_by(user_id=user_id, status="connected").first()
            if connection is None:
                raise GitHubServiceError("Connect your GitHub account again before ingesting this repository.", 401)

            repository.ingestion_status = "preparing"
            repository.ingestion_stage = "preparing_repository"
            repository.ingestion_progress = 1
            repository.error_message = None
            db.session.commit()

            client = GitHubClient(connection)
            branch_name = repository.selected_branch or repository.default_branch
            branch = client.branch(repository.github_owner, repository.repository_name, branch_name)
            commit_sha = branch.get("commit_sha")
            if not commit_sha:
                raise GitHubServiceError("GitHub did not return a commit for the selected branch.", 422)

            if previously_imported_commit == commit_sha and previously_imported_at:
                repository.latest_commit_sha = commit_sha
                repository.ingestion_stage = "completed"
                repository.ingestion_progress = 100
                repository.error_message = None
                db.session.commit()
                return

            repository.latest_commit_sha = commit_sha
            repository.selected_branch = branch_name
            repository.ingestion_status = "fetching_tree"
            repository.ingestion_stage = "fetching_file_structure"
            repository.ingestion_progress = 5
            db.session.commit()

            tree = client.tree(repository.github_owner, repository.repository_name, commit_sha)
            entries = tree.get("tree") or []
            max_tree_entries = current_app.config["GITHUB_MAX_TREE_ENTRIES"]
            if tree.get("truncated") or len(entries) > max_tree_entries:
                raise GitHubServiceError(
                    f"The repository tree exceeds the safe ingestion limit of {max_tree_entries} entries.",
                    413,
                )

            blob_entries = [entry for entry in entries if entry.get("type") == "blob"]
            candidates = []
            skipped = 0
            max_file_bytes = current_app.config["GITHUB_MAX_SOURCE_FILE_BYTES"]
            for tree_index, entry in enumerate(blob_entries, start=1):
                if tree_index == 1 or tree_index % 250 == 0:
                    raise_if_processing_cancelled(repository_id, commit_sha)
                details = _path_details(entry.get("path"))
                if details is None:
                    skipped += 1
                    continue
                size = entry.get("size")
                if not isinstance(size, int) or size < 0 or size > max_file_bytes:
                    skipped += 1
                    continue
                if entry.get("mode") not in (None, "100644", "100755"):
                    skipped += 1
                    continue
                if not entry.get("sha"):
                    skipped += 1
                    continue
                candidates.append((entry, details))

            supported_count = len(candidates)
            max_files = current_app.config["GITHUB_MAX_IMPORT_FILES"]
            if len(candidates) > max_files:
                skipped += len(candidates) - max_files
                candidates = candidates[:max_files]

            repository.files_discovered = len(blob_entries)
            repository.files_supported = supported_count
            repository.files_downloaded = 0
            repository.files_skipped = skipped
            repository.ingestion_status = "downloading"
            repository.ingestion_stage = "downloading_source_files"
            repository.ingestion_progress = 8
            db.session.commit()

            existing_rows = ImportedRepositoryFile.query.filter_by(
                repository_import_id=repository_id,
                branch_name=branch_name,
            ).all()
            existing_by_path = {item.path: item for item in existing_rows}
            stored_paths = set()
            stored_bytes = 0
            downloaded = 0
            skipped_total_limit = 0
            max_total_bytes = current_app.config["GITHUB_MAX_IMPORT_BYTES"]

            for index, (entry, details) in enumerate(candidates, start=1):
                if index == 1 or index % 5 == 0:
                    raise_if_processing_cancelled(repository_id, commit_sha)
                blob_sha = entry["sha"]
                file_row = existing_by_path.get(details["path"])
                if file_row is None or file_row.github_blob_sha != blob_sha:
                    raw_content = client.blob(repository.github_owner, repository.repository_name, blob_sha)
                    downloaded += 1
                    raise_if_processing_cancelled(repository_id, commit_sha)
                else:
                    raw_content = file_row.content.encode("utf-8")

                if b"\x00" in raw_content:
                    skipped += 1
                    continue
                if any(pattern.search(raw_content) for pattern in SECRET_CONTENT_PATTERNS):
                    skipped += 1
                    continue
                try:
                    raw_content.decode("utf-8")
                except UnicodeDecodeError:
                    skipped += 1
                    continue
                if len(raw_content) > max_file_bytes or stored_bytes + len(raw_content) > max_total_bytes:
                    skipped_total_limit += 1
                    continue

                _store_file(repository_id, repository.project_id, branch_name, commit_sha, details, raw_content, blob_sha, file_row)
                stored_paths.add(details["path"])
                stored_bytes += len(raw_content)

                if index % 10 == 0 or index == len(candidates):
                    progress = 10 + int(75 * index / max(1, len(candidates)))
                    repository = db.session.get(RepositoryImport, repository_id)
                    repository.files_downloaded = downloaded
                    repository.files_skipped = skipped + skipped_total_limit
                    repository.file_count = len(stored_paths)
                    repository.total_bytes = stored_bytes
                    repository.ingestion_progress = progress
                    db.session.commit()

            repository = db.session.get(RepositoryImport, repository_id)
            raise_if_processing_cancelled(repository_id, commit_sha)
            repository.ingestion_status = "saving"
            repository.ingestion_stage = "saving_source_files"
            repository.ingestion_progress = 92
            repository.files_downloaded = downloaded
            repository.files_skipped = skipped + skipped_total_limit
            repository.file_count = len(stored_paths)
            repository.total_bytes = stored_bytes
            db.session.commit()

            stale_query = ImportedRepositoryFile.query.filter_by(
                repository_import_id=repository_id,
                branch_name=branch_name,
            )
            if stored_paths:
                stale_query = stale_query.filter(ImportedRepositoryFile.path.notin_(stored_paths))
            stale_rows = stale_query.all()
            for stale_index, stale in enumerate(stale_rows, start=1):
                if stale_index == 1 or stale_index % 20 == 0:
                    raise_if_processing_cancelled(repository_id, commit_sha)
                db.session.delete(stale)
            repository = db.session.get(RepositoryImport, repository_id)
            repository.last_imported_commit_sha = commit_sha
            repository.last_imported_at = datetime.now(timezone.utc)
            repository.import_status = "completed"
            repository.ingestion_status = "completed"
            repository.ingestion_stage = "completed"
            repository.ingestion_progress = 100
            repository.error_message = None
            db.session.commit()
            app.logger.info(
                "Repository ingestion completed repository_import_id=%s user_id=%s branch=%s commit=%s files=%s downloaded=%s skipped=%s bytes=%s",
                repository_id, user_id, branch_name, commit_sha, repository.file_count, downloaded,
                repository.files_skipped, stored_bytes,
            )
        except ProcessingCancelled as error:
            db.session.rollback()
            repository = db.session.get(RepositoryImport, repository_id)
            if repository:
                repository.ingestion_status = "failed"
                repository.ingestion_stage = "failed"
                repository.error_message = str(error)[:500]
                db.session.commit()
            app.logger.info("Repository ingestion stopped repository_import_id=%s user_id=%s", repository_id, user_id)
        except GitHubServiceError as error:
            db.session.rollback()
            repository = db.session.get(RepositoryImport, repository_id)
            if repository:
                repository.ingestion_status = "failed"
                repository.ingestion_stage = "failed"
                repository.error_message = error.message[:500]
                db.session.commit()
            app.logger.warning(
                "Repository ingestion failed repository_import_id=%s user_id=%s status=%s detail=%s",
                repository_id, user_id, error.status_code, error.message,
            )
        except SQLAlchemyError as error:
            db.session.rollback()
            repository = db.session.get(RepositoryImport, repository_id)
            if repository:
                repository.ingestion_status = "failed"
                repository.ingestion_stage = "failed"
                repository.error_message = "The database could not save the repository files."
                db.session.commit()
            app.logger.exception("Repository ingestion database failure repository_import_id=%s", repository_id)
        except Exception:
            db.session.rollback()
            repository = db.session.get(RepositoryImport, repository_id)
            if repository:
                repository.ingestion_status = "failed"
                repository.ingestion_stage = "failed"
                repository.error_message = "Repository ingestion failed unexpectedly. Check the backend log."
                db.session.commit()
            app.logger.exception("Repository ingestion failed unexpectedly repository_import_id=%s", repository_id)
        finally:
            db.session.remove()


def repository_ingestion_snapshot(repository_id):
    repository = db.session.get(RepositoryImport, repository_id)
    return _snapshot(repository) if repository else None
