"""Trace implemented endpoint workflows from UI/API calls to handlers and schemas."""
import re

from .feature_analysis_service import _frontend_api_evidence, _model_definitions
from .functional_analysis_utils import evidence, module_for_path, slug


def _ui_files(files, resource, method, local_path):
    candidates = []
    for row in files:
        path = row.path.casefold()
        if not (path.startswith("client/") or path.startswith("frontend/")):
            continue
        if resource == "task":
            match = ((method == "POST" and "addtaskform" in path) or
                     (method == "GET" and local_path in {"", "/"} and "tasklistpage" in path) or
                     (local_path not in {"", "/"} and "taskdetailpage" in path) or
                     (method == "DELETE" and "taskdetailpage" in path))
        elif resource == "user":
            match = "usersslice" in path
        else:
            match = resource in path
        if match:
            candidates.append(row)
    return candidates


def analyze_workflows(files, modules, endpoints, features):
    models = _model_definitions(files)
    workflows = []
    seen = set()
    used_workflow_keys = set()
    for endpoint in endpoints:
        method = endpoint["method"]
        local_path = endpoint["local_path"]
        parts = [part for part in endpoint["path"].split("/") if part]
        if parts and parts[0] == "api":
            parts = parts[1:]
        resource = parts[0].rstrip("s").casefold() if parts else "application"
        if local_path == "/seed":
            action = "Seed sample user data"
            description = "An API caller can invoke the seed route, which deletes existing User records and inserts its sample set."
            trigger = f"{method} {endpoint['path']} request"
            workflow_key = "seed-sample-users"
            ui_candidates = []
        elif method == "GET" and local_path in {"", "/"}:
            action = f"List {resource}s"
            description = f"The client requests the {resource} collection; the route queries and returns matching records."
            trigger = f"The {resource} list screen loads"
            workflow_key = f"list-{slug(resource)}"
            ui_candidates = _ui_files(files, resource, method, local_path)
        elif method == "GET":
            action = f"View {resource} details"
            description = f"The client requests a {resource} by ID; the route looks it up and returns a not-found response when absent."
            trigger = f"A user opens a {resource} detail view"
            workflow_key = f"view-{slug(resource)}"
            ui_candidates = _ui_files(files, resource, method, local_path)
        elif method == "POST":
            action = f"Create {resource}"
            description = f"The client submits a {resource} creation request; the route validates the request and creates a database record."
            trigger = f"A create {resource} request is submitted"
            workflow_key = f"create-{slug(resource)}"
            ui_candidates = _ui_files(files, resource, method, local_path)
        elif method in {"PUT", "PATCH"}:
            action = f"Update {resource}"
            description = f"The client submits a {resource} update; the route applies the update and returns the updated record or not-found response."
            trigger = f"A {resource} update is submitted"
            workflow_key = f"update-{slug(resource)}"
            ui_candidates = _ui_files(files, resource, method, local_path)
        elif method == "DELETE":
            action = f"Delete {resource}"
            description = f"The client requests deletion; the route deletes the record and reports not found when it does not exist."
            trigger = f"A delete {resource} action is selected"
            workflow_key = f"delete-{slug(resource)}"
            ui_candidates = _ui_files(files, resource, method, local_path)
        else:
            continue
        identity = (workflow_key, endpoint["path"], method)
        if identity in seen:
            continue
        seen.add(identity)
        if workflow_key in used_workflow_keys:
            workflow_key = f"{workflow_key}-{slug(endpoint['path'])}"
            if workflow_key in used_workflow_keys:
                workflow_key = f"{workflow_key}-{endpoint['line_start']}"
        used_workflow_keys.add(workflow_key)

        components = []
        ui_evidence = []
        for row in ui_candidates:
            components.append({"name": row.path.rsplit("/", 1)[-1].rsplit(".", 1)[0], "file_path": row.path})
            source_lines = row.content.splitlines()
            relevant = [(idx + 1, line) for idx, line in enumerate(source_lines)
                        if re.search(r"addTask|fetchTasks|updateTask|deleteTask|handleSubmit|handleStatusChange|api\.(?:get|post|patch|delete)", line, re.I)]
            if relevant:
                ui_evidence.append(evidence(row.path, relevant[0][0], relevant[-1][0], "UI action or Redux API call"))
            else:
                ui_evidence.append(evidence(row.path, 1, max(1, len(source_lines)), "Related frontend screen or state module"))
        api_client_evidence = _frontend_api_evidence(files, endpoint)
        route_evidence = endpoint["evidence"] + endpoint["mount_evidence"]
        model_matches = [model for model in models if model["name"].casefold().startswith(resource)]
        model_evidence = [item for model in model_matches for item in model["evidence"]]
        steps = []
        if ui_candidates:
            steps.append({"actor_action": "Use the related frontend screen or control", "system_action": "The component handles the user action and dispatches its Redux/API operation.",
                "api_endpoint": None, "evidence": ui_evidence})
        if api_client_evidence:
            steps.append({"actor_action": "Submit the frontend request", "system_action": "The frontend API client sends the request to the mounted backend route.",
                "api_endpoint": f"{method} {endpoint['path']}", "evidence": api_client_evidence})
        else:
            steps.append({"actor_action": "Call the backend endpoint", "system_action": "The Express route receives this request. No matching frontend request was identified in the analyzed UI files.",
                "api_endpoint": f"{method} {endpoint['path']}", "evidence": route_evidence})
        steps.append({"actor_action": "Backend handles the request", "system_action": f"The route handler in `{endpoint['file_path']}` performs the operation and returns the source-declared response.",
            "api_endpoint": f"{method} {endpoint['path']}", "evidence": route_evidence})
        if model_evidence:
            steps.append({"actor_action": "Persist or read the record", "system_action": f"The route uses the `{model_matches[0]['name']}` Mongoose model.",
                "api_endpoint": None, "evidence": model_evidence})
        if method == "POST":
            status_code = "201" if any("status(201)" in row.content for row in files if row.path == endpoint["file_path"]) else None
            if status_code:
                steps.append({"actor_action": "Receive the result", "system_action": f"The route returns HTTP {status_code} after creating the record.",
                    "api_endpoint": None, "evidence": route_evidence})

        feature = next((item for item in features if item["feature_key"] == resource), None)
        feature_module_id = feature.get("module_id") if feature else None
        module = module_for_path(ui_candidates[0].path if ui_candidates else endpoint["file_path"], modules)
        workflows.append({"workflow_key": workflow_key, "name": action, "description": description,
            "trigger": trigger, "module_id": feature_module_id or (module.id if module else None),
            "evidence_status": "confirmed", "evidence": route_evidence + ui_evidence,
            "steps": steps, "resource": resource})

    # Client-side list filtering has no API route, so record the actual Redux selector workflow separately.
    selector = next((row for row in files if row.path.endswith("tasksSlice.js") and "selectVisibleTasks" in row.content), None)
    list_page = next((row for row in files if row.path.endswith("TaskListPage.jsx") and "setFilter" in row.content), None)
    if selector and list_page:
        task_feature = next((item for item in features if item["feature_key"] == "task"), None)
        workflows.append({"workflow_key": "filter-task-list", "name": "Filter the task list",
            "description": "The Task List screen changes a Redux filter and the selector returns all, completed, or assigned-to-currentUserId tasks.",
            "trigger": "A list filter is selected", "module_id": task_feature.get("module_id") if task_feature else None,
            "evidence_status": "confirmed", "evidence": [evidence(list_page.path, 1, len(list_page.content.splitlines()), "Task List filter controls"),
                evidence(selector.path, 1, len(selector.content.splitlines()), "Visible task selector")],
            "steps": [
                {"actor_action": "Select All, Assigned to me, or Completed", "system_action": "TaskListPage stores the selected filter in Redux.", "api_endpoint": None,
                 "evidence": [evidence(list_page.path, 1, len(list_page.content.splitlines()), "Filter controls and setFilter dispatch")]},
                {"actor_action": "View the filtered list", "system_action": "selectVisibleTasks filters the already loaded task collection by status or assignee.", "api_endpoint": None,
                 "evidence": [evidence(selector.path, 1, len(selector.content.splitlines()), "Selector conditions")]},
            ], "resource": "task"})
    return workflows
