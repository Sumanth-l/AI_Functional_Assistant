from flask import Blueprint

from .health import health_blueprint

api_blueprint = Blueprint("api", __name__)
api_blueprint.register_blueprint(health_blueprint)
