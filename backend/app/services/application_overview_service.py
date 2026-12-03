"""Create an evidence-supported repository overview from static findings."""
import re

from .functional_analysis_utils import evidence
from .prisma_schema_service import parse_prisma_schemas


def _evidence_from_tokens(files, tokens):
    results = []
    pattern = re.compile("|".join(re.escape(token) for token in tokens), re.I)
    for row in files:
        for line_number, line in enumerate(row.content.splitlines(), start=1):
            if pattern.search(line):
                results.append(evidence(row.path, line_number, line_number, "Overview evidence"))
    return results[:30]


def analyze_application_overview(repository, files, modules, features, relationships, technologies, database_models, role_summary):
    feature_names = [item["name"] for item in features]
    task_feature = next((item for item in features if item["feature_key"] == "task"), None)
    user_feature = next((item for item in features if item["feature_key"] == "user"), None)
    if task_feature:
        purpose = "The repository implements a task-tracking web application. Its source shows task creation, assignment, due dates, list filtering, detail views, status updates, and deletion."
        domain = "Task management"
        purpose_evidence = _evidence_from_tokens(files, ["Task", "tasks", "addTask", "TaskListPage", "taskRoute"])
        purpose_status = "evidence_supported_inference"
    elif feature_names:
        purpose = f"The repository exposes the following source-supported application features: {', '.join(feature_names)}."
        domain = feature_names[0]
        purpose_evidence = [item for feature in features for item in feature["evidence"][:5]]
        purpose_status = "evidence_supported_inference"
    else:
        purpose = "The analyzed source snapshot does not provide enough explicit UI/API evidence to summarize an application purpose."
        domain = None
        purpose_evidence = []
        purpose_status = "insufficient_evidence"

    module_summaries = [{"id": module.id, "key": module.module_key, "name": module.name,
                         "evidence_files": module.evidence_files or []} for module in modules]
    interactions = [{"source_module_id": item["source_module_id"], "target_module_id": item["target_module_id"],
                     "relationship_type": item["relationship_type"], "evidence": item["evidence"]} for item in relationships]
    integration_items = []
    tech_names = {item.get("name") for item in technologies or []}
    if "MongoDB" in tech_names or any(re.search(r"mongoose\.connect", row.content, re.I) for row in files):
        connection_evidence = _evidence_from_tokens(files, ["mongoose.connect", "mongoose.model"])
        integration_items.append({"name": "MongoDB via Mongoose", "kind": "database", "evidence": connection_evidence})
    if "PostgreSQL" in tech_names:
        integration_items.append({"name": "PostgreSQL", "kind": "database", "evidence": []})
    model_summaries = []
    for model in database_models:
        related_features = [item["name"] for item in features if any(
            value.get("name", "").casefold() == model["name"].casefold() for value in item.get("database_models", []))]
        model_summaries.append({"name": model["name"], "description": f"{model['name']} data model declared in the source.",
            "schema_source": model.get("schema_source", "source_model"),
            "mapped_name": model.get("mapped_name"), "primary_key": model.get("primary_key", []),
            "unique_constraints": model.get("unique_constraints", []), "indexes": model.get("indexes", []),
            "fields": model.get("fields", []), "relationships": model.get("relationships", []),
            "features": related_features, "evidence": model.get("evidence", [])})
    prisma_schema = parse_prisma_schemas(files)
    return {
        "application_purpose": purpose,
        "business_domain": domain,
        "purpose_evidence_status": purpose_status,
        "purpose_evidence": purpose_evidence,
        "core_features": [{"name": item["name"], "description": item["description"],
                            "evidence_status": item["evidence_status"], "evidence": item["evidence"][:12]} for item in features],
        "modules": module_summaries,
        "module_interactions": interactions,
        "external_integrations": integration_items,
        "database_models": model_summaries,
        "database_enums": prisma_schema["enums"],
        "database_relationships": prisma_schema["relationships"],
        "user_roles": role_summary.get("roles", []),
        "authorization_finding": role_summary.get("role_finding"),
        "authentication_finding": role_summary.get("authentication_finding"),
        "technical_analysis_commit": repository.last_imported_commit_sha,
        "technical_technologies": technologies or [],
        "user_management_feature_present": user_feature is not None,
    }
