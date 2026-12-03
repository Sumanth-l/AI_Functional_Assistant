"""Build evidence-backed, endpoint-centered application workflow traces.

This service consumes the generic endpoint links produced by feature analysis.
It does not execute repository code or infer steps that have no source evidence.
"""
import re

from .functional_analysis_utils import evidence, module_for_path, slug


_VALIDATION_RE = re.compile(
    r"\b(validate\w*|safeParse|parseAsync|isValid\w*|isEmail|required|schema\.parse|"
    r"check\w*|assert\w*)\b|\bif\s*\([^)]*(?:!|===?\s*(?:null|undefined|''))",
    re.I,
)
_AUTH_RE = re.compile(
    r"\b(authenticate\w*|authorize\w*|require\w*auth\w*|isAuthenticated|protect\w*|"
    r"guard\w*|session\w*|password\w*|credential\w*|jwt|bearer|verifyToken|"
    r"accessToken|refreshToken|tokenExpiry|expiresAt|expiresIn|expir\w*|permissions?|"
    r"roles?|middleware)\b",
    re.I,
)
_INTEGRATION_RE = re.compile(
    r"\b(sendEmail|sendMail|notify\w*|notification\w*|publish\w*|webhook|"
    r"stripe|payment\w*|mailer|sms|twilio|queue\w*|\.emit\s*\()",
    re.I,
)
_SUCCESS_RE = re.compile(r"\bstatus\s*\(\s*2\d\d|\bjson\s*\(|\bsend\s*\(|\bredirect\s*\(|\breturn\s+res\b", re.I)
_FAILURE_RE = re.compile(r"\b(status\s*\(\s*(?:4\d\d|5\d\d)|next\s*\(\s*(?:err|error)|throw\s+new\s+|catch\s*\(|error\s*:\s*)", re.I)


def _dedupe(items):
    result, seen = [], set()
    for item in items:
        if not item:
            continue
        key = (item.get("file_path"), item.get("line_start"), item.get("line_end"), item.get("description"))
        if key not in seen:
            result.append(item)
            seen.add(key)
    return result


def _source_map(files):
    return {row.path: row for row in files}


def _evidence_for_lines(row, line_numbers, description):
    if not line_numbers:
        return []
    return [evidence(row.path, number, number, description) for number in sorted(set(line_numbers))]


def _evidence_lines(source_map, refs):
    """Yield (row, line number, line text) from explicit evidence references."""
    seen = set()
    for ref in refs:
        row = source_map.get(ref.get("file_path"))
        if not row:
            continue
        lines = row.content.splitlines()
        start = max(1, int(ref.get("line_start") or 1))
        if start > len(lines):
            continue
        end = min(len(lines), max(start, int(ref.get("line_end") or start)))
        for number in range(start, end + 1):
            key = (row.path, number)
            if key not in seen:
                seen.add(key)
                yield row, number, lines[number - 1]


def _nearby_validation_evidence(source_map, action_refs):
    """Look near an identified UI action for concrete validation statements."""
    findings = []
    for ref in action_refs:
        row = source_map.get(ref.get("file_path"))
        if not row:
            continue
        lines = row.content.splitlines()
        action_line = int(ref.get("line_start") or 1)
        for number in range(max(1, action_line - 35), min(len(lines), action_line + 4) + 1):
            if _VALIDATION_RE.search(lines[number - 1]):
                findings.extend(_evidence_for_lines(row, [number], "Frontend validation or input check"))
    return _dedupe(findings)


def _classified_evidence(source_map, refs, pattern, description):
    matches = []
    for row, number, line in _evidence_lines(source_map, refs):
        if pattern.search(line):
            matches.append(evidence(row.path, number, number, description))
    return _dedupe(matches)


def _all_backend_evidence(endpoint):
    trace = endpoint.get("backend_trace") or {}
    refs = list(endpoint.get("evidence", [])) + list(endpoint.get("mount_evidence", []))
    for layer in ("controllers", "services", "database_operations"):
        refs.extend(item.get("evidence") for item in trace.get(layer, []))
    return _dedupe(refs)


def _humanize(value):
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value or "")
    value = re.sub(r"[^A-Za-z0-9]+", " ", value).strip()
    return value[:1].upper() + value[1:] if value else ""


def _workflow_name(endpoint):
    trace = endpoint.get("backend_trace") or {}
    operation = next((item.get("name") for item in trace.get("controllers", []) if item.get("name")), None)
    if not operation:
        action_refs = endpoint.get("frontend_action_evidence", [])
        operation = next((
            re.search(r"operation:\s*([^:]+)$", item.get("description", ""), re.I).group(1)
            for item in action_refs if re.search(r"operation:\s*([^:]+)$", item.get("description", ""), re.I)
        ), None)
    if not operation:
        operation = endpoint.get("path", "").rstrip("/").split("/")[-1]
    label = _humanize(operation)
    return label or f"{endpoint['method']} application request"


def _workflow_key(endpoint, name):
    basis = f"{endpoint['method']}-{endpoint['path']}-{name}"
    return slug(basis)[:190] or "application-request"


def _endpoint_evidence(endpoint):
    return _dedupe(list(endpoint.get("evidence", [])) + list(endpoint.get("mount_evidence", [])))


def _make_step(actor, action, api_endpoint, refs):
    refs = _dedupe(refs)
    return {"actor_action": actor, "system_action": action, "api_endpoint": api_endpoint, "evidence": refs}


def _trace_endpoint(files, modules, endpoint):
    source_map = _source_map(files)
    method = endpoint.get("method", "").upper()
    api = f"{method} {endpoint.get('path', '')}".strip()
    name = _workflow_name(endpoint)
    key = _workflow_key(endpoint, name)
    route_refs = _endpoint_evidence(endpoint)
    action_refs = _dedupe(endpoint.get("frontend_action_evidence", []))
    client_refs = _dedupe(endpoint.get("frontend_api_evidence", []))
    trace = endpoint.get("backend_trace") or {}
    steps = []
    coverage_gaps = []

    if action_refs:
        steps.append(_make_step("User performs the evidenced frontend action",
            "The frontend action invokes its API-client operation.", None, action_refs))
    else:
        coverage_gaps.append("frontend action not identified")
        if client_refs:
            steps.append(_make_step("User or system trigger not identified",
                "A frontend API-client request is present, but its initiating UI action was not linked.", None, client_refs))
        else:
            steps.append(_make_step("Trigger not identified in analyzed frontend code",
                "No source-linked frontend action was found for this endpoint.", None, []))

    frontend_validation = _nearby_validation_evidence(source_map, action_refs)
    backend_refs = _all_backend_evidence(endpoint)
    backend_validation = _classified_evidence(source_map, backend_refs, _VALIDATION_RE,
        "Backend validation or input check")
    validation_refs = _dedupe(frontend_validation + backend_validation)
    if validation_refs:
        steps.append(_make_step("Provide input to the workflow",
            "Source contains the validation or input checks shown in the evidence.", None, validation_refs))
    else:
        coverage_gaps.append("explicit validation not identified")

    if client_refs:
        steps.append(_make_step("Submit the frontend API request",
            "The client sends the matched request to the backend endpoint.", api, client_refs))
    else:
        coverage_gaps.append("frontend API request not identified")
        steps.append(_make_step("API client connection not identified",
            "The endpoint is present, but no matching frontend request was found.", api, []))

    if route_refs:
        steps.append(_make_step("Backend receives the request",
            f"The route is registered as {api} in the analyzed backend source.", api, route_refs))
    else:
        coverage_gaps.append("backend route evidence missing")

    for controller in trace.get("controllers", []):
        steps.append(_make_step("Route dispatches to a request handler",
            f"The route is linked to handler {_humanize(controller.get('name'))}.", api,
            [controller.get("evidence")]))
    if not trace.get("controllers"):
        coverage_gaps.append("controller or route-handler connection not identified")

    for service in trace.get("services", []):
        steps.append(_make_step("Handler invokes backend logic",
            f"The handler calls service operation {_humanize(service.get('name'))}.", api,
            [service.get("evidence")]))
    if not trace.get("services"):
        coverage_gaps.append("service-layer connection not identified")

    auth_refs = _classified_evidence(source_map, backend_refs, _AUTH_RE,
        "Authentication or authorization reference")
    if auth_refs:
        steps.append(_make_step("Authentication and authorization references",
            "The linked source contains the authentication-related code shown here; the evidence indicates where it appears, not whether every reference is an access gate.",
            api, auth_refs))
    else:
        coverage_gaps.append("authentication or permission check not identified in linked route layers")

    affected_models, related_schema_relationships, schema_refs = [], [], []
    for operation in trace.get("database_operations", []):
        evidence_ref = operation.get("evidence")
        if evidence_ref:
            operation_model = operation.get("model_name")
            schema_evidence = operation.get("schema_evidence", [])
            schema_refs.extend(schema_evidence)
            if operation_model and operation_model not in affected_models:
                affected_models.append(operation_model)
            operation_name = _humanize(operation.get("name"))
            if operation.get("orm") == "prisma" and operation_model:
                action_text = f"The Prisma {operation_name} operation directly addresses model {operation_model}."
            else:
                action_text = f"The service performs the evidenced database operation: {operation_name}."
            steps.append(_make_step("Read or change application data",
                action_text, None, [evidence_ref] + schema_evidence))
            for relation in operation.get("model_relationships", []):
                identity = (relation.get("source_model"), relation.get("target_model"), relation.get("field"), relation.get("via_model"))
                if identity not in [item[0] for item in related_schema_relationships]:
                    related_schema_relationships.append((identity, relation))
    for _, relation in related_schema_relationships:
        schema_refs.extend(relation.get("evidence", []))
        steps.append(_make_step("Review a related Prisma schema relationship",
            f"The schema declares a {relation.get('cardinality', 'related')} relationship between "
            f"{relation.get('source_model')} and {relation.get('target_model')}" +
            (f" through {relation['via_model']}" if relation.get("via_model") else "") +
            ". The observed database operation does not by itself prove that related records were changed.",
            None, relation.get("evidence", [])))
    if not trace.get("database_operations"):
        coverage_gaps.append("database operation not identified")

    integration_refs = _classified_evidence(source_map, backend_refs, _INTEGRATION_RE,
        "External integration or notification reference")
    if integration_refs:
        steps.append(_make_step("Invoke an evidenced integration",
            "The linked backend source references the integration shown in the evidence.", None, integration_refs))

    success_refs = _classified_evidence(source_map, backend_refs, _SUCCESS_RE, "Success response reference")
    failure_refs = _classified_evidence(source_map, backend_refs, _FAILURE_RE, "Failure response or error handling reference")
    if success_refs:
        steps.append(_make_step("Return a success response",
            "The backend contains the success-response statement shown in the evidence.", None, success_refs))
    else:
        coverage_gaps.append("success response not identified")
    if failure_refs:
        steps.append(_make_step("Handle an error response",
            "The backend contains the error-handling statement shown in the evidence.", None, failure_refs))
    else:
        coverage_gaps.append("failure response not identified")

    if coverage_gaps:
        steps.append(_make_step("Unverified workflow stages",
            "The following stages were not confirmed by linked source evidence: " + "; ".join(coverage_gaps) + ".",
            None, []))

    evidence_refs = _dedupe(route_refs + action_refs + client_refs + validation_refs + schema_refs +
        [item.get("evidence") for layer in ("controllers", "services", "database_operations")
         for item in trace.get(layer, [])])
    required_gaps = {"frontend action not identified", "frontend API request not identified",
        "backend route evidence missing", "controller or route-handler connection not identified",
        "service-layer connection not identified"}
    evidence_status = "partial" if required_gaps.intersection(coverage_gaps) else "confirmed"
    gap_text = "; ".join(coverage_gaps)
    description = f"Evidence-backed trace for {api}."
    if affected_models:
        description += " Directly addressed Prisma models: " + ", ".join(affected_models) + "."
    if related_schema_relationships:
        description += " Related schema relationships are documented in the steps; the database call does not prove relation changes."
    if gap_text:
        description += f" Unverified or missing connections: {gap_text}."

    first_path = (action_refs[0].get("file_path") if action_refs else endpoint.get("file_path"))
    module = module_for_path(first_path, modules) if first_path else None
    return {"workflow_key": key, "name": name, "description": description,
        "trigger": action_refs[0].get("description", "Frontend trigger not identified; endpoint is available to API callers.") if action_refs else
            (f"Frontend client request to {api}; initiating action not identified." if client_refs else
             f"{api} can be invoked; no frontend trigger was identified."),
        "module_id": module.id if module else None, "evidence_status": evidence_status,
        "evidence": evidence_refs, "steps": steps, "resource": _resource_name(endpoint),
        "coverage_gaps": coverage_gaps, "affected_models": affected_models,
        "related_schema_relationships": [item[1] for item in related_schema_relationships]}


def _resource_name(endpoint):
    parts = [part for part in endpoint.get("path", "").split("/") if part and part != "api"]
    return next((part for part in parts if not part.startswith((':', '{'))), "application")


def _client_side_filter_workflows(files, modules):
    """Preserve explicitly evidenced UI-to-selector filtering workflows without path assumptions."""
    workflows = []
    selector_pattern = re.compile(
        r"\b(?:function\s+(select[A-Z][\w$]*)\s*\(|(?:const|let|var)\s+(select[A-Z][\w$]*)\s*=)", re.M)
    for selector_file in files:
        if not re.search(r"\.(?:filter|filterMap)\s*\(", selector_file.content):
            continue
        for selector_match in selector_pattern.finditer(selector_file.content):
            selector = selector_match.group(1) or selector_match.group(2)
            consumer_matches = []
            for consumer in files:
                if consumer.path == selector_file.path or selector not in consumer.content:
                    continue
                if not re.search(r"\b(?:set\w*Filter|on\w*Filter|onChange|onSelect|dispatch|filter)\b",
                        consumer.content, re.I):
                    continue
                for number, line in enumerate(consumer.content.splitlines(), start=1):
                    if selector in line or re.search(r"\b(?:set\w*Filter|on\w*Filter|onChange|onSelect)\b", line, re.I):
                        consumer_matches.append(evidence(consumer.path, number, number,
                            "UI filter action or selector invocation"))
            if not consumer_matches:
                continue
            selector_lines = [number for number, line in enumerate(selector_file.content.splitlines(), start=1)
                if re.search(r"\.(?:filter|filterMap)\s*\(", line)]
            selector_evidence = _evidence_for_lines(selector_file, selector_lines, "Client-side collection filter")
            if not selector_evidence:
                continue
            target = re.sub(r"^select", "", selector)
            title = _humanize(target) or "items"
            name = f"Filter {title.casefold()}"
            module = module_for_path(selector_file.path, modules)
            workflows.append({"workflow_key": slug(f"client-filter-{selector_file.path}-{selector}")[:190],
                "name": name, "description": f"The UI selects a filter and the client-side selector filters a collection. Evidence is present in {selector_file.path} and its consumer.",
                "trigger": "A user changes a visible collection filter.",
                "module_id": module.id if module else None, "evidence_status": "confirmed",
                "evidence": _dedupe(consumer_matches + selector_evidence),
                "steps": [
                    _make_step("Change the collection filter", "The frontend consumer handles the filter action and invokes the selector.",
                        None, consumer_matches),
                    _make_step("Compute the filtered collection", f"Selector {selector} applies the source-defined filter.",
                        None, selector_evidence),
                ], "resource": _resource_name({"path": selector_file.path})})
    return workflows


def analyze_workflows(files, modules, endpoints, features):
    """Return one generic, evidence-grounded trace per distinct API operation."""
    workflows, seen = [], set()
    for endpoint in endpoints:
        method = (endpoint.get("method") or "").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            continue
        identity = (method, endpoint.get("path"), endpoint.get("file_path"), endpoint.get("line_start"))
        if identity in seen:
            continue
        seen.add(identity)
        workflows.append(_trace_endpoint(files, modules, endpoint))
    workflows.extend(_client_side_filter_workflows(files, modules))
    return workflows
