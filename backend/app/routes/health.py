from flask import Blueprint, jsonify

health_blueprint = Blueprint("health", __name__)


@health_blueprint.get("/health")
def health():
    return jsonify(status="success", message="Flask API is working!")


@health_blueprint.get("/info")
def info():
    return jsonify(
        status="success",
        application_name="AI Functional Application Assistant",
        backend_framework="Flask",
        api_version="1.0.0",
        server_status="Operational",
    )
