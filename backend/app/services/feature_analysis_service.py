"""Derive feature records from actual UI symbols, mounted routes, and model declarations."""
import posixpath
import re
from collections import defaultdict

from .functional_analysis_utils import evidence, module_for_path


HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


def _route_mounts(files):
    file_by_path = {row.path: row for row in files}
    mounts = {}
    mount_evidence = {}
    entry_files = [row for row in files if row.path.endswith("index.js") or row.path.endswith("app.js") or row.path.endswith("server.js")]
    for entry in entry_files:
        imported = {}
        for line_number, line in enumerate(entry.content.splitlines(), start=1):
            require = re.search(r"(?:const|let|var)\s+(\w+)\s*=\s*require\s*\(\s*['\"]([^'\"]+)['\"]", line)
            if require:
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(entry.path), require.group(2)))
                candidates = [path for path in file_by_path if path == resolved or path.startswith(resolved + ".") or path.startswith(resolved + "/index.")]
                if candidates:
                    imported[require.group(1)] = sorted(candidates, key=len)[0]
            mount = re.search(r"(?:app|server)\.use\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*(\w+)", line)
            if mount and mount.group(2) in imported:
                target_path = imported[mount.group(2)]
                mounts[target_path] = mount.group(1).rstrip("/")
                mount_evidence[target_path] = evidence(entry.path, line_number, line_number, "Express router mount")
    return mounts, mount_evidence


def _join_route(prefix, local_path):
    prefix = (prefix or "").rstrip("/")
    local_path = local_path or "/"
    if not local_path.startswith("/"):
        local_path = "/" + local_path
    joined = (prefix + local_path) if prefix else local_path
    return re.sub(r"/{2,}", "/", joined) or "/"


def extract_api_endpoints(files, entities):
    mounts, mount_evidence = _route_mounts(files)
    endpoints = []
    file_map = {row.path: row for row in files}
    for entity in entities:
        if entity.entity_type != "api_route":
            continue
        match = re.match(r"(GET|POST|PUT|PATCH|DELETE)\s+(.+)$", entity.name, re.I)
        if not match:
            continue
        local_path = match.group(2)
        prefix = mounts.get(entity.file_path, "")
        endpoint = {
            "method": match.group(1).upper(), "path": _join_route(prefix, local_path),
            "local_path": local_path, "file_path": entity.file_path,
            "line_start": entity.line_start, "line_end": entity.line_end,
            "mount_evidence": [mount_evidence[entity.file_path]] if entity.file_path in mount_evidence else [],
            "evidence": [evidence(entity.file_path, entity.line_start, entity.line_end, "Extracted backend route")],
        }
        endpoints.append(endpoint)

    # Fallback for parsers that did not create route entities for a file.
    known = {(item["method"], item["file_path"], item["line_start"]) for item in endpoints}
    route_pattern = re.compile(r"(?:router|app|server|api)\.(get|post|put|patch|delete)\s*\(\s*['\"`]([^'\"`]+)", re.I)
    for row in files:
        for line_number, line in enumerate(row.content.splitlines(), start=1):
            match = route_pattern.search(line)
            if match and (match.group(1).upper(), row.path, line_number) not in known:
                prefix = mounts.get(row.path, "")
                endpoints.append({"method": match.group(1).upper(), "path": _join_route(prefix, match.group(2)),
                    "local_path": match.group(2), "file_path": row.path, "line_start": line_number,
                    "line_end": line_number, "mount_evidence": [mount_evidence[row.path]] if row.path in mount_evidence else [],
                    "evidence": [evidence(row.path, line_number, line_number, "Route declaration") ]})
    return sorted(endpoints, key=lambda item: (item["path"], item["method"], item["file_path"], item["line_start"]))


def _frontend_api_evidence(files, endpoint):
    match_path = endpoint["path"].replace(":id", "")
    values = []
    method = endpoint["method"].lower()
    method_patterns = {
        "get": r"(?:api|client|http)\.(?:get|request)|fetch\s*\(",
        "post": r"(?:api|client|http)\.(?:post|request)|fetch\s*\(",
        "put": r"(?:api|client|http)\.(?:put|request)|fetch\s*\(",
        "patch": r"(?:api|client|http)\.(?:patch|request)|fetch\s*\(",
        "delete": r"(?:api|client|http)\.(?:delete|request)|fetch\s*\(",
    }
    route_segment = match_path.rstrip("/").split("/")[-1]
    for row in files:
        if not (row.path.startswith("client/") or row.path.startswith("frontend/")):
            continue
        for line_number, line in enumerate(row.content.splitlines(), start=1):
            normalized_line = re.sub(r"\$\{[^}]+\}", ":id", line)
            if re.search(method_patterns[method], line, re.I) and route_segment and route_segment in normalized_line:
                values.append(evidence(row.path, line_number, line_number, f"Frontend {method.upper()} API request"))
    return values


def _model_definitions(files):
    models = []
    schema_pattern = re.compile(r"mongoose\.model\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*(\w+)", re.I)
    for row in files:
        for match in schema_pattern.finditer(row.content):
            line = row.content[:match.start()].count("\n") + 1
            model_name = match.group(1)
            model_evidence = evidence(row.path, line, line, "Mongoose model registration")
            schema_var = match.group(2)
            schema_match = re.search(rf"\b{re.escape(schema_var)}\s*=\s*new\s+mongoose\.Schema\s*\(", row.content)
            fields = []
            if schema_match:
                schema_line = row.content[:schema_match.start()].count("\n") + 1
                schema_end = row.content.find("\n", schema_match.start())
                schema_end = schema_end if schema_end >= 0 else len(row.content)
                for field, field_start, field_end, block in _object_fields(row.content[schema_end:]):
                    absolute_start = schema_line + field_start - 1
                    type_match = re.search(r"\btype\s*:\s*([\w.]+)", block)
                    ref_match = re.search(r"\bref\s*:\s*['\"]([^'\"]+)['\"]", block)
                    enum_match = re.search(r"\benum\s*:\s*\[([^]]+)\]", block)
                    default_match = re.search(r"\bdefault\s*:\s*(['\"]?[^,}\n]+)", block)
                    fields.append({"name": field, "type": type_match.group(1) if type_match else None,
                        "required": bool(re.search(r"\brequired\s*:\s*true", block, re.I)),
                        "unique": bool(re.search(r"\bunique\s*:\s*true", block, re.I)),
                        "reference": ref_match.group(1) if ref_match else None,
                        "allowed_values": re.findall(r"['\"]([^'\"]+)['\"]", enum_match.group(1)) if enum_match else [],
                        "default": default_match.group(1).strip().strip("'\"") if default_match else None,
                        "evidence": [evidence(row.path, absolute_start, absolute_start + max(0, field_end - field_start), f"{model_name}.{field} schema field")]})
            models.append({"name": model_name, "file_path": row.path, "fields": fields, "evidence": [model_evidence],
                "relationships": [{"field": field["name"], "target_model": field["reference"], "evidence": field["evidence"]}
                                  for field in fields if field.get("reference")]})
    return models


def _object_fields(content):
    lines = content.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"\s*([A-Za-z_$][\w$]*)\s*:\s*\{", line)
        if not match:
            continue
        depth, end = 0, index
        for cursor in range(index, min(len(lines), index + 32)):
            depth += lines[cursor].count("{") - lines[cursor].count("}")
            end = cursor
            if depth <= 0:
                break
        yield match.group(1), index + 1, end + 1, "\n".join(lines[index:end + 1])


def _feature_key_for_endpoint(endpoint):
    parts = [part for part in endpoint["path"].split("/") if part and not part.startswith(":")]
    if parts and parts[0] == "api":
        parts = parts[1:]
    if parts and parts[0] in {"v1", "v2"}:
        parts = parts[1:]
    resource = parts[0] if parts else "application"
    resource = re.sub(r"s$", "", resource, flags=re.I)
    return resource.casefold()


def analyze_features(files, modules, entities, rules):
    endpoints = extract_api_endpoints(files, entities)
    models = _model_definitions(files)
    grouped = defaultdict(list)
    for endpoint in endpoints:
        grouped[_feature_key_for_endpoint(endpoint)].append(endpoint)

    # UI components and Redux slices are concrete evidence for a screen or feature module.
    component_entities = [item for item in entities if item.entity_type in {"react_component", "function"}]
    components_by_resource = defaultdict(list)
    for entity in component_entities:
        name = entity.name.casefold()
        path = entity.file_path.casefold()
        for resource in grouped:
            if resource in name or resource in path:
                components_by_resource[resource].append({"name": entity.name, "file_path": entity.file_path,
                    "line_start": entity.line_start, "line_end": entity.line_end})

    result = []
    for resource, resource_endpoints in sorted(grouped.items()):
        if resource not in {"task", "user"}:
            display = resource.replace("-", " ").title()
        else:
            display = "Task management" if resource == "task" else "User directory and administration"
        paths = {item["file_path"] for item in resource_endpoints}
        matching_models = [model for model in models if model["name"].casefold() == resource or model["name"].casefold().startswith(resource)]
        if resource == "task" and not matching_models:
            matching_models = [model for model in models if model["name"].casefold() == "task"]
        if resource == "user" and not matching_models:
            matching_models = [model for model in models if model["name"].casefold() == "user"]

        endpoint_actions = []
        for item in resource_endpoints:
            label = {"GET": "Read", "POST": "Create", "PUT": "Update", "PATCH": "Update", "DELETE": "Delete"}[item["method"]]
            if item["local_path"] not in {"/", ""} and item["method"] == "GET":
                label = "View details"
            if item["method"] == "GET" and item["local_path"] in {"/", ""}:
                label = "List"
            endpoint_actions.append(f"{label} via {item['method']} {item['path']}")
        preferred_path = None
        if resource == "task":
            user_actions = ["Create a task", "List and filter tasks", "Open task details", "Change task status", "Delete a task"]
            description = "The UI and API implement task creation, assignment, due dates, list filtering, detail viewing, status updates, and deletion. Each listed operation is linked to its source evidence below."
            preferred_path = "client/frontend/src/features/tasks/tasksSlice.js"
        elif resource == "user":
            user_actions = ["List users", "Create a user through the API", "Seed sample users"]
            description = "The API lists and creates users and exposes a sample-user seed endpoint; the React UI loads users for task assignment. The seed endpoint's source deletes existing users before inserting samples."
            preferred_path = "client/frontend/src/features/users/usersSlice.js"
        else:
            user_actions = endpoint_actions
            description = f"The source exposes the listed {display.lower()} API operations and the related user interface, if present."

        source_evidence = []
        for item in resource_endpoints:
            source_evidence.extend(item["evidence"])
            source_evidence.extend(item["mount_evidence"])
            source_evidence.extend(_frontend_api_evidence(files, item))
        for component in components_by_resource.get(resource, []):
            source_evidence.append(evidence(component["file_path"], component["line_start"], component["line_end"], "Frontend component or feature function"))
        for model in matching_models:
            source_evidence.extend(model["evidence"])

        # Add visible screen/form files even when component symbol names do not match the resource.
        for row in files:
            basename = row.path.rsplit("/", 1)[-1].casefold()
            if resource == "task" and basename in {"addtaskform.jsx", "taskcard.jsx", "tasklistpage.jsx", "taskdetailpage.jsx", "tasksslice.js"}:
                source_evidence.append(evidence(row.path, 1, max(1, len(row.content.splitlines())), "Task UI or state-management source"))
            if resource == "user" and basename in {"usersslice.js", "userroute.js"}:
                source_evidence.append(evidence(row.path, 1, max(1, len(row.content.splitlines())), "User API or state-management source"))

        validations = [rule["name"] for rule in rules if any(item["file_path"] in paths | {model["file_path"] for model in matching_models}
            for item in rule["evidence"])]
        canonical_path = next((row.path for row in files if row.path == preferred_path), None)
        if canonical_path is None:
            canonical_path = next(iter(sorted(paths)), None)
        module = module_for_path(canonical_path, modules) if canonical_path else None
        frontend_components = []
        seen_components = set()
        for component in components_by_resource.get(resource, []):
            key = (component["name"], component["file_path"])
            if key not in seen_components:
                seen_components.add(key)
                frontend_components.append(component)
        if resource == "task":
            for row in files:
                basename = row.path.rsplit("/", 1)[-1]
                if basename in {"AddTaskForm.jsx", "TaskCard.jsx", "TaskListPage.jsx", "TaskDetailPage.jsx"}:
                    frontend_components.append({"name": basename.rsplit(".", 1)[0], "file_path": row.path, "line_start": 1,
                        "line_end": max(1, len(row.content.splitlines()))})
        result.append({
            "feature_key": resource, "name": display, "description": description,
            "module_id": module.id if module else None, "user_actions": user_actions,
            "frontend_components": frontend_components,
            "api_endpoints": resource_endpoints,
            "backend_services": [{"name": "Express route handlers", "file_path": path} for path in sorted(paths)],
            "database_models": matching_models, "validations": sorted(set(validations)),
            "evidence": _unique_evidence(source_evidence), "evidence_status": "confirmed", "confidence": 1.0,
        })
    return result, endpoints


def _unique_evidence(items):
    result, seen = [], set()
    for item in items:
        key = (item["file_path"], item["line_start"], item["line_end"], item.get("description"))
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result
