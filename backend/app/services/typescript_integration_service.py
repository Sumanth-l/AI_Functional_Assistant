"""Static TypeScript/JavaScript route, client-call, and backend-link tracing."""
import posixpath
import re

from .functional_analysis_utils import evidence


_SOURCE_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs")
_IMPORT_RE = re.compile(r"(?ms)^\s*import\s+(?!['\"])(.{1,600}?)\s+from\s*(['\"])([^'\"]+)\2")
_REQUIRE_RE = re.compile(r"\b(?:const|let|var)\s+(\w+)\s*=\s*require\s*\(\s*(['\"])([^'\"]+)\2\s*\)")
_DESTRUCTURED_REQUIRE_RE = re.compile(r"\b(?:const|let|var)\s*\{([^}]+)\}\s*=\s*require\s*\(\s*(['\"])([^'\"]+)\2\s*\)")
_REEXPORT_RE = re.compile(r"(?ms)\bexport\s*\{([^}]+)\}\s*from\s*(['\"])([^'\"]+)\2")
_EXPORT_ALL_RE = re.compile(r"\bexport\s*\*\s*from\s*(['\"])([^'\"]+)\1")
_MOUNT_RE = re.compile(r"\b[\w$.]+\.use\s*\(\s*(['\"])([^'\"]+)\1\s*,\s*([\w$]+)", re.S)
_ROUTE_RE = re.compile(r"\b(?:\w+\.)?(get|post|put|patch|delete|options|head)\s*(?:<[^>]*>)?\s*\(\s*(`[^`]*`|'[^']*'|\"[^\"]*\")", re.I)
_API_REQUEST_RE = re.compile(r"\bapiRequest\s*(?:<[^>]*>)?\s*\(\s*(`[^`]*`|'[^']*'|\"[^\"]*\")", re.I)
_FETCH_RE = re.compile(r"\bfetch\s*\(\s*(`[^`]*`|'[^']*'|\"[^\"]*\")", re.I)
_AXIOS_CONFIG_RE = re.compile(r"\b(?:axios|\w+Client|httpClient)\s*\(\s*\{(?P<config>[^}]{0,1200})\}", re.I | re.S)
_DB_OPERATION_RE = re.compile(
    r"\b(?:\w+\.\w+\.)?(?P<operation>findUnique|findFirst|findMany|findOne|findById|"
    r"findByIdAndUpdate|findByIdAndDelete|create|createMany|update|updateMany|upsert|delete|"
    r"deleteMany|save|insert|query|execute|select|transaction)\s*\(", re.I)


def _path_candidates(base):
    base = posixpath.normpath(base)
    return [base] + [base + suffix for suffix in _SOURCE_SUFFIXES] + [
        posixpath.join(base, "index" + suffix) for suffix in _SOURCE_SUFFIXES
    ]


def _resolve_path(files_by_path, importer, specifier):
    if not specifier.startswith("."):
        return None
    base = posixpath.normpath(posixpath.join(posixpath.dirname(importer), specifier))
    return next((path for path in _path_candidates(base) if path in files_by_path), None)


def _parse_named_bindings(value):
    bindings = {}
    clause = value.strip()
    if not clause:
        return bindings
    namespace = re.search(r"\*\s+as\s+([\w$]+)", clause)
    if namespace:
        bindings[namespace.group(1)] = "*"
    named = re.search(r"\{([^}]+)\}", clause)
    if named:
        for item in named.group(1).split(","):
            item = re.sub(r"^\s*type\s+", "", item.strip())
            if not item:
                continue
            imported, separator, local = item.partition(" as ")
            bindings[(local if separator else imported).strip()] = imported.strip()
    before_named = clause.split("{", 1)[0].strip().rstrip(",").strip()
    if before_named and not namespace:
        default_name = before_named.split(",", 1)[0].strip()
        if re.fullmatch(r"[\w$]+", default_name):
            bindings[default_name] = "default"
    return bindings


def _resolve_export_path(files_by_path, path, export_name, seen=None):
    """Follow TS/JS re-export barrels to the file that supplies the symbol."""
    seen = set(seen or ())
    if path in seen or path not in files_by_path:
        return None
    seen.add(path)
    content = files_by_path[path].content
    has_reexports = False
    for match in _REEXPORT_RE.finditer(content):
        has_reexports = True
        target = _resolve_path(files_by_path, path, match.group(3))
        if not target:
            continue
        for raw_item in match.group(1).split(","):
            item = raw_item.strip()
            if not item:
                continue
            imported, separator, exported = item.partition(" as ")
            imported = imported.strip()
            exported = exported.strip() if separator else imported
            if exported == export_name:
                return _resolve_export_path(files_by_path, target, imported, seen) or target
    for match in _EXPORT_ALL_RE.finditer(content):
        has_reexports = True
        target = _resolve_path(files_by_path, path, match.group(2))
        if target:
            resolved = _resolve_export_path(files_by_path, target, export_name, seen)
            if resolved:
                return resolved
    # CommonJS barrel form: module.exports = require('./routes') or exports.api = require(...).
    for match in _REQUIRE_RE.finditer(content):
        target = _resolve_path(files_by_path, path, match.group(3))
        if target and (not has_reexports or export_name in {"default", match.group(1)}):
            return _resolve_export_path(files_by_path, target, "default", seen) or target
    if has_reexports:
        return None
    return path


def _imports_for_file(files_by_path, path):
    row = files_by_path.get(path)
    if not row:
        return {}
    imports = {}
    for match in _IMPORT_RE.finditer(row.content):
        target = _resolve_path(files_by_path, path, match.group(3))
        if not target:
            continue
        for local, imported in _parse_named_bindings(match.group(1)).items():
            imports[local] = (target, imported)
    for match in _REQUIRE_RE.finditer(row.content):
        target = _resolve_path(files_by_path, path, match.group(3))
        if target:
            imports[match.group(1)] = (target, "default")
    for match in _DESTRUCTURED_REQUIRE_RE.finditer(row.content):
        target = _resolve_path(files_by_path, path, match.group(3))
        if target:
            for raw_item in match.group(1).split(","):
                imported, separator, local = raw_item.strip().partition(":")
                imports[(local if separator else imported).strip()] = (target, imported.strip())
    return imports


def _import_target(files_by_path, importer, local_name):
    binding = _imports_for_file(files_by_path, importer).get(local_name)
    if not binding:
        return None
    target, imported_name = binding
    return _resolve_export_path(files_by_path, target, imported_name) or target


def _join_prefix(prefix, child):
    segments = [value.strip("/") for value in (prefix, child) if value and value.strip("/")]
    return "/" + "/".join(segments) if segments else ""


def resolve_router_mounts(files):
    """Return each route module's effective mount prefix and evidence chain."""
    files_by_path = {row.path: row for row in files}
    edges = []
    for row in files:
        for match in _MOUNT_RE.finditer(row.content):
            target = _import_target(files_by_path, row.path, match.group(3))
            if not target:
                continue
            line = row.content[:match.start()].count("\n") + 1
            edges.append({"parent": row.path, "target": target, "prefix": match.group(2).rstrip("/"),
                "evidence": evidence(row.path, line, line, "TypeScript/JavaScript router mount")})
    targets = {edge["target"] for edge in edges}
    roots = sorted({edge["parent"] for edge in edges if edge["parent"] not in targets})
    if not roots:
        roots = sorted({edge["parent"] for edge in edges})
    mounts = {}

    def visit(parent, prefix, evidence_chain, ancestry):
        if parent in ancestry:
            return
        next_ancestry = ancestry | {parent}
        for edge in edges:
            if edge["parent"] != parent:
                continue
            full_prefix = _join_prefix(prefix, edge["prefix"])
            chain = evidence_chain + [edge["evidence"]]
            mounts.setdefault(edge["target"], []).append({"prefix": full_prefix, "evidence": chain})
            visit(edge["target"], full_prefix, chain, next_ancestry)

    for root in roots:
        visit(root, "", [], set())
    # Include direct mounts when a module graph has a cycle or no root was found.
    for edge in edges:
        mounts.setdefault(edge["target"], [{"prefix": edge["prefix"], "evidence": [edge["evidence"]]}])
    for path, entries in list(mounts.items()):
        unique, seen = [], set()
        for item in entries:
            key = (item["prefix"], tuple((ev["file_path"], ev["line_start"]) for ev in item["evidence"]))
            if key not in seen:
                unique.append(item)
                seen.add(key)
        mounts[path] = unique
    return mounts


def _unquote(value):
    value = (value or "").strip()
    if len(value) >= 2 and value[0] in "'\"`" and value[-1] == value[0]:
        return value[1:-1]
    return value


def normalize_api_path(value):
    path = _unquote(value).strip()
    if "?" in path:
        path = path.split("?", 1)[0]
    path = re.sub(r"\$\{[^}]*\}|\{[^}]*\}", ":param", path)
    path = re.sub(r"\$\{?encodeURIComponent\([^)]*\)\}?", ":param", path)
    if re.match(r"^https?://", path, re.I):
        path = re.sub(r"^https?://[^/]+", "", path, flags=re.I)
    if not path.startswith("/"):
        match = re.search(r"/(?:api/)?[A-Za-z0-9_./:$-]*", path)
        if match:
            path = match.group(0)
    path = re.sub(r"/{2,}", "/", path).rstrip("/") or "/"
    return path


def api_paths_match(left, right):
    left_parts = normalize_api_path(left).strip("/").split("/")
    right_parts = normalize_api_path(right).strip("/").split("/")
    if left_parts == [""] or right_parts == [""]:
        return left_parts == right_parts
    if len(left_parts) != len(right_parts):
        return False
    return all(a == b or a.startswith(":") or b.startswith(":") for a, b in zip(left_parts, right_parts))


def _http_method(options, default="GET"):
    match = re.search(r"\bmethod\s*:\s*(['\"])([A-Za-z]+)\1", options or "", re.I)
    return match.group(2).upper() if match else default


def _call_arguments(content, call_start):
    opening = content.find("(", call_start)
    if opening < 0:
        return ""
    depth, quote, escaped = 0, None, False
    for index in range(opening, len(content)):
        char = content[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return content[opening + 1:index]
    return content[opening + 1:]


def _client_wrapper_method(content, offset):
    prefix = content[max(0, offset - 1200):offset]
    properties = list(re.finditer(
        r"\b([\w$]+)\s*:\s*(?:async\s*)?(?:\([^;{}]*?\)|[\w$]+)\s*=>", prefix, re.S))
    if properties:
        return properties[-1].group(1)
    functions = list(re.finditer(r"\bfunction\s+([\w$]+)\s*\(|\b(?:const|let|var)\s+([\w$]+)\s*=", prefix))
    if functions:
        return functions[-1].group(1) or functions[-1].group(2)
    return None


def extract_frontend_api_calls(files):
    """Find common request wrappers and preserve their source line evidence."""
    calls = []
    for row in files:
        patterns = [
            (_ROUTE_RE, "method"),
            (_API_REQUEST_RE, "api_request"),
            (_FETCH_RE, "fetch"),
        ]
        for pattern, kind in patterns:
            for match in pattern.finditer(row.content):
                start = match.start()
                options = _call_arguments(row.content, start) if kind != "method" else ""
                if kind == "method":
                    method = match.group(1).upper()
                    receiver = row.content[max(0, start - 50):start]
                    if re.search(r"\b(?:router|app|server|express)\s*\.\s*$", receiver, re.I):
                        continue
                else:
                    method = _http_method(options)
                raw_url = match.group(2) if kind == "method" else match.group(1)
                line = row.content[:start].count("\n") + 1
                calls.append({"method": method, "path": normalize_api_path(raw_url),
                    "file_path": row.path, "line_start": line, "line_end": line,
                    "evidence": evidence(row.path, line, line, f"Frontend {method} API request"),
                    "request_kind": kind, "client_method": _client_wrapper_method(row.content, start)})
        for match in _AXIOS_CONFIG_RE.finditer(row.content):
            config = match.group("config")
            url = re.search(r"\b(?:url|baseURL)\s*:\s*(`[^`]*`|'[^']*'|\"[^\"]*\")", config, re.I)
            if not url:
                continue
            method = _http_method(config)
            line = row.content[:match.start()].count("\n") + 1
            calls.append({"method": method, "path": normalize_api_path(url.group(1)),
                "file_path": row.path, "line_start": line, "line_end": line,
                "evidence": evidence(row.path, line, line, f"Frontend {method} API request"),
                "request_kind": "axios_config", "client_method": _client_wrapper_method(row.content, match.start())})
    unique, seen = [], set()
    for call in calls:
        key = (call["method"], call["path"], call["file_path"], call["line_start"])
        if key not in seen:
            unique.append(call)
            seen.add(key)
    return unique


def frontend_api_evidence(files, endpoint):
    method = endpoint["method"].upper()
    path = endpoint["path"]
    return [call["evidence"] for call in extract_frontend_api_calls(files)
        if call["method"] == method and api_paths_match(call["path"], path)]


def frontend_action_evidence(files, endpoint):
    """Link API-client wrapper functions to the frontend modules that invoke them."""
    files_by_path = {row.path: row for row in files}
    actions = []
    for call in extract_frontend_api_calls(files):
        if call["method"] != endpoint["method"].upper() or not api_paths_match(call["path"], endpoint["path"]):
            continue
        method_name = call.get("client_method")
        if not method_name:
            continue
        for consumer in files:
            if consumer.path == call["file_path"]:
                continue
            for local_name, (target, imported_name) in _imports_for_file(files_by_path, consumer.path).items():
                resolved = _resolve_export_path(files_by_path, target, imported_name) or target
                if resolved != call["file_path"]:
                    continue
                method_call = re.search(rf"\b{re.escape(local_name)}\s*(?:\?\.)?\.\s*{re.escape(method_name)}\s*\(", consumer.content)
                if not method_call and imported_name == method_name:
                    method_call = re.search(rf"\b{re.escape(local_name)}\s*\(", consumer.content)
                if method_call:
                    line = consumer.content[:method_call.start()].count("\n") + 1
                    actions.append(evidence(consumer.path, line, line,
                        f"Frontend action invokes API client operation: {method_name}"))
    unique, seen = [], set()
    for item in actions:
        key = (item["file_path"], item["line_start"], item["line_end"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _entity_name(entity):
    return getattr(entity, "name", "") or ""


def _entity_type(entity):
    return getattr(entity, "entity_type", "") or ""


def _find_entity(entities, path, symbol):
    matches = [item for item in entities if getattr(item, "file_path", None) == path
        and _entity_name(item).split(".")[-1].casefold() == symbol.casefold()
        and _entity_type(item) in {"controller", "service", "method", "function", "class"}]
    if matches:
        return min(matches, key=lambda item: (getattr(item, "line_end", 10**9) - getattr(item, "line_start", 1),
            getattr(item, "line_start", 1)))
    return None


def _source_evidence_for_entity(row, entity, description):
    if entity:
        return evidence(row.path, entity.line_start, entity.line_end, description)
    return None


def trace_backend_layers(files, endpoint, entities):
    """Trace imported route handlers through controller/service calls to DB calls."""
    files_by_path = {row.path: row for row in files}
    route_file = files_by_path.get(endpoint["file_path"])
    if not route_file:
        return {"controllers": [], "services": [], "database_operations": []}
    lines = route_file.content.splitlines()
    start, end = max(1, endpoint["line_start"]), max(endpoint["line_start"], endpoint["line_end"])
    route_source = "\n".join(lines[start - 1:end])
    route_call = re.search(r"\b(?:\w+\.)?(?:get|post|put|patch|delete|route)\s*\([\s\S]*?['\"]([^'\"]+)['\"][\s\S]*?[, ]([\w$]+)\.([\w$]+)", route_source, re.I)
    handler_refs = []
    if route_call:
        handler_refs.append((route_call.group(2), route_call.group(3)))
    if not handler_refs:
        # Also support named handlers passed directly, such as router.get('/x', getX).
        match = re.search(r"\b(?:get|post|put|patch|delete)\s*\([\s\S]*?['\"][^'\"]+['\"][\s\S]*?,\s*([\w$]+)\s*[,)]", route_source, re.I)
        if match:
            handler_refs.append((match.group(1), ""))

    controllers, services, database_operations = [], [], []
    route_imports = _imports_for_file(files_by_path, route_file.path)
    visited = set()
    for alias, method in handler_refs:
        binding = route_imports.get(alias)
        if not binding:
            continue
        controller_path = _resolve_export_path(files_by_path, binding[0], binding[1]) or binding[0]
        controller_entity = _find_entity(entities, controller_path, method or binding[1])
        controller_row = files_by_path.get(controller_path)
        if not controller_row:
            continue
        controller_symbol = method or binding[1]
        controller_item = _source_evidence_for_entity(controller_row, controller_entity,
            f"Backend request handler: {controller_symbol}")
        if controller_item:
            controllers.append({"name": controller_symbol, "file_path": controller_path, "evidence": controller_item})
        if not controller_entity:
            continue
        key = (controller_path, controller_entity.line_start, controller_entity.line_end)
        if key in visited:
            continue
        visited.add(key)
        body = "\n".join(controller_row.content.splitlines()[controller_entity.line_start - 1:controller_entity.line_end])
        imported_services = _imports_for_file(files_by_path, controller_path)
        for called_alias, called_symbol in re.findall(r"\b([\w$]+)\.([\w$]+)\s*\(", body):
            service_binding = imported_services.get(called_alias)
            if not service_binding:
                continue
            service_path = _resolve_export_path(files_by_path, service_binding[0], service_binding[1]) or service_binding[0]
            service_row = files_by_path.get(service_path)
            if not service_row:
                continue
            service_entity = _find_entity(entities, service_path, called_symbol)
            service_item = _source_evidence_for_entity(service_row, service_entity,
                f"Backend service operation: {called_symbol}")
            if not service_item:
                continue
            services.append({"name": called_symbol, "file_path": service_path, "evidence": service_item})
            service_body = "\n".join(service_row.content.splitlines()[service_entity.line_start - 1:service_entity.line_end])
            for line_number, line in enumerate(service_body.splitlines(), start=service_entity.line_start):
                operation = _DB_OPERATION_RE.search(line)
                if operation:
                    database_operations.append({"name": operation.group("operation"), "file_path": service_path,
                        "evidence": evidence(service_path, line_number, line_number,
                            f"Database operation: {operation.group('operation')}")})
    def unique(items):
        found, seen = [], set()
        for item in items:
            ev = item["evidence"]
            key = (item.get("name"), item["file_path"], ev["line_start"], ev["line_end"])
            if key not in seen:
                seen.add(key)
                found.append(item)
        return found
    return {"controllers": unique(controllers), "services": unique(services),
        "database_operations": unique(database_operations)}
