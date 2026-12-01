"""Connect technical modules only when an import, router mount, or API call supports it."""
import re

from .feature_analysis_service import _frontend_api_evidence
from .functional_analysis_utils import evidence, module_for_path, resolve_relative_import


def analyze_module_relationships(files, modules, endpoints):
    file_paths = {row.path for row in files}
    edges = {}

    def add(source, target, kind, source_ref, target_ref=None):
        source_module = module_for_path(source, modules)
        target_module = module_for_path(target, modules)
        if not source_module or not target_module or source_module.id == target_module.id:
            return
        key = (source_module.id, target_module.id, kind)
        edge = edges.setdefault(key, {"source_module_id": source_module.id, "target_module_id": target_module.id,
            "relationship_type": kind, "evidence": []})
        edge["evidence"].append(source_ref)
        if target_ref:
            edge["evidence"].append(target_ref)

    for row in files:
        patterns = [
            re.compile(r"(?:import\s+(?:[^'\"]+\s+from\s+)?|export\s+[^'\"]+\s+from\s+|require\s*\(\s*)['\"](\.{1,2}/[^'\"]+)['\"]", re.M),
            re.compile(r"from\s+(['\"])(\.{1,2}/[^'\"]+)\1", re.M),
        ]
        imported_values = []
        for pattern_index, pattern in enumerate(patterns):
            for match in pattern.finditer(row.content):
                value = match.group(2) if pattern_index == 1 else match.group(1)
                imported_values.append((value, row.content[:match.start()].count("\n") + 1))
        for value, line_number in imported_values:
            target_path = resolve_relative_import(row.path, value, file_paths)
            if target_path:
                add(row.path, target_path, "imports", evidence(row.path, line_number, line_number, f"Relative import {value}"))

    for endpoint in endpoints:
        route_path = endpoint["file_path"]
        for mount in endpoint.get("mount_evidence", []):
            add(mount["file_path"], route_path, "mounts_api", mount,
                evidence(route_path, endpoint["line_start"], endpoint["line_end"], f"Mounted route {endpoint['method']} {endpoint['path']}"))
        for client_ref in _frontend_api_evidence(files, endpoint):
            add(client_ref["file_path"], route_path, "calls_api", client_ref,
                evidence(route_path, endpoint["line_start"], endpoint["line_end"], f"Backend endpoint {endpoint['method']} {endpoint['path']}"))

    for edge in edges.values():
        unique, seen = [], set()
        for item in edge["evidence"]:
            key = (item["file_path"], item["line_start"], item["line_end"], item.get("description"))
            if key not in seen:
                seen.add(key)
                unique.append(item)
        edge["evidence"] = unique
    return sorted(edges.values(), key=lambda edge: (edge["source_module_id"], edge["target_module_id"], edge["relationship_type"]))
