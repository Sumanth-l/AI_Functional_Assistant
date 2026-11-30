from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import create_access_token, get_jwt, get_jwt_identity, jwt_required
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..extensions import db
from ..models import TokenBlocklist, User
from ..services.auth_service import normalize_email, validate_registration

auth_blueprint = Blueprint("auth", __name__)


def _json_body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _database_error(error):
    db.session.rollback()
    current_app.logger.error("Authentication database operation failed: %s", type(error).__name__)
    return jsonify(status="error", message="The authentication service is temporarily unavailable."), 503


@auth_blueprint.post("/register")
def register():
    body = _json_body()
    if body is None:
        return jsonify(status="error", message="A JSON request body is required."), 400

    full_name = body.get("full_name")
    email = body.get("email")
    password = body.get("password")
    errors = validate_registration(full_name, email, password)
    if errors:
        return jsonify(status="error", message="Please correct the highlighted fields.", errors=errors), 400

    normalized_email = normalize_email(email)
    try:
        if User.query.filter_by(email=normalized_email).first() is not None:
            return jsonify(status="error", message="An account with this email already exists."), 409

        user = User(full_name=full_name.strip(), email=normalized_email)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        return jsonify(status="success", message="Account created successfully.", user=user.to_public_dict()), 201
    except IntegrityError:
        db.session.rollback()
        return jsonify(status="error", message="An account with this email already exists."), 409
    except SQLAlchemyError as error:
        return _database_error(error)


@auth_blueprint.post("/login")
def login():
    body = _json_body()
    if body is None or not isinstance(body.get("email"), str) or not isinstance(body.get("password"), str):
        return jsonify(status="error", message="Email and password are required."), 400

    email = body["email"].strip()
    password = body["password"]
    if not email or not password:
        return jsonify(status="error", message="Email and password are required."), 400

    try:
        user = User.query.filter_by(email=normalize_email(email)).first()
        if user is None or not user.is_active or not user.check_password(password):
            return jsonify(status="error", message="Invalid email or password."), 401

        access_token = create_access_token(identity=str(user.id))
        return jsonify(status="success", access_token=access_token, user=user.to_public_dict()), 200
    except SQLAlchemyError as error:
        return _database_error(error)


@auth_blueprint.get("/me")
@jwt_required()
def current_user():
    try:
        user_id = int(get_jwt_identity())
        user = db.session.get(User, user_id)
        if user is None or not user.is_active:
            return jsonify(status="error", code="account_unavailable", message="The authenticated user is no longer available."), 401
        return jsonify(status="success", user=user.to_public_dict()), 200
    except (TypeError, ValueError):
        return jsonify(status="error", code="invalid_access_token", message="The access token is invalid."), 401
    except SQLAlchemyError as error:
        return _database_error(error)


@auth_blueprint.post("/logout")
@jwt_required()
def logout():
    try:
        db.session.add(TokenBlocklist(jti=get_jwt()["jti"]))
        db.session.commit()
        return jsonify(status="success", message="You have been logged out."), 200
    except IntegrityError:
        db.session.rollback()
        return jsonify(status="success", message="You have been logged out."), 200
    except SQLAlchemyError as error:
        return _database_error(error)
