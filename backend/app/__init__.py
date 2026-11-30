import secrets

from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException
from flask_cors import CORS

from .config import Config
from .extensions import db, jwt, migrate
from .routes import api_blueprint


def create_app(config_object=Config):
    app = Flask(__name__)
    app.config.from_object(config_object)
    # Ephemeral local-only values let a fresh clone start without committing secrets.
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = secrets.token_hex(32)
    if not app.config.get("JWT_SECRET_KEY"):
        app.config["JWT_SECRET_KEY"] = app.config["SECRET_KEY"]

    CORS(app, resources={r"/api/*": {"origins": app.config["FRONTEND_ORIGIN"]}})
    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)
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

    @app.errorhandler(Exception)
    def handle_unexpected_error(error):
        app.logger.exception("Unhandled request error: %s", error)
        return jsonify(status="error", message="An unexpected server error occurred."), 500

    return app
