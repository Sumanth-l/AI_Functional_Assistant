from flask import Blueprint

from .health import health_blueprint
from .auth_routes import auth_blueprint
from .project_routes import projects_blueprint
from .github_routes import github_blueprint

api_blueprint = Blueprint("api", __name__)
api_blueprint.register_blueprint(health_blueprint)
api_blueprint.register_blueprint(auth_blueprint, url_prefix="/auth")
api_blueprint.register_blueprint(projects_blueprint, url_prefix="/projects")
api_blueprint.register_blueprint(github_blueprint, url_prefix="/github")
