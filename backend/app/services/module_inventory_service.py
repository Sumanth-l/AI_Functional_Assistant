"""Commit-scoped answers built from the repository's analyzed module records."""
import re

from ..models import FunctionalAnalysis, FunctionalFeature, RepositoryAnalysis, RepositoryModule


_NON_MODULE_SEGMENTS = {
    ".agents", ".claude", ".cursor", ".devin", ".git", "node_modules", "vendor",
    "migrations", "migration", "src", "app", "backend", "server", "frontend", "client",
    "web", "public", "config", "configs", "middleware", "utils", "utilities", "lib",
    "styles", "types", "tests", "test", "docs", "documentation", "scripts",
}
_GENERIC_MODULE_NAMES = {
    "repository root", "root", "backend", "src", "config", "configs", "middleware",
    "utils", "utilities", "frontend", "lib", "services", "styles", "types",
}


def _path_segments(value):
    return [segment.casefold() for segment in re.split(r"[/\\]+", str(value or "")) if segment]


def _is_application_module(module):
    key_segments = _path_segments(module.module_key)
    evidence = module.evidence_files or []
    paths = [entry if isinstance(entry, str) else entry.get("file_path", entry.get("path", ""))
        for entry in evidence if isinstance(entry, (str, dict))]
    all_segments = key_segments + [segment for path in paths for segment in _path_segments(path)]
    if any(segment in {".agents", ".claude", ".cursor", ".devin", ".git", "node_modules", "migrations", "migration"}
            for segment in all_segments):
        return False
    if module.name.casefold().strip() in _GENERIC_MODULE_NAMES:
        return False
    meaningful = [segment for segment in key_segments if segment not in _NON_MODULE_SEGMENTS]
    return bool(module.name and module.name.strip() and meaningful)


def get_module_inventory(repository, build):
    """Return verified module names/features for one exact analyzed snapshot.

    No embeddings or generated summaries are used. Repository, project, branch,
    commit, and linked analysis IDs are all constrained to the selected build.
    """
    analysis_query = RepositoryAnalysis.query.filter_by(
        id=build.technical_analysis_id,
        repository_import_id=repository.id,
        project_id=repository.project_id,
        commit_sha=build.commit_sha,
        branch_name=build.branch_name,
        status="completed",
    )
    technical = analysis_query.first() if build.technical_analysis_id else None
    if technical is None:
        return []

    functional = None
    if build.functional_analysis_id:
        functional = FunctionalAnalysis.query.filter_by(
            id=build.functional_analysis_id,
            repository_import_id=repository.id,
            project_id=repository.project_id,
            technical_analysis_id=technical.id,
            commit_sha=build.commit_sha,
            branch_name=build.branch_name,
            status="completed",
        ).first()

    modules = RepositoryModule.query.filter_by(
        analysis_id=technical.id,
        repository_import_id=repository.id,
        project_id=repository.project_id,
        commit_sha=build.commit_sha,
    ).order_by(RepositoryModule.name.asc(), RepositoryModule.module_key.asc()).all()
    features_by_module = {}
    if functional:
        features = FunctionalFeature.query.filter_by(
            analysis_id=functional.id,
            repository_import_id=repository.id,
            project_id=repository.project_id,
            commit_sha=build.commit_sha,
            evidence_status="confirmed",
        ).order_by(FunctionalFeature.name.asc()).all()
        for feature in features:
            if feature.module_id:
                features_by_module.setdefault(feature.module_id, []).append(feature)

    grouped = {}
    for module in modules:
        features = features_by_module.get(module.id, [])
        if not _is_application_module(module) and not features:
            continue
        key = re.sub(r"[^a-z0-9]+", " ", module.name.casefold()).strip()
        if not key:
            continue
        item = grouped.setdefault(key, {
            "name": module.name.strip(), "paths": set(), "features": set(), "module_ids": set(),
        })
        item["module_ids"].add(module.id)
        item["paths"].add(module.module_key)
        for feature in features:
            name = (feature.name or "").strip()
            # Feature names are source-backed identifiers. Skip generic API
            # operation labels that do not help explain a module's purpose.
            if name and name.casefold() not in {"single", "list", "get", "create", "update", "delete", "me"}:
                item["features"].add(name)
            item["paths"].update(
                str(ref.get("file_path") or ref.get("path"))
                for ref in (feature.evidence or []) if isinstance(ref, dict) and (ref.get("file_path") or ref.get("path"))
            )

    results = []
    for item in sorted(grouped.values(), key=lambda value: value["name"].casefold()):
        paths = sorted(item["paths"])
        features = sorted(item["features"], key=str.casefold)
        details = f"Verified analyzed features: {', '.join(features)}." if features else "No verified feature details were attached to this module."
        content = f"Analyzed application module: {item['name']}. {details}"
        if paths:
            content += f" Analysis evidence paths: {', '.join(paths[:12])}."
        results.append({
            "id": f"module-inventory:{','.join(map(str, sorted(item['module_ids'])))}",
            "repository_import_id": repository.id,
            "project_id": repository.project_id,
            "branch_name": build.branch_name,
            "commit_sha": build.commit_sha,
            "file_path": paths[0] if paths else None,
            "chunk_type": "module_inventory",
            "entity_name": item["name"],
            "original_content": content,
            "metadata": {"module_keys": paths, "verified_features": features},
            "evidence_strength": "sufficient",
            "evidence_gaps": [],
        })
    return results


def format_module_inventory_answer(module_evidence):
    """Render a concise list without inventing module responsibilities."""
    if not module_evidence:
        return "I couldn't find enough information in the analyzed application to identify its modules confidently."
    lines = []
    for item in module_evidence:
        features = (item.get("metadata") or {}).get("verified_features") or []
        suffix = f" — {', '.join(features)}" if features else ""
        lines.append(f"- **{item['entity_name']}**{suffix}")
    return "The analyzed application contains these modules:\n" + "\n".join(lines)
