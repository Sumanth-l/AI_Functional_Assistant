from urllib.parse import urlsplit

from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..extensions import db
from ..models import Project, ProjectMember, User
from ..services.auth_service import EMAIL_PATTERN, normalize_email

projects_blueprint = Blueprint("projects", __name__)
PROJECT_FIELDS = {"name", "description", "repository_url"}
VALID_ROLES = {"admin", "member"}


def _body():
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else None


def _actor():
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return None
    user = db.session.get(User, user_id)
    return user if user and user.is_active else None


def _project_access(project_id, user_id):
    membership = ProjectMember.query.filter_by(project_id=project_id, user_id=user_id).first()
    return (membership.project, membership) if membership else (None, None)


def _project_response(project, membership):
    return project.to_public_dict(user_role=membership.role)


def _invalid_project_fields(body, *, partial=False):
    errors = {}
    if not body:
        errors["body"] = "A JSON request body with project details is required."
        return errors
    extra = set(body) - PROJECT_FIELDS
    if extra:
        errors["fields"] = "Only name, description, and repository_url can be changed."
    if not partial or "name" in body:
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            errors["name"] = "Project name is required."
        elif len(name.strip()) > 160:
            errors["name"] = "Project name must be 160 characters or fewer."
    if "description" in body:
        description = body.get("description")
        if not isinstance(description, str):
            errors["description"] = "Description must be text."
        elif len(description) > 10000:
            errors["description"] = "Description must be 10,000 characters or fewer."
    if "repository_url" in body:
        repository_url = body.get("repository_url")
        if repository_url not in (None, ""):
            if not isinstance(repository_url, str) or len(repository_url.strip()) > 2048:
                errors["repository_url"] = "Repository URL must be 2,048 characters or fewer."
            else:
                try:
                    parsed = urlsplit(repository_url.strip())
                    valid_url = parsed.scheme in {"http", "https"} and bool(parsed.hostname) and not parsed.username and not parsed.password
                    if parsed.port is not None and not 1 <= parsed.port <= 65535:
                        valid_url = False
                except ValueError:
                    valid_url = False
                if not valid_url:
                    errors["repository_url"] = "Enter a valid HTTP or HTTPS repository URL without embedded credentials."
    if partial and not (set(body) & PROJECT_FIELDS):
        errors["fields"] = "At least one project field must be provided."
    return errors


def _database_error(error):
    db.session.rollback()
    current_app.logger.error("Project database operation failed: %s", type(error).__name__)
    return jsonify(status="error", message="The project service is temporarily unavailable."), 503


@projects_blueprint.post("")
@jwt_required()
def create_project():
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    body = _body()
    errors = _invalid_project_fields(body)
    if errors:
        return jsonify(status="error", message="Please correct the project details.", errors=errors), 400
    try:
        project = Project(
            name=body["name"].strip(),
            description=body.get("description", "").strip(),
            repository_url=(body.get("repository_url") or "").strip() or None,
            created_by=actor.id,
        )
        db.session.add(project)
        db.session.flush()
        membership = ProjectMember(project_id=project.id, user_id=actor.id, role="admin")
        db.session.add(membership)
        db.session.commit()
        return jsonify(status="success", project=_project_response(project, membership)), 201
    except SQLAlchemyError as error:
        return _database_error(error)


@projects_blueprint.get("")
@jwt_required()
def list_projects():
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    try:
        rows = (
            db.session.query(Project, ProjectMember)
            .join(ProjectMember, ProjectMember.project_id == Project.id)
            .filter(ProjectMember.user_id == actor.id)
            .order_by(Project.updated_at.desc(), Project.id.desc())
            .all()
        )
        counts = dict(
            db.session.query(ProjectMember.project_id, func.count(ProjectMember.id))
            .group_by(ProjectMember.project_id)
            .all()
        )
        return jsonify(
            status="success",
            projects=[project.to_public_dict(user_role=membership.role, member_count=counts.get(project.id, 0)) for project, membership in rows],
        ), 200
    except SQLAlchemyError as error:
        return _database_error(error)


@projects_blueprint.get("/<int:project_id>")
@jwt_required()
def get_project(project_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    try:
        project, membership = _project_access(project_id, actor.id)
        if not project:
            return jsonify(status="error", message="Project not found."), 404
        return jsonify(status="success", project=_project_response(project, membership)), 200
    except SQLAlchemyError as error:
        return _database_error(error)


@projects_blueprint.put("/<int:project_id>")
@jwt_required()
def update_project(project_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    try:
        project, membership = _project_access(project_id, actor.id)
        if not project:
            return jsonify(status="error", message="Project not found."), 404
        if membership.role != "admin":
            return jsonify(status="error", message="Project administrator permission is required."), 403
        body = _body()
        errors = _invalid_project_fields(body, partial=True)
        if errors:
            return jsonify(status="error", message="Please correct the project details.", errors=errors), 400
        if "name" in body:
            project.name = body["name"].strip()
        if "description" in body:
            project.description = body["description"].strip()
        if "repository_url" in body:
            project.repository_url = (body["repository_url"] or "").strip() or None
        db.session.commit()
        return jsonify(status="success", project=_project_response(project, membership)), 200
    except SQLAlchemyError as error:
        return _database_error(error)


@projects_blueprint.delete("/<int:project_id>")
@jwt_required()
def delete_project(project_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    try:
        project, membership = _project_access(project_id, actor.id)
        if not project:
            return jsonify(status="error", message="Project not found."), 404
        if membership.role != "admin":
            return jsonify(status="error", message="Project administrator permission is required."), 403
        ProjectMember.query.filter_by(project_id=project.id).delete(synchronize_session=False)
        db.session.delete(project)
        db.session.commit()
        return jsonify(status="success", message="Project deleted successfully."), 200
    except SQLAlchemyError as error:
        return _database_error(error)


@projects_blueprint.post("/<int:project_id>/members")
@jwt_required()
def add_project_member(project_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    try:
        project, membership = _project_access(project_id, actor.id)
        if not project:
            return jsonify(status="error", message="Project not found."), 404
        if membership.role != "admin":
            return jsonify(status="error", message="Project administrator permission is required."), 403
        body = _body()
        if not body or not isinstance(body.get("email"), str) or not body["email"].strip():
            return jsonify(status="error", message="A member email is required."), 400
        if not EMAIL_PATTERN.fullmatch(body["email"].strip()):
            return jsonify(status="error", message="Enter a valid email address."), 400
        role = body.get("role", "member")
        if not isinstance(role, str) or role not in VALID_ROLES:
            return jsonify(status="error", message="Role must be admin or member."), 400
        user = User.query.filter_by(email=normalize_email(body["email"])).first()
        if not user or not user.is_active:
            return jsonify(status="error", message="No active user was found with that email."), 404
        if ProjectMember.query.filter_by(project_id=project.id, user_id=user.id).first():
            return jsonify(status="error", message="This user is already assigned to the project."), 409
        project_member = ProjectMember(project_id=project.id, user_id=user.id, role=role)
        db.session.add(project_member)
        db.session.commit()
        return jsonify(status="success", member=project_member.to_public_dict()), 201
    except IntegrityError:
        db.session.rollback()
        return jsonify(status="error", message="This user is already assigned to the project."), 409
    except SQLAlchemyError as error:
        return _database_error(error)


@projects_blueprint.get("/<int:project_id>/members")
@jwt_required()
def list_project_members(project_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    try:
        project, _membership = _project_access(project_id, actor.id)
        if not project:
            return jsonify(status="error", message="Project not found."), 404
        members = (
            ProjectMember.query.filter_by(project_id=project.id)
            .join(User)
            .order_by(ProjectMember.assigned_at.asc(), User.full_name.asc())
            .all()
        )
        return jsonify(status="success", members=[member.to_public_dict() for member in members]), 200
    except SQLAlchemyError as error:
        return _database_error(error)


@projects_blueprint.delete("/<int:project_id>/members/<int:user_id>")
@jwt_required()
def remove_project_member(project_id, user_id):
    actor = _actor()
    if not actor:
        return jsonify(status="error", message="The authenticated user is no longer available."), 401
    try:
        project, membership = _project_access(project_id, actor.id)
        if not project:
            return jsonify(status="error", message="Project not found."), 404
        if membership.role != "admin":
            return jsonify(status="error", message="Project administrator permission is required."), 403
        target = ProjectMember.query.filter_by(project_id=project.id, user_id=user_id).first()
        if not target:
            return jsonify(status="error", message="Project member not found."), 404
        if target.role == "admin" and ProjectMember.query.filter_by(project_id=project.id, role="admin").count() <= 1:
            return jsonify(status="error", message="A project must keep at least one administrator."), 409
        db.session.delete(target)
        db.session.commit()
        return jsonify(status="success", message="Project member removed."), 200
    except SQLAlchemyError as error:
        return _database_error(error)
