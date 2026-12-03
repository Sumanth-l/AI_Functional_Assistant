"""Build and traverse a commit-scoped in-memory graph from analysis evidence."""
from collections import deque
import re


def _get(record, name, default=None):
    if isinstance(record, dict):
        return record.get(name, default)
    return getattr(record, name, default)


def _records(record, name):
    value = _get(record, name, [])
    return value if isinstance(value, (list, tuple)) else []


def _scope_matches(record, repository_id, project_id, commit_sha):
    record_repository_id = _get(record, "repository_import_id", _get(record, "repository_id"))
    record_project_id = _get(record, "project_id")
    record_commit_sha = _get(record, "commit_sha")
    return (record_repository_id == repository_id and record_project_id == project_id
            and record_commit_sha == commit_sha)


def _evidence_key(item):
    return (item.get("file_path"), item.get("line_start"), item.get("line_end"), item.get("description"))


def _unique_evidence(items):
    result, seen = [], set()
    for item in items:
        if not isinstance(item, dict) or not item.get("file_path"):
            continue
        key = _evidence_key(item)
        if key not in seen:
            seen.add(key)
            result.append(dict(item))
    return result


def _line_bounds(record):
    start = _get(record, "line_start")
    end = _get(record, "line_end")
    try:
        return (int(start) if start is not None else None, int(end) if end is not None else None)
    except (TypeError, ValueError):
        return None, None


def _node_id(prefix, record, *, fallback=""):
    identifier = _get(record, "id")
    if identifier is not None:
        return f"{prefix}:{identifier}"
    return f"{prefix}:{fallback}"


def _add_node(graph, node):
    existing = graph["nodes"].get(node["id"])
    if existing is None:
        graph["nodes"][node["id"]] = node
    else:
        # Preserve known values if the same component is discovered through
        # both a CodeEntity and a functional trace.
        for key, value in node.items():
            if existing.get(key) in (None, "", []) and value not in (None, "", []):
                existing[key] = value
    graph["adjacency_forward"].setdefault(node["id"], [])
    graph["adjacency_reverse"].setdefault(node["id"], [])
    return node["id"]


def _add_edge(graph, source_id, target_id, relationship_type, evidence):
    if source_id not in graph["nodes"] or target_id not in graph["nodes"]:
        graph["missing_targets"].append({"source": source_id, "target": target_id,
            "relationship_type": relationship_type, "evidence": _unique_evidence(evidence)})
        return
    key = (source_id, target_id, relationship_type)
    edge = graph["_edge_index"].get(key)
    if edge is None:
        edge = {"source": source_id, "target": target_id, "relationship_type": relationship_type,
            "evidence": [], "verification_status": "verified"}
        graph["_edge_index"][key] = edge
        graph["edges"].append(edge)
        graph["adjacency_forward"][source_id].append(edge)
        graph["adjacency_reverse"][target_id].append(edge)
    edge["evidence"] = _unique_evidence(edge["evidence"] + evidence)


def _entity_fallback(entity):
    start, end = _line_bounds(entity)
    return "|".join(str(part or "") for part in (
        _get(entity, "file_path"), _get(entity, "entity_type"), _get(entity, "name"), start, end))


def _add_code_entity(graph, entity):
    start, end = _line_bounds(entity)
    path = _get(entity, "file_path")
    entity_type = _get(entity, "entity_type", "code_entity")
    name = _get(entity, "name", "")
    node_id = _node_id("code_entity", entity, fallback=_entity_fallback(entity))
    metadata = _get(entity, "metadata_json", _get(entity, "metadata", {})) or {}
    _add_node(graph, {"id": node_id, "entity_type": entity_type,
        "identifier": _get(entity, "id") or _entity_fallback(entity), "name": name,
        "file_path": path, "line_start": start, "line_end": end,
        "module_id": _get(entity, "module_id"), "metadata": metadata,
        "repository_id": graph["repository_id"], "project_id": graph["project_id"],
        "commit_sha": graph["commit_sha"]})
    graph["_entity_index"].setdefault((path, entity_type, name, start, end), node_id)
    graph["_entity_path_index"].setdefault(path, []).append(node_id)
    return node_id


def _add_module(graph, module):
    module_id = _get(module, "id")
    name = _get(module, "name", "")
    key = _get(module, "module_key", _get(module, "key", ""))
    node_id = _node_id("module", module, fallback=str(key or name))
    _add_node(graph, {"id": node_id, "entity_type": "module", "identifier": module_id or key or name,
        "name": name or key, "file_path": None, "line_start": None, "line_end": None,
        "module_key": key, "repository_id": graph["repository_id"],
        "project_id": graph["project_id"], "commit_sha": graph["commit_sha"]})
    if module_id is not None:
        graph["_module_index"][module_id] = node_id
    return node_id


def _add_component_node(graph, prefix, entity_type, record, *, name=None, file_path=None,
                        line_start=None, line_end=None, identifier=None, metadata=None):
    stable = identifier if identifier is not None else _get(record, "id")
    fallback = "|".join(str(part or "") for part in (entity_type, name, file_path, line_start, line_end))
    node_id = f"{prefix}:{stable}" if stable is not None else f"{prefix}:{fallback}"
    return _add_node(graph, {"id": node_id, "entity_type": entity_type,
        "identifier": stable if stable is not None else fallback, "name": name or "",
        "file_path": file_path, "line_start": line_start, "line_end": line_end,
        "metadata": metadata or {}, "repository_id": graph["repository_id"],
        "project_id": graph["project_id"], "commit_sha": graph["commit_sha"]})


def _resolve_evidence_node(graph, item, preferred_types=()):
    if not isinstance(item, dict):
        return None
    path = item.get("file_path")
    try:
        ref_start = int(item.get("line_start")) if item.get("line_start") is not None else None
        ref_end = int(item.get("line_end")) if item.get("line_end") is not None else ref_start
    except (TypeError, ValueError):
        ref_start = ref_end = None
    candidates = []
    for node_id in graph["_entity_path_index"].get(path, []):
        node = graph["nodes"][node_id]
        start, end = node.get("line_start"), node.get("line_end")
        if ref_start is not None and start is not None and end is not None and (end < ref_start or start > ref_end):
            continue
        preferred = 0 if node["entity_type"] in preferred_types else 1
        span = (end - start) if start is not None and end is not None else 10**9
        distance = abs(start - ref_start) if start is not None and ref_start is not None else 10**9
        candidates.append((preferred, span, distance, node_id))
    if candidates:
        return min(candidates)[-1]
    return graph["_file_index"].get(path)


def _endpoint_signature(endpoint):
    method = str(endpoint.get("method") or "").upper()
    path = re.sub(r"/+$", "", str(endpoint.get("path") or "/")) or "/"
    return method, path


def _build_graph(repository_id, project_id, commit_sha):
    return {"repository_id": repository_id, "project_id": project_id, "commit_sha": commit_sha,
        "nodes": {}, "edges": [], "adjacency_forward": {}, "adjacency_reverse": {},
        "missing_targets": [], "_edge_index": {}, "_entity_index": {},
        "_entity_path_index": {}, "_module_index": {}, "_file_index": {},
        "_endpoint_index": {}}


def build_dependency_graph(*, repository_id, project_id, commit_sha,
                           code_entities=(), modules=(), module_relationships=(),
                           source_files=(), features=(), workflows=(), workflow_steps=()):
    """Construct an isolated in-memory graph from already available analysis records.

    Records are accepted only when repository, project, and commit identifiers
    exactly match the requested scope. No database session is queried or
    mutated by this function.
    """
    if repository_id is None or not commit_sha:
        raise ValueError("repository_id and commit_sha are required for a dependency graph")
    graph = _build_graph(repository_id, project_id, commit_sha)
    scoped_entities = [item for item in code_entities if _scope_matches(item, repository_id, project_id, commit_sha)]
    scoped_modules = [item for item in modules if _scope_matches(item, repository_id, project_id, commit_sha)]
    scoped_relationships = [item for item in module_relationships
        if _scope_matches(item, repository_id, project_id, commit_sha)]
    scoped_files = [item for item in source_files if _scope_matches(item, repository_id, project_id, commit_sha)]
    scoped_features = [item for item in features if _scope_matches(item, repository_id, project_id, commit_sha)]
    scoped_workflows = [item for item in workflows if _scope_matches(item, repository_id, project_id, commit_sha)]
    scoped_steps = [item for item in workflow_steps if _scope_matches(item, repository_id, project_id, commit_sha)]

    for entity in scoped_entities:
        _add_code_entity(graph, entity)
    for row in scoped_files:
        path = _get(row, "path", _get(row, "file_path"))
        if not path:
            continue
        file_node = _add_component_node(graph, "source_file", "source_file", row,
            name=path.rsplit("/", 1)[-1], file_path=path,
            identifier=f"{repository_id}|{project_id}|{commit_sha}|{path}")
        graph["_file_index"][path] = file_node
    for module in scoped_modules:
        _add_module(graph, module)

    for relation in scoped_relationships:
        source_module_id = _get(relation, "source_module_id")
        target_module_id = _get(relation, "target_module_id")
        source_id = graph["_module_index"].get(source_module_id, f"module:{source_module_id}")
        target_id = graph["_module_index"].get(target_module_id, f"module:{target_module_id}")
        relation_type = _get(relation, "relationship_type", "module_dependency")
        _add_edge(graph, source_id, target_id, relation_type, _records(relation, "evidence"))

    endpoint_nodes = {}
    for feature in scoped_features:
        feature_id = _add_component_node(graph, "feature", "functional_feature", feature,
            name=_get(feature, "name", ""), identifier=_get(feature, "id") or _get(feature, "feature_key"),
            metadata={"feature_key": _get(feature, "feature_key")})
        feature_module_id = _get(feature, "module_id")
        module_node = graph["_module_index"].get(feature_module_id)
        if module_node:
            _add_edge(graph, module_node, feature_id, "module_contains_feature", _records(feature, "evidence"))

        endpoint_records = _records(feature, "api_endpoints")
        for endpoint in endpoint_records:
            signature = _endpoint_signature(endpoint)
            route_evidence = _unique_evidence(list(endpoint.get("evidence", [])) +
                list(endpoint.get("mount_evidence", [])))
            route_ref = route_evidence[0] if route_evidence else {
                "file_path": endpoint.get("file_path"), "line_start": endpoint.get("line_start"),
                "line_end": endpoint.get("line_end"), "description": "Existing endpoint trace"}
            route_node = _resolve_evidence_node(graph, route_ref, ("api_route",))
            if not route_node and route_ref.get("file_path"):
                route_node = _add_component_node(graph, "route", "api_route", endpoint,
                    name=f"{signature[0]} {signature[1]}", file_path=route_ref.get("file_path"),
                    line_start=route_ref.get("line_start"), line_end=route_ref.get("line_end"),
                    identifier=f"{repository_id}|{project_id}|{commit_sha}|{signature[0]}|{signature[1]}|{route_ref.get('file_path')}|{route_ref.get('line_start')}")
            if not route_node:
                graph["missing_targets"].append({"source": feature_id, "target": str(signature),
                    "relationship_type": "feature_exposes_route", "evidence": route_evidence})
                continue
            endpoint_nodes[signature] = route_node
            _add_edge(graph, feature_id, route_node, "feature_exposes_route", route_evidence)

            for client_ref in _unique_evidence(endpoint.get("frontend_api_evidence", [])):
                client_node = _resolve_evidence_node(graph, client_ref,
                    ("function", "method", "react_component", "api_client"))
                if client_node:
                    _add_edge(graph, client_node, route_node, "frontend_api_calls_route",
                        [client_ref] + route_evidence)
                else:
                    graph["missing_targets"].append({"source": client_ref.get("file_path"),
                        "target": route_node, "relationship_type": "frontend_api_calls_route",
                        "evidence": [client_ref]})

            for mount_ref in _unique_evidence(endpoint.get("mount_evidence", [])):
                mount_node = _resolve_evidence_node(graph, mount_ref,
                    ("function", "method", "source_file"))
                if mount_node:
                    _add_edge(graph, mount_node, route_node, "mounts_api_route", [mount_ref] + route_evidence)
                else:
                    graph["missing_targets"].append({"source": mount_ref.get("file_path"),
                        "target": route_node, "relationship_type": "mounts_api_route", "evidence": [mount_ref]})

            trace = endpoint.get("backend_trace") or {}
            controller_nodes = []
            for controller in trace.get("controllers", []):
                ref = controller.get("evidence") or {}
                node = _resolve_evidence_node(graph, ref, ("controller", "method", "function"))
                if node:
                    controller_nodes.append(node)
                    _add_edge(graph, route_node, node, "route_dispatches_to_controller", [*route_evidence, ref])
                else:
                    graph["missing_targets"].append({"source": route_node, "target": controller.get("file_path"),
                        "relationship_type": "route_dispatches_to_controller", "evidence": [ref]})

            service_nodes = []
            for service in trace.get("services", []):
                ref = service.get("evidence") or {}
                node = _resolve_evidence_node(graph, ref, ("service", "method", "function"))
                if node:
                    service_nodes.append((node, service))
                else:
                    graph["missing_targets"].append({"source": "controller", "target": service.get("file_path"),
                        "relationship_type": "controller_calls_service", "evidence": [ref]})
            # The current endpoint trace associates called service methods with
            # its handler, but does not record the caller when there are several.
            # Add this edge only for the unambiguous one-handler/one-service case.
            if len(controller_nodes) == 1 and len(service_nodes) == 1:
                service_node, service = service_nodes[0]
                _add_edge(graph, controller_nodes[0], service_node, "controller_calls_service",
                    [item.get("evidence", {}) for item in trace.get("controllers", [])] +
                    [service.get("evidence", {})])

            database_nodes = []
            for operation in trace.get("database_operations", []):
                ref = operation.get("evidence") or {}
                op_node = _add_component_node(graph, "database_operation", "database_operation", operation,
                    name=operation.get("name", "database operation"),
                    file_path=operation.get("file_path") or ref.get("file_path"),
                    line_start=ref.get("line_start"), line_end=ref.get("line_end"),
                    identifier=f"{repository_id}|{project_id}|{commit_sha}|{signature}|{operation.get('file_path')}|{ref.get('line_start')}|{operation.get('name')}",
                    metadata={"orm": operation.get("orm"), "model_name": operation.get("model_name")})
                service_candidates = [node_id for node_id, service in service_nodes
                    if service.get("file_path") == operation.get("file_path")]
                if len(service_candidates) == 1:
                    _add_edge(graph, service_candidates[0], op_node, "service_performs_database_operation", [ref])
                elif len(service_nodes) == 1:
                    _add_edge(graph, service_nodes[0][0], op_node, "service_performs_database_operation", [ref])
                elif service_nodes:
                    graph["missing_targets"].append({"source": "service", "target": op_node,
                        "relationship_type": "service_performs_database_operation", "evidence": [ref]})
                database_nodes.append((op_node, operation))

                model_name = operation.get("model_name")
                if model_name:
                    candidates = [node_id for node_id, node in graph["nodes"].items()
                        if node["entity_type"] in {"database_model", "prisma_model"} and
                        node["name"].casefold() == str(model_name).casefold()]
                    if len(candidates) == 1:
                        _add_edge(graph, op_node, candidates[0], "database_operation_targets_model",
                            [ref] + _unique_evidence(operation.get("schema_evidence", [])))
                    else:
                        graph["missing_targets"].append({"source": op_node, "target": model_name,
                            "relationship_type": "database_operation_targets_model",
                            "evidence": _unique_evidence(operation.get("schema_evidence", []))})

    # Existing persisted module edges are the verified source for module-level
    # imports, mounts and calls. Add a source-file-to-module edge only when a
    # file path maps to that module via its explicit evidence_files list.
    for module in scoped_modules:
        module_node = graph["_module_index"].get(_get(module, "id"))
        for path in (_get(module, "evidence_files", []) or []):
            file_node = graph["_file_index"].get(path)
            if file_node and module_node:
                _add_edge(graph, file_node, module_node, "file_belongs_to_module",
                    [{"file_path": path, "description": "Module evidence_files membership"}])

    workflow_node_ids = {}
    for workflow in scoped_workflows:
        workflow_key = _get(workflow, "workflow_key", "")
        workflow_node = _add_component_node(graph, "workflow", "workflow", workflow,
            name=_get(workflow, "name", ""), identifier=_get(workflow, "id") or workflow_key,
            metadata={"workflow_key": workflow_key})
        workflow_node_ids[_get(workflow, "id", workflow_key)] = workflow_node
        module_node = graph["_module_index"].get(_get(workflow, "module_id"))
        if module_node:
            _add_edge(graph, module_node, workflow_node, "module_contains_workflow", _records(workflow, "evidence"))

    steps_by_workflow = {}
    for step in scoped_steps:
        workflow_id = _get(step, "workflow_id")
        workflow_node = workflow_node_ids.get(workflow_id)
        step_order = _get(step, "step_order")
        step_node = _add_component_node(graph, "workflow_step", "workflow_step", step,
            name=_get(step, "actor_action", ""), file_path=None, line_start=None, line_end=None,
            identifier=_get(step, "id") or f"{workflow_id}|{step_order}",
            metadata={"step_order": step_order, "system_action": _get(step, "system_action")})
        if workflow_node:
            _add_edge(graph, workflow_node, step_node, "workflow_contains_step", _records(step, "evidence"))
        else:
            graph["missing_targets"].append({"source": workflow_id, "target": step_node,
                "relationship_type": "workflow_contains_step", "evidence": _records(step, "evidence")})
        steps_by_workflow.setdefault(workflow_id, []).append((step_order, step_node, step))
        api_endpoint = _get(step, "api_endpoint")
        if api_endpoint:
            match = re.match(r"\s*(GET|POST|PUT|PATCH|DELETE)\s+(.+)$", api_endpoint, re.I)
            route_node = endpoint_nodes.get(_endpoint_signature({"method": match.group(1), "path": match.group(2)})) if match else None
            if route_node:
                _add_edge(graph, step_node, route_node, "workflow_step_calls_route",
                    _records(step, "evidence"))
            else:
                graph["missing_targets"].append({"source": step_node, "target": api_endpoint,
                    "relationship_type": "workflow_step_calls_route", "evidence": _records(step, "evidence")})

    for workflow_id, steps in steps_by_workflow.items():
        steps.sort(key=lambda item: (item[0] is None, item[0] if item[0] is not None else 0))
        for left, right in zip(steps, steps[1:]):
            _add_edge(graph, left[1], right[1], "workflow_step_precedes",
                _records(right[2], "evidence"))

    # Adjacency values contain edges; callers can follow source->target in the
    # forward map and target->source in the reverse map without reconstructing
    # direction. Cycles are valid graph data; construction itself is iterative.
    graph["adjacency_reverse"] = {node_id: [] for node_id in graph["nodes"]}
    for edge in graph["edges"]:
        graph["adjacency_reverse"].setdefault(edge["target"], []).append(edge)
    for transient in ("_edge_index", "_entity_index", "_entity_path_index", "_module_index", "_file_index", "_endpoint_index"):
        graph.pop(transient, None)
    return graph


def traverse_dependency_graph(graph, start_node_id, *, direction="forward", max_depth=3, max_results=100):
    """Traverse verified graph edges in BFS order within the graph's scope.

    The starting node is included at depth zero when the graph, node, and
    limits are valid. Each returned node carries the verified edge path from
    the start, including relationship types and source evidence. Invalid or
    empty graphs return an empty list; invalid direction or limits raise
    ``ValueError``.
    """
    if direction not in {"forward", "reverse"}:
        raise ValueError("direction must be 'forward' or 'reverse'")
    if isinstance(max_depth, bool) or not isinstance(max_depth, int) or max_depth < 0:
        raise ValueError("max_depth must be a non-negative integer")
    if isinstance(max_results, bool) or not isinstance(max_results, int) or max_results < 0:
        raise ValueError("max_results must be a non-negative integer")
    if max_results == 0 or not isinstance(graph, dict):
        return []

    nodes = graph.get("nodes")
    if not isinstance(nodes, dict) or not nodes:
        return []
    scope = (graph.get("repository_id"), graph.get("project_id"), graph.get("commit_sha"))
    if scope[0] is None or not scope[2]:
        return []

    start = nodes.get(start_node_id)
    if not isinstance(start, dict) or (start.get("repository_id"), start.get("project_id"),
            start.get("commit_sha")) != scope:
        return []

    adjacency_key = "adjacency_forward" if direction == "forward" else "adjacency_reverse"
    adjacency = graph.get(adjacency_key)
    if not isinstance(adjacency, dict):
        return [{"node_id": start_node_id, "node": dict(start), "depth": 0, "path": []}]

    results = [{"node_id": start_node_id, "node": dict(start), "depth": 0, "path": []}]
    result_by_id = {start_node_id: results[0]}
    visited = {start_node_id}
    queue = deque([(start_node_id, 0, [])])

    while queue and len(results) < max_results:
        current_id, depth, path = queue.popleft()
        if depth >= max_depth:
            continue
        for edge in adjacency.get(current_id, []):
            if not isinstance(edge, dict) or edge.get("verification_status") != "verified":
                continue
            edge_scope = {"repository_id": scope[0], "project_id": scope[1], "commit_sha": scope[2]}
            if any(key in edge and edge[key] != value for key, value in edge_scope.items()):
                continue
            source_id, target_id = edge.get("source"), edge.get("target")
            next_id = target_id if direction == "forward" else source_id
            if (source_id not in nodes or target_id not in nodes or next_id not in nodes):
                continue
            source_node, target_node, next_node = nodes[source_id], nodes[target_id], nodes[next_id]
            if any((node.get("repository_id"), node.get("project_id"), node.get("commit_sha")) != scope
                   for node in (source_node, target_node, next_node)):
                continue
            if direction == "forward" and source_id != current_id:
                continue
            if direction == "reverse" and target_id != current_id:
                continue

            next_depth = depth + 1
            edge_path_item = {"source": source_id, "target": target_id,
                "relationship_type": edge.get("relationship_type"),
                "evidence": [dict(item) for item in (edge.get("evidence") or []) if isinstance(item, dict)],
                "verification_status": edge.get("verification_status"),
                "traversal_direction": direction}
            next_path = path + [edge_path_item]
            if next_id in visited:
                existing = result_by_id.get(next_id)
                if existing and existing["depth"] == next_depth:
                    signature = tuple((item["source"], item["target"], item["relationship_type"])
                        for item in next_path)
                    existing_signatures = {tuple((item["source"], item["target"], item["relationship_type"])
                        for item in candidate) for candidate in existing.get("paths", [existing["path"]])}
                    if signature not in existing_signatures:
                        existing.setdefault("paths", [existing["path"]]).append(next_path)
                continue

            visited.add(next_id)
            result = {"node_id": next_id, "node": dict(next_node), "depth": next_depth, "path": next_path}
            results.append(result)
            result_by_id[next_id] = result
            queue.append((next_id, next_depth, next_path))
            if len(results) >= max_results:
                break

    return results


def traverse_dependency_graph_dfs(graph, start_node_id, *, direction="forward", max_depth=3, max_results=100):
    """Traverse verified graph edges iteratively in depth-first order.

    Results use the same shape and scope checks as :func:`traverse_dependency_graph`.
    The start node is included at depth zero and counts toward ``max_results``.
    Each node is returned once with the first DFS path that reaches it.
    """
    if direction not in {"forward", "reverse"}:
        raise ValueError("direction must be 'forward' or 'reverse'")
    if isinstance(max_depth, bool) or not isinstance(max_depth, int) or max_depth < 0:
        raise ValueError("max_depth must be a non-negative integer")
    if isinstance(max_results, bool) or not isinstance(max_results, int) or max_results < 0:
        raise ValueError("max_results must be a non-negative integer")
    if max_results == 0 or not isinstance(graph, dict):
        return []

    nodes = graph.get("nodes")
    if not isinstance(nodes, dict) or not nodes:
        return []
    scope = (graph.get("repository_id"), graph.get("project_id"), graph.get("commit_sha"))
    if scope[0] is None or not scope[2]:
        return []
    start = nodes.get(start_node_id)
    if not isinstance(start, dict) or (start.get("repository_id"), start.get("project_id"),
            start.get("commit_sha")) != scope:
        return []

    adjacency_key = "adjacency_forward" if direction == "forward" else "adjacency_reverse"
    adjacency = graph.get(adjacency_key)
    if not isinstance(adjacency, dict):
        return [{"node_id": start_node_id, "node": dict(start), "depth": 0, "path": []}]

    results = []
    visited = set()
    stack = [(start_node_id, 0, [])]
    edge_scope = {"repository_id": scope[0], "project_id": scope[1], "commit_sha": scope[2]}

    while stack and len(results) < max_results:
        current_id, depth, path = stack.pop()
        if current_id in visited:
            continue
        current_node = nodes.get(current_id)
        if not isinstance(current_node, dict) or (current_node.get("repository_id"),
                current_node.get("project_id"), current_node.get("commit_sha")) != scope:
            continue
        visited.add(current_id)
        results.append({"node_id": current_id, "node": dict(current_node), "depth": depth, "path": path})
        if depth >= max_depth:
            continue
        next_items = []
        for edge in adjacency.get(current_id, []):
            if not isinstance(edge, dict) or edge.get("verification_status") != "verified":
                continue
            if any(key in edge and edge[key] != value for key, value in edge_scope.items()):
                continue
            source_id, target_id = edge.get("source"), edge.get("target")
            next_id = target_id if direction == "forward" else source_id
            if source_id not in nodes or target_id not in nodes or next_id not in nodes:
                continue
            if direction == "forward" and source_id != current_id:
                continue
            if direction == "reverse" and target_id != current_id:
                continue
            source_node, target_node, next_node = nodes[source_id], nodes[target_id], nodes[next_id]
            if any((node.get("repository_id"), node.get("project_id"), node.get("commit_sha")) != scope
                   for node in (source_node, target_node, next_node)):
                continue
            if next_id in visited or any(item[0] == next_id for item in next_items):
                continue
            edge_path_item = {"source": source_id, "target": target_id,
                "relationship_type": edge.get("relationship_type"),
                "evidence": [dict(item) for item in (edge.get("evidence") or []) if isinstance(item, dict)],
                "verification_status": edge.get("verification_status"),
                "traversal_direction": direction}
            next_items.append((next_id, depth + 1, path + [edge_path_item]))

        # Reverse-pushing preserves adjacency order on the stack. Nodes are
        # marked visited when popped so deeper branches get true DFS priority.
        for item in reversed(next_items):
            stack.append(item)

    return results
