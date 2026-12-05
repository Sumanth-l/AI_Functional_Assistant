from datetime import timedelta
import re
from urllib.parse import urlencode, urlsplit

from flask import Blueprint, current_app, jsonify, redirect, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import CodeEntity, GitHubConnection, GitHubOAuthState, ImportedRepositoryFile, Project, ProjectMember, RepositoryAnalysis, RepositoryImport, RepositoryModule, User
from ..services.github_service import (
    GitHubClient,
    GitHubConfigurationError,
    GitHubServiceError,
    consume_oauth_state,
    create_oauth_state,
    exchange_oauth_code,
    github_oauth_is_configured,
    make_authorization_url,
    save_connection,
    validate_repository_access,
)
from ..services.repository_ingestion_service import (
    ACTIVE_INGESTION_STATES,
    repository_ingestion_snapshot,
    start_repository_ingestion,
)
from ..services.repository_analysis_service import ACTIVE_ANALYSIS_STATES, analysis_snapshot, start_repository_analysis
from ..services.repository_processing_service import create_or_resume_processing

github_blueprint = Blueprint("github", __name__)
GITHUB_REPOSITORY_PART = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


def _parse_github_repository_url(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 2048:
        return None
    try:
        parsed = urlsplit(value.strip())
        if (
            parsed.scheme != "https"
            or parsed.hostname not in {"github.com", "www.github.com"}
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
            or parsed.query
            or parsed.fragment
        ):
            return None
    except ValueError:
        return None
    parts = parsed.path.strip("/").split("/")
    if len(parts) != 2:
        return None
    owner, repository = parts
    if repository.lower().endswith(".git"):
        repository = repository[:-4]
    if not GITHUB_REPOSITORY_PART.fullmatch(owner) or not GITHUB_REPOSITORY_PART.fullmatch(repository):
        return None
    return owner, repository


def _actor():
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return None
    user = db.session.get(User, user_id)
    return user if user and user.is_active else None


def _github_error(error):
    response = jsonify(status="error", message=error.message)
    if error.retry_after:
        response.headers["Retry-After"] = str(error.retry_after)
    return response, error.status_code


def _oauth_redirect(result):
    target = f"{current_app.config['FRONTEND_ORIGIN'].rstrip('/')}/integrations/github"
    return redirect(f"{target}?{urlencode(result)}")


def _connection_for(user):
    connection = GitHubConnection.query.filter_by(user_id=user.id).first()
    if not connection:
        return None, (jsonify(status="error", message="Connect a GitHub account first."), 409)
    if connection.status != "connected":
        return None, (jsonify(status="error", message="GitHub authorization needs to be renewed."), 401)
    return connection, None


def _page_parameters():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "30"))
    except ValueError:
        return None, None, (jsonify(status="error", message="page and per_page must be integers."), 400)
    if page < 1 or not 1 <= per_page <= 100:
        return None, None, (jsonify(status="error", message="page must be positive and per_page must be between 1 and 100."), 400)
    return page, per_page, None


def _redirect_with_error(error):
    if isinstance(error, GitHubConfigurationError):
        return _oauth_redirect({"github": "error", "reason": "configuration", "detail": str(error)[:180]})
    if isinstance(error, GitHubServiceError):
        return _oauth_redirect({"github": "error", "reason": "github", "detail": error.message[:180]})
    return _oauth_redirect({"github": "error", "reason": "callback"})


@github_blueprint.get("/connect")
@jwt_required()
def connect_github():
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    if not github_oauth_is_configured():
        return jsonify(status="error", message="GitHub OAuth is not configured on the server."), 503
    try:
        state = create_oauth_state(actor.id)
        current_app.logger.info("GitHub OAuth started for app_user_id=%s", actor.id)
        return jsonify(status="success", authorization_url=make_authorization_url(state)), 200
    except GitHubConfigurationError as error:
        return jsonify(status="error", message=str(error)), 503
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not begin GitHub authorization: %s", type(error).__name__)
        return jsonify(status="error", message="GitHub authorization is temporarily unavailable."), 503


@github_blueprint.get("/callback")
def github_callback():
    stage = "validate_state"
    state = request.args.get("state")
    try:
        user_id = consume_oauth_state(state)
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not validate GitHub OAuth state: %s", type(error).__name__)
        return _oauth_redirect({"github": "error", "reason": "state"})
    if not user_id:
        current_app.logger.warning("GitHub OAuth callback rejected: state invalid, expired, or already used")
        return _oauth_redirect({"github": "error", "reason": "state"})
    if request.args.get("error"):
        current_app.logger.info("GitHub OAuth was denied by the user")
        return _oauth_redirect({"github": "denied"})
    code = request.args.get("code")
    if not code or len(code) > 2048:
        current_app.logger.warning("GitHub OAuth callback did not include a valid authorization code")
        return _oauth_redirect({"github": "error", "reason": "callback"})

    try:
        stage = "exchange_code"
        token_data = exchange_oauth_code(code)
        current_app.logger.info("GitHub OAuth authorization code exchange succeeded for app_user_id=%s", user_id)
        # The token is used only on the backend and is never included in the redirect.
        stage = "load_github_profile"
        profile = GitHubClient._profile_with_token(token_data["access_token"])
        user = db.session.get(User, user_id)
        if not user or not user.is_active:
            current_app.logger.warning("GitHub OAuth callback user is unavailable app_user_id=%s", user_id)
            return _oauth_redirect({"github": "error", "reason": "account"})
        stage = "save_connection"
        save_connection(user.id, token_data, profile)
        current_app.logger.info("GitHub OAuth connection saved for app_user_id=%s", user_id)
        return _oauth_redirect({"github": "connected"})
    except (GitHubConfigurationError, GitHubServiceError) as error:
        db.session.rollback()
        current_app.logger.warning("GitHub OAuth callback failed at stage=%s error_type=%s detail=%s", stage, type(error).__name__, getattr(error, "message", str(error))[:180])
        return _redirect_with_error(error)
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not save GitHub account connection: %s", type(error).__name__)
        return _oauth_redirect({"github": "error", "reason": "storage"})


@github_blueprint.get("/status")
@jwt_required()
def github_status():
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    try:
        connection = GitHubConnection.query.filter_by(user_id=actor.id).first()
        if not connection:
            return jsonify(status="success", connected=False, account=None, repository_count=0), 200
        if connection.status != "connected":
            return jsonify(status="success", connected=False, reauthorization_required=True, account={"login": connection.github_login}, repository_count=0), 200
        client = GitHubClient(connection)
        account = client.account()
        connection.github_login = account.get("login", connection.github_login)
        connection.avatar_url = account.get("avatar_url", connection.avatar_url)
        db.session.commit()
        repository_count = client.repository_count()
        return jsonify(
            status="success",
            connected=True,
            account={"id": connection.github_user_id, "login": connection.github_login, "avatar_url": connection.avatar_url},
            repository_count=repository_count,
        ), 200
    except GitHubServiceError as error:
        cause = error.__cause__
        current_app.logger.warning(
            "GitHub status request failed status=%s cause_type=%s detail=%s",
            error.status_code,
            type(cause).__name__ if cause else "none",
            error.message,
        )
        if error.status_code == 401:
            return jsonify(status="success", connected=False, reauthorization_required=True, account={"login": connection.github_login}, repository_count=0), 200
        return _github_error(error)
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not read GitHub connection status: %s", type(error).__name__)
        return jsonify(status="error", message="GitHub status is temporarily unavailable."), 503


@github_blueprint.get("/repositories")
@jwt_required()
def list_github_repositories():
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    page, per_page, error = _page_parameters()
    if error:
        return error
    connection, error = _connection_for(actor)
    if error:
        return error
    try:
        repositories, has_next = GitHubClient(connection).list_repositories(page, per_page)
        return jsonify(status="success", repositories=repositories, page=page, per_page=per_page, has_next=has_next), 200
    except GitHubServiceError as error:
        return _github_error(error)


@github_blueprint.get("/repositories/<owner>/<repo>")
@jwt_required()
def get_github_repository(owner, repo):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    connection, error = _connection_for(actor)
    if error:
        return error
    try:
        repository = GitHubClient(connection).repository(owner, repo)
        return jsonify(status="success", repository=repository), 200
    except GitHubServiceError as error:
        return _github_error(error)


@github_blueprint.get("/repositories/<owner>/<repo>/branches")
@jwt_required()
def list_github_branches(owner, repo):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    page, per_page, error = _page_parameters()
    if error:
        return error
    connection, error = _connection_for(actor)
    if error:
        return error
    try:
        branches, has_next = GitHubClient(connection).list_branches(owner, repo, page, per_page)
        return jsonify(status="success", branches=branches, page=page, per_page=per_page, has_next=has_next), 200
    except GitHubServiceError as error:
        return _github_error(error)


@github_blueprint.post("/repositories/associate")
@jwt_required()
def associate_github_repository():
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(status="error", message="A JSON request body is required."), 400
    owner = body.get("owner")
    name = body.get("repository")
    repository_url = body.get("repository_url")
    project_id = body.get("project_id")
    if project_id is not None and (isinstance(project_id, bool) or not isinstance(project_id, int) or project_id < 1):
        return jsonify(status="error", message="project_id must be a positive integer when provided."), 400
    if repository_url is not None:
        parsed_repository = _parse_github_repository_url(repository_url)
        if not parsed_repository:
            return jsonify(status="error", message="Enter a valid GitHub repository URL, such as https://github.com/owner/repository."), 400
        parsed_owner, parsed_name = parsed_repository
        if (owner is not None and not isinstance(owner, str)) or (name is not None and not isinstance(name, str)):
            return jsonify(status="error", message="Repository owner or name is invalid."), 400
        if owner and name and (owner.casefold() != parsed_owner.casefold() or name.casefold() != parsed_name.casefold()):
            return jsonify(status="error", message="The repository URL does not match the selected repository."), 400
        owner, name = parsed_owner, parsed_name
    elif not isinstance(owner, str) or not isinstance(name, str) or not owner.strip() or not name.strip():
        return jsonify(status="error", message="Select a repository or enter its GitHub URL."), 400
    else:
        owner, name = owner.strip(), name.strip()
        if not GITHUB_REPOSITORY_PART.fullmatch(owner) or not GITHUB_REPOSITORY_PART.fullmatch(name.removesuffix(".git")):
            return jsonify(status="error", message="Repository owner or name is invalid."), 400
        name = name.removesuffix(".git")

    try:
        project = None
        if project_id is not None:
            membership = ProjectMember.query.filter_by(project_id=project_id, user_id=actor.id).first()
            if not membership:
                return jsonify(status="error", message="Project not found or not accessible."), 404
            if membership.role != "admin":
                return jsonify(status="error", message="Project administrator permission is required to connect a repository."), 403
            project = db.session.get(Project, project_id)
        connection, error = _connection_for(actor)
        if error:
            return error
        repository = validate_repository_access(GitHubClient(connection), owner, name)
        existing = RepositoryImport.query.filter_by(
            connected_by_user_id=actor.id,
            github_repository_id=repository["id"],
        ).with_for_update().first()
        if existing is None and project is not None:
            existing = RepositoryImport.query.filter_by(project_id=project.id).with_for_update().first()
        already_connected = bool(existing and existing.github_repository_id == repository["id"])
        if existing is None:
            existing = RepositoryImport(project_id=project.id if project else None)
            db.session.add(existing)
        elif project is not None and existing.project_id is None:
            existing.project_id = project.id
        existing.connected_by_user_id = actor.id
        existing.github_owner = repository["owner"]
        existing.repository_name = repository["name"]
        existing.github_repository_id = repository["id"]
        existing.repository_url = repository["html_url"]
        existing.description = repository["description"]
        existing.selected_branch = repository["default_branch"]
        existing.default_branch = repository["default_branch"]
        existing.latest_commit_sha = repository["latest_commit_sha"]
        existing.visibility = repository["visibility"]
        existing.import_status = "connected"
        existing.error_message = None
        if project:
            project.repository_url = repository["html_url"]
        db.session.commit()
        processing = None
        processing_error = None
        try:
            processing = create_or_resume_processing(
                current_app._get_current_object(), existing, actor.id)
        except ValueError as error:
            db.session.rollback()
            processing_error = str(error)
            current_app.logger.warning(
                "GitHub repository connected but processing could not start repository_id=%s reason=%s",
                existing.id, processing_error,
            )
        except SQLAlchemyError as error:
            db.session.rollback()
            processing_error = "Repository metadata was saved, but repository processing could not be started."
            current_app.logger.exception(
                "GitHub repository connected but processing run could not be created repository_id=%s",
                existing.id,
            )
        current_app.logger.info(
            "GitHub repository metadata saved app_user_id=%s project_id=%s repository=%s/%s",
            actor.id, project.id if project else None, repository["owner"], repository["name"],
        )
        project_message = f" to {project.name}" if project else " to your account"
        message = (
            f"{repository['owner']}/{repository['name']} is already connected{project_message}. Metadata refreshed."
            if already_connected
            else f"{repository['owner']}/{repository['name']} validated and connected{project_message}."
        )
        result = {"status": "success", "repository": repository, "repository_metadata": existing.to_summary(), "message": message}
        if processing is not None:
            result["processing"] = processing.to_dict()
        if processing_error:
            result["processing_error"] = processing_error
        if project:
            result["project"] = {"id": project.id, "name": project.name, "repository_url": project.repository_url}
        return jsonify(result), 200
    except GitHubServiceError as error:
        return _github_error(error)
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("GitHub repository association database operation failed: %s", type(error).__name__)
        return jsonify(status="error", message="The repository metadata could not be saved right now."), 503


@github_blueprint.get("/repositories/metadata")
@jwt_required()
def list_connected_repository_metadata():
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repositories = RepositoryImport.query.filter_by(connected_by_user_id=actor.id).order_by(RepositoryImport.updated_at.desc()).all()
    return jsonify(status="success", repositories=[repository.to_summary() for repository in repositories]), 200


def _repository_for_actor(repository_id, actor, *, require_admin=False, admin_message="ingest repository files"):
    repository = db.session.get(RepositoryImport, repository_id)
    if not repository:
        return None, (jsonify(status="error", message="Repository not found."), 404)
    if repository.project_id is None:
        if repository.connected_by_user_id != actor.id:
            return None, (jsonify(status="error", message="Repository not found."), 404)
        return repository, None
    membership = ProjectMember.query.filter_by(project_id=repository.project_id, user_id=actor.id).first()
    if not membership:
        return None, (jsonify(status="error", message="Repository not found."), 404)
    if require_admin and membership.role != "admin":
        return None, (jsonify(status="error", message=f"Project administrator permission is required to {admin_message}."), 403)
    return repository, None


@github_blueprint.post("/repositories/<int:repository_id>/ingest")
@jwt_required()
def ingest_repository(repository_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, error = _repository_for_actor(repository_id, actor, require_admin=True, admin_message="ingest repository files")
    if error:
        return error
    connection, error = _connection_for(actor)
    if error:
        return error
    body = request.get_json(silent=True)
    if body is None:
        body = {}
    if not isinstance(body, dict):
        return jsonify(status="error", message="A JSON object is required."), 400
    branch_name = body.get("branch_name", repository.selected_branch or repository.default_branch)
    if not isinstance(branch_name, str) or not branch_name.strip() or len(branch_name.strip()) > 512:
        return jsonify(status="error", message="Enter a valid branch name."), 400
    if repository.ingestion_status in ACTIVE_INGESTION_STATES:
        return jsonify(status="success", message="Repository ingestion is already running.", ingestion=repository_ingestion_snapshot(repository.id)), 202
    try:
        repository.selected_branch = branch_name.strip()
        repository.ingestion_status = "preparing"
        repository.ingestion_stage = "preparing_repository"
        repository.ingestion_progress = 0
        repository.error_message = None
        db.session.commit()
        start_repository_ingestion(current_app._get_current_object(), repository.id, actor.id)
        return jsonify(
            status="success",
            message="Repository ingestion started.",
            ingestion=repository_ingestion_snapshot(repository.id),
        ), 202
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not start repository ingestion repository_import_id=%s error=%s", repository_id, type(error).__name__)
        return jsonify(status="error", message="Repository ingestion could not be started."), 503


@github_blueprint.get("/repositories/<int:repository_id>/ingestion-status")
@jwt_required()
def repository_ingestion_status(repository_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, error = _repository_for_actor(repository_id, actor)
    if error:
        return error
    return jsonify(status="success", ingestion=repository_ingestion_snapshot(repository.id)), 200


@github_blueprint.get("/repositories/<int:repository_id>/files")
@jwt_required()
def list_ingested_repository_files(repository_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, error = _repository_for_actor(repository_id, actor)
    if error:
        return error
    try:
        page, per_page, error = _page_parameters()
        if error:
            return error
        search = request.args.get("search", "").strip()
        query = ImportedRepositoryFile.query.filter_by(
            repository_import_id=repository.id,
            branch_name=repository.selected_branch,
        )
        if repository.last_imported_commit_sha:
            query = query.filter_by(commit_sha=repository.last_imported_commit_sha)
        if search:
            query = query.filter(ImportedRepositoryFile.path.ilike(f"%{search[:200]}%"))
        total = query.count()
        files = query.order_by(ImportedRepositoryFile.path.asc()).offset((page - 1) * per_page).limit(per_page).all()
        return jsonify(
            status="success",
            files=[file.to_summary() for file in files],
            total=total,
            page=page,
            per_page=per_page,
            has_next=page * per_page < total,
        ), 200
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not list repository files repository_import_id=%s error=%s", repository_id, type(error).__name__)
        return jsonify(status="error", message="Repository files could not be loaded."), 503


@github_blueprint.get("/repositories/<int:repository_id>/files/<int:file_id>")
@jwt_required()
def get_ingested_repository_file(repository_id, file_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, error = _repository_for_actor(repository_id, actor)
    if error:
        return error
    file = ImportedRepositoryFile.query.filter_by(id=file_id, repository_import_id=repository.id).first()
    if not file:
        return jsonify(status="error", message="Repository file not found."), 404
    return jsonify(status="success", file=file.to_summary(include_content=True)), 200


@github_blueprint.post("/repositories/<int:repository_id>/analyze")
@jwt_required()
def analyze_repository(repository_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, error = _repository_for_actor(repository_id, actor, require_admin=True, admin_message="run repository analysis")
    if error:
        return error
    commit_sha = repository.last_imported_commit_sha
    if repository.ingestion_status != "completed" or not commit_sha:
        return jsonify(status="error", message="Ingest the repository source files successfully before starting analysis."), 409
    existing = RepositoryAnalysis.query.filter_by(repository_import_id=repository.id, commit_sha=commit_sha).first()
    if existing and existing.status in ACTIVE_ANALYSIS_STATES:
        return jsonify(status="success", message="Repository analysis is already running.", analysis=existing.to_dict()), 202
    body = request.get_json(silent=True) or {}
    force = isinstance(body, dict) and body.get("force") is True
    if existing and existing.status == "completed" and not force:
        return jsonify(status="success", message="This repository commit has already been analyzed.", analysis=existing.to_dict()), 200
    try:
        if existing is None:
            existing = RepositoryAnalysis(repository_import_id=repository.id, project_id=repository.project_id,
                commit_sha=commit_sha, branch_name=repository.selected_branch, status="queued", stage="queued")
            db.session.add(existing)
            db.session.flush()
        else:
            existing.project_id = repository.project_id
            existing.branch_name = repository.selected_branch
            existing.status, existing.stage, existing.progress = "queued", "queued", 0
        db.session.commit()
        start_repository_analysis(current_app._get_current_object(), repository.id, commit_sha, actor.id)
        return jsonify(status="success", message="Repository analysis started.", analysis=existing.to_dict()), 202
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not start repository analysis repository_id=%s error=%s", repository_id, type(error).__name__)
        return jsonify(status="error", message="Repository analysis could not be started."), 503


@github_blueprint.get("/repositories/<int:repository_id>/analysis-status")
@jwt_required()
def repository_analysis_status(repository_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, error = _repository_for_actor(repository_id, actor)
    if error:
        return error
    result = analysis_snapshot(repository.id, request.args.get("commit_sha") or repository.last_imported_commit_sha)
    return jsonify(status="success", analysis=result), 200


def _analysis_for_actor(repository_id, actor):
    repository, error = _repository_for_actor(repository_id, actor)
    if error:
        return None, None, error
    commit_sha = request.args.get("commit_sha") or repository.last_imported_commit_sha
    if not commit_sha:
        return repository, None, (jsonify(status="error", message="No ingested repository commit is available for analysis."), 409)
    analysis = RepositoryAnalysis.query.filter_by(repository_import_id=repository.id, commit_sha=commit_sha).first()
    if not analysis:
        return repository, None, (jsonify(status="error", message="This commit has not been analyzed yet."), 404)
    return repository, analysis, None


@github_blueprint.get("/repositories/<int:repository_id>/analysis")
@jwt_required()
def get_repository_analysis(repository_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, analysis, error = _analysis_for_actor(repository_id, actor)
    if error:
        return error
    type_counts = dict(db.session.query(CodeEntity.entity_type, db.func.count(CodeEntity.id))
                       .filter_by(analysis_id=analysis.id).group_by(CodeEntity.entity_type).all())
    result = analysis.to_dict()
    result.update({"entity_counts": type_counts, "total_entities": sum(type_counts.values()),
                   "total_functions": sum(type_counts.get(name, 0) for name in ("function", "method", "controller", "service")),
                   "total_classes": type_counts.get("class", 0) + type_counts.get("database_model", 0),
                   "module_count": RepositoryModule.query.filter_by(analysis_id=analysis.id).count(),
                   "api_routes": [entity.to_dict() for entity in CodeEntity.query.filter_by(analysis_id=analysis.id, entity_type="api_route").order_by(CodeEntity.file_path, CodeEntity.line_start).limit(500).all()],
                   "database_models": [entity.to_dict() for entity in CodeEntity.query.filter(CodeEntity.analysis_id == analysis.id, CodeEntity.entity_type.in_({"database_model", "database_table", "database_relationship"})).order_by(CodeEntity.file_path, CodeEntity.line_start).limit(500).all()]})
    return jsonify(status="success", analysis=result), 200


@github_blueprint.get("/repositories/<int:repository_id>/modules")
@jwt_required()
def list_repository_modules(repository_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, analysis, error = _analysis_for_actor(repository_id, actor)
    if error:
        return error
    modules = RepositoryModule.query.filter_by(analysis_id=analysis.id).order_by(RepositoryModule.module_key.asc()).all()
    return jsonify(status="success", commit_sha=analysis.commit_sha, modules=[module.to_dict() for module in modules]), 200


@github_blueprint.get("/repositories/<int:repository_id>/entities")
@jwt_required()
def list_repository_entities(repository_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    repository, analysis, error = _analysis_for_actor(repository_id, actor)
    if error:
        return error
    try:
        page, per_page, error = _page_parameters()
        if error:
            return error
        query = CodeEntity.query.filter_by(analysis_id=analysis.id)
        for parameter, column in (("entity_type", CodeEntity.entity_type), ("file_path", CodeEntity.file_path)):
            value = request.args.get(parameter)
            if value:
                query = query.filter(column == value[:2048])
        if request.args.get("module_id", "").isdigit():
            query = query.filter_by(module_id=int(request.args["module_id"]))
        total = query.count()
        entities = query.order_by(CodeEntity.file_path.asc(), CodeEntity.line_start.asc(), CodeEntity.id.asc()).offset((page - 1) * per_page).limit(per_page).all()
        return jsonify(status="success", commit_sha=analysis.commit_sha, entities=[entity.to_dict() for entity in entities],
            total=total, page=page, per_page=per_page, has_next=page * per_page < total), 200
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not list repository entities repository_id=%s error=%s", repository_id, type(error).__name__)
        return jsonify(status="error", message="Repository entities could not be loaded."), 503


@github_blueprint.post("/repositories/import")
@jwt_required()
def import_github_repository_disabled():
    return jsonify(
        status="error",
        message="Repository source downloads are disabled. Use /api/github/repositories/associate to connect a repository URL to a project.",
    ), 410


@github_blueprint.delete("/disconnect")
@jwt_required()
def disconnect_github():
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    try:
        connection = GitHubConnection.query.filter_by(user_id=actor.id).first()
        if connection:
            db.session.delete(connection)
        GitHubOAuthState.query.filter_by(user_id=actor.id).delete(synchronize_session=False)
        db.session.commit()
        return jsonify(status="success", message="GitHub account disconnected. Saved repository metadata was kept."), 200
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not disconnect GitHub account: %s", type(error).__name__)
        return jsonify(status="error", message="GitHub could not be disconnected right now."), 503
