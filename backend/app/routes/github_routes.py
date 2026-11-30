from datetime import timedelta
from urllib.parse import urlencode

from flask import Blueprint, current_app, jsonify, redirect, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import GitHubConnection, GitHubOAuthState, Project, ProjectMember, RepositoryImport, User
from ..services.github_service import (
    GitHubClient,
    GitHubConfigurationError,
    GitHubServiceError,
    apply_repository_import,
    consume_oauth_state,
    create_oauth_state,
    exchange_oauth_code,
    extract_text_files,
    github_oauth_is_configured,
    make_authorization_url,
    save_connection,
)

github_blueprint = Blueprint("github", __name__)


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


@github_blueprint.post("/repositories/import")
@jwt_required()
def import_github_repository():
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(status="error", message="A JSON request body is required."), 400
    owner = body.get("owner")
    name = body.get("repository")
    branch_name = body.get("branch")
    project_id = body.get("project_id")
    if not isinstance(owner, str) or not owner.strip() or not isinstance(name, str) or not name.strip():
        return jsonify(status="error", message="Repository owner and name are required."), 400
    if not isinstance(branch_name, str) or not branch_name.strip() or len(branch_name) > 512:
        return jsonify(status="error", message="A valid branch name is required."), 400
    if isinstance(project_id, bool) or not isinstance(project_id, int) or project_id < 1:
        return jsonify(status="error", message="A valid internal project_id is required."), 400

    try:
        membership = ProjectMember.query.filter_by(project_id=project_id, user_id=actor.id).first()
        if not membership:
            return jsonify(status="error", message="Project not found or not accessible."), 404
        if membership.role != "admin":
            return jsonify(status="error", message="Project administrator permission is required to import a repository."), 403
        connection = GitHubConnection.query.filter_by(user_id=actor.id, status="connected").first()
        if not connection:
            return jsonify(status="error", message="Connect or renew your GitHub account before importing."), 409
        project = db.session.get(Project, project_id)
        client = GitHubClient(connection)
        repository = client.repository(owner.strip(), name.strip())
        if not repository.get("id") or not repository.get("default_branch"):
            return jsonify(status="error", message="GitHub returned incomplete repository metadata."), 502
        if repository.get("size", 0) > current_app.config["GITHUB_MAX_REPOSITORY_SIZE_KB"]:
            return jsonify(status="error", message="Repository exceeds the configured size limit."), 413
        selected_branch = client.branch(owner.strip(), name.strip(), branch_name.strip())

        imported = project.repository_import
        if imported is None:
            imported = RepositoryImport(
                project_id=project.id,
                github_owner=repository["owner"],
                repository_name=repository["name"],
                github_repository_id=repository["id"],
                repository_url=repository["html_url"],
                selected_branch=selected_branch["name"],
                default_branch=repository["default_branch"],
                visibility=repository["visibility"],
                import_status="processing",
            )
            db.session.add(imported)
        else:
            imported.github_owner = repository["owner"]
            imported.repository_name = repository["name"]
            imported.github_repository_id = repository["id"]
            imported.repository_url = repository["html_url"]
            imported.selected_branch = selected_branch["name"]
            imported.default_branch = repository["default_branch"]
            imported.visibility = repository["visibility"]
            imported.import_status = "processing"
            imported.error_message = None
        db.session.commit()

        archive_bytes = client.download_archive(owner.strip(), name.strip(), selected_branch["name"])
        source_files, total_bytes = extract_text_files(archive_bytes)
        imported = apply_repository_import(project, repository, selected_branch["name"], selected_branch["commit_sha"], source_files, total_bytes)
        return jsonify(status="success", repository_import=imported.to_summary()), 200
    except GitHubServiceError as error:
        db.session.rollback()
        imported = RepositoryImport.query.filter_by(project_id=project_id).first()
        if imported:
            imported.import_status = "failed"
            imported.error_message = error.message[:500]
            db.session.commit()
        return _github_error(error)
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("GitHub import database operation failed: %s", type(error).__name__)
        return jsonify(status="error", message="Repository import storage is temporarily unavailable."), 503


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
        return jsonify(status="success", message="GitHub account disconnected. Existing project imports were kept."), 200
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Could not disconnect GitHub account: %s", type(error).__name__)
        return jsonify(status="error", message="GitHub could not be disconnected right now."), 503
