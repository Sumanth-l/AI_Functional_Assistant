from flask import Blueprint

from .health import health_blueprint
from .auth_routes import auth_blueprint
from .project_routes import projects_blueprint
from .github_routes import github_blueprint
from .functional_routes import functional_blueprint
from .knowledge_routes import knowledge_blueprint
from .processing_routes import processing_blueprint
from .documentation_routes import documentation_blueprint

api_blueprint = Blueprint("api", __name__)
api_blueprint.register_blueprint(health_blueprint)
api_blueprint.register_blueprint(auth_blueprint, url_prefix="/auth")
api_blueprint.register_blueprint(projects_blueprint, url_prefix="/projects")
api_blueprint.register_blueprint(github_blueprint, url_prefix="/github")
api_blueprint.register_blueprint(functional_blueprint, url_prefix="/repositories")
api_blueprint.register_blueprint(knowledge_blueprint, url_prefix="/repositories")
api_blueprint.register_blueprint(processing_blueprint, url_prefix="/repositories")
api_blueprint.register_blueprint(documentation_blueprint, url_prefix="/repositories")
