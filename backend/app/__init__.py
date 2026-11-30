import secrets

from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException
from flask_cors import CORS
from sqlalchemy.exc import SQLAlchemyError

from .config import Config
from .extensions import db, jwt, migrate
from .models import TokenBlocklist, User
from .routes import api_blueprint


def create_app(config_object=Config):
    app = Flask(__name__)
    app.config.from_object(config_object)
    # Ephemeral local-only values let a fresh clone start without committing secrets.
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = secrets.token_hex(32)
    if not app.config.get("JWT_SECRET_KEY"):
        app.config["JWT_SECRET_KEY"] = app.config["SECRET_KEY"]

    CORS(app, resources={r"/api/*": {"origins": app.config["FRONTEND_ORIGIN"], "allow_headers": ["Authorization", "Content-Type"]}})
    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)

    @jwt.token_in_blocklist_loader
    def is_token_revoked(_jwt_header, jwt_payload):
        return db.session.query(TokenBlocklist.id).filter_by(jti=jwt_payload["jti"]).scalar() is not None

    @jwt.unauthorized_loader
    def missing_token(_reason):
        return jsonify(status="error", message="Authentication is required."), 401

    @jwt.invalid_token_loader
    def invalid_token(_reason):
        return jsonify(status="error", message="The access token is invalid."), 401

    @jwt.expired_token_loader
    def expired_token(_jwt_header, _jwt_payload):
        return jsonify(status="error", message="The access token has expired."), 401

    @jwt.revoked_token_loader
    def revoked_token(_jwt_header, _jwt_payload):
        return jsonify(status="error", message="The access token has been revoked."), 401

    @jwt.token_verification_failed_loader
    def token_verification_failed(_jwt_header, _jwt_payload):
        return jsonify(status="error", message="The access token could not be verified."), 401

    app.register_blueprint(api_blueprint, url_prefix="/api")

    @app.errorhandler(404)
    def not_found(_error):
        return jsonify(status="error", message="The requested resource was not found."), 404

    @app.errorhandler(405)
    def method_not_allowed(_error):
        return jsonify(status="error", message="This method is not allowed for the requested resource."), 405

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        return jsonify(status="error", message=error.description), error.code

    @app.errorhandler(SQLAlchemyError)
    def handle_database_error(error):
        db.session.rollback()
        app.logger.error("Database operation failed: %s", type(error).__name__)
        return jsonify(status="error", message="The database service is temporarily unavailable."), 503

    @app.errorhandler(Exception)
    def handle_unexpected_error(error):
        app.logger.exception("Unhandled request error: %s", error)
        return jsonify(status="error", message="An unexpected server error occurred."), 500

    return app
