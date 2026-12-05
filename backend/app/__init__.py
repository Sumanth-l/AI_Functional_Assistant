import secrets
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask, jsonify, request
from flask.logging import default_handler
from werkzeug.exceptions import HTTPException
from flask_cors import CORS
from sqlalchemy.exc import SQLAlchemyError

from .config import Config
from .extensions import db, jwt, migrate
from .models import TokenBlocklist, User
from .routes import api_blueprint


class RedactGitHubOAuthQueryFilter(logging.Filter):
    """Keep one-time OAuth codes and state values out of Werkzeug access logs."""

    def filter(self, record):
        if isinstance(record.args, tuple):
            safe_args = list(record.args)
            for index, value in enumerate(safe_args):
                if isinstance(value, str) and "/api/github/callback?" in value:
                    request_line = value
                    method, _, rest = request_line.partition(" ")
                    path, separator, protocol = rest.partition(" ")
                    path = path.split("?", 1)[0]
                    safe_args[index] = f"{method} {path}{separator}{protocol}"
            record.args = tuple(safe_args)
        return True


def create_app(config_object=Config):
    app = Flask(__name__)
    app.config.from_object(config_object)
    log_directory = Path(app.root_path).parent / "logs"
    log_directory.mkdir(parents=True, exist_ok=True)
    log_path = log_directory / "app.log"
    handler = next(
        (item for item in app.logger.handlers if getattr(item, "ai_assistant_log_path", None) == str(log_path)),
        None,
    )
    if handler is None:
        handler = RotatingFileHandler(log_path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        handler.ai_assistant_log_path = str(log_path)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        app.logger.addHandler(handler)
    # Flask can install a WSGI error-stream handler before this factory runs.
    # That stream is useful in a WSGI server but may not be the PowerShell
    # terminal that launched `python run.py`; bind an explicit live stdout.
    if default_handler in app.logger.handlers:
        app.logger.removeHandler(default_handler)
    console_handler = next((item for item in app.logger.handlers
        if getattr(item, "ai_assistant_console", False)
        and isinstance(item, logging.StreamHandler)
        and not isinstance(item, logging.FileHandler)
        and item.stream is sys.stdout), None)
    if console_handler is None:
        for old_handler in list(app.logger.handlers):
            if getattr(old_handler, "ai_assistant_console", False):
                app.logger.removeHandler(old_handler)
                old_handler.close()
        console_handler = logging.StreamHandler(sys.stdout)
        app.logger.addHandler(console_handler)
    console_handler.ai_assistant_console = True
    console_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    app.logger.setLevel(logging.INFO)

    werkzeug_logger = logging.getLogger("werkzeug")
    if not any(isinstance(item, RedactGitHubOAuthQueryFilter) for item in werkzeug_logger.filters):
        werkzeug_logger.addFilter(RedactGitHubOAuthQueryFilter())
    if not any(getattr(item, "ai_assistant_log_path", None) == str(log_path) for item in werkzeug_logger.handlers):
        werkzeug_logger.addHandler(handler)
    for old_handler in list(werkzeug_logger.handlers):
        if getattr(old_handler, "ai_assistant_console", False) and old_handler is not console_handler:
            werkzeug_logger.removeHandler(old_handler)
    if not any(getattr(item, "ai_assistant_console", False) and item.stream is sys.stdout
            for item in werkzeug_logger.handlers):
        werkzeug_logger.addHandler(console_handler)
    werkzeug_logger.setLevel(logging.INFO)
    # Ephemeral local-only values let a fresh clone start without committing secrets.
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = secrets.token_hex(32)
    if not app.config.get("JWT_SECRET_KEY"):
        app.config["JWT_SECRET_KEY"] = app.config["SECRET_KEY"]

    CORS(app, resources={r"/api/*": {"origins": app.config["FRONTEND_ORIGIN"],
        "allow_headers": ["Authorization", "Content-Type"], "max_age": 600}})
    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)

    @jwt.token_in_blocklist_loader
    def is_token_revoked(_jwt_header, jwt_payload):
        return db.session.query(TokenBlocklist.id).filter_by(jti=jwt_payload["jti"]).scalar() is not None

    @jwt.unauthorized_loader
    def missing_token(_reason):
        return jsonify(status="error", code="auth_required", message="Authentication is required."), 401

    @jwt.invalid_token_loader
    def invalid_token(_reason):
        return jsonify(status="error", code="invalid_access_token", message="The access token is invalid."), 401

    @jwt.expired_token_loader
    def expired_token(_jwt_header, _jwt_payload):
        return jsonify(status="error", code="access_token_expired", message="The access token has expired."), 401

    @jwt.revoked_token_loader
    def revoked_token(_jwt_header, _jwt_payload):
        return jsonify(status="error", code="access_token_revoked", message="The access token has been revoked."), 401

    @jwt.token_verification_failed_loader
    def token_verification_failed(_jwt_header, _jwt_payload):
        return jsonify(status="error", code="invalid_access_token", message="The access token could not be verified."), 401

    app.register_blueprint(api_blueprint, url_prefix="/api")

    @app.after_request
    def log_http_response(response):
        # Log only the path; OAuth callback query parameters contain one-time credentials.
        app.logger.info("HTTP %s %s status=%s", request.method, request.path, response.status_code)
        return response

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

    app.logger.info("Flask application initialized; console logging is enabled.")
    return app
