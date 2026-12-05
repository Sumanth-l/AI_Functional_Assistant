"""Structured, commit-scoped evidence for broad application questions."""
import os
import re

from ..models import (BusinessRule, FunctionalAnalysis, FunctionalFeature, FunctionalUserRole,
    FunctionalModuleRelationship, FunctionalWorkflow, ImportedRepositoryFile, RepositoryAnalysis, RepositoryModule)
from .chunking_service import estimate_tokens
from .module_inventory_service import _is_application_module


_EXCLUDED_PATH_PARTS = {".agents", ".claude", ".cursor", ".devin", ".git", "node_modules", ".venv", "venv"}


def _refs(value):
    refs = []
    for item in value or []:
        if not isinstance(item, dict):
            continue
        path = item.get("file_path") or item.get("path")
        if not path:
            continue
        refs.append({"file_path": str(path),
            "start_line": item.get("line_start", item.get("start_line")),
            "end_line": item.get("line_end", item.get("end_line"))})
    return refs


def _item(*, kind, title, content, refs=None, status="confirmed", confidence=None,
          module_id=None, gaps=None, metadata=None, repository=None, build=None):
    refs = refs or []
    primary = refs[0] if refs else {}
    strength = "strong" if status == "confirmed" and (confidence is None or confidence >= 0.75) else "partial"
    evidence_gaps = list(gaps or [])
    if not refs:
        evidence_gaps.append("The analysis record has no file-and-line citation attached.")
    record_metadata = {"evidence_status": status, "confidence": confidence,
        "source_references": refs, **(metadata or {})}
    return {"id": f"analysis:{kind}:{title}:{primary.get('file_path', '')}:{primary.get('start_line', '')}",
        "repository_import_id": repository.id, "project_id": repository.project_id,
        "branch_name": build.branch_name, "commit_sha": build.commit_sha,
        "file_path": primary.get("file_path"), "start_line": primary.get("start_line"),
        "end_line": primary.get("end_line"), "chunk_type": kind, "entity_name": title,
        "original_content": content, "metadata": record_metadata,
        "evidence_status": status, "evidence_strength": strength, "evidence_gaps": evidence_gaps,
        "module_id": module_id}


def _in_scope(query, repository, build):
    return query.filter_by(repository_import_id=repository.id, project_id=repository.project_id,
        commit_sha=build.commit_sha)


def _has_test_file(paths):
    return any("test" in os.path.basename(path).casefold() or "/tests/" in f"/{path.casefold()}" for path in paths)


def _signals(repository, build, technical, functional, features, workflows, imported_paths):
    signals = []
    caveat = "This is not found in the analyzed imported files; ingestion filters, size limits, and unsupported file types can hide relevant files."
    for workflow in workflows:
        if (workflow.evidence_status or "").casefold() not in {"confirmed", "complete", "completed"}:
            refs = _refs(workflow.evidence)
            signals.append(_item(kind="workflow", title=f"Workflow trace gap: {workflow.name}",
                content=f"The analyzed workflow '{workflow.name}' is marked {workflow.evidence_status or 'incomplete'}. Its trace may be incomplete.",
                refs=refs, status="partial", module_id=workflow.module_id,
                gaps=["Workflow analysis marks this trace incomplete."], metadata={"signal_type": "incomplete_workflow"},
                repository=repository, build=build))
    for feature in features:
        confidence = float(feature.confidence or 0)
        if feature.evidence_status != "confirmed" or confidence < 0.75:
            refs = _refs(feature.evidence)
            signals.append(_item(kind="feature", title=f"Feature evidence gap: {feature.name}",
                content=f"The analyzed feature '{feature.name}' has evidence status {feature.evidence_status} and confidence {confidence:.2f}; verify this area before relying on it.",
                refs=refs, status="partial", confidence=confidence, module_id=feature.module_id,
                gaps=["The feature is not fully confirmed by the analysis."], metadata={"signal_type": "low_confidence_feature"},
                repository=repository, build=build))
        if (feature.user_actions or feature.frontend_components) and not feature.validations:
            refs = _refs(feature.evidence)
            signals.append(_item(kind="feature", title=f"Validation coverage not recorded: {feature.name}",
                content=f"No validation evidence is recorded for the analyzed feature '{feature.name}'. This means validation was not identified in the analysis, not that validation is absent from the application.",
                refs=refs, status="partial", confidence=confidence, module_id=feature.module_id,
                gaps=["Feature record has no validations attached."], metadata={"signal_type": "validation_not_recorded"},
                repository=repository, build=build))

    for result in (technical.file_results or []):
        if result.get("status") in {"failed", "error", "parse_failed"}:
            path = result.get("file_path")
            signals.append(_item(kind="analysis_summary", title=f"File analysis failure: {path or 'unknown file'}",
                content=f"The static analysis stage did not fully analyze {path or 'a file'}: {result.get('error') or 'the parser reported a failure'}.",
                refs=[{"file_path": path}] if path else [], status="partial",
                gaps=["This file may contain additional structure that was not extracted."],
                metadata={"signal_type": "parse_failure"}, repository=repository, build=build))

    files = _in_scope(ImportedRepositoryFile.query, repository, build).all()
    paths = [item.path for item in files if item.path]
    if not _has_test_file(paths):
        signals.append(_item(kind="analysis_summary", title="Test files not found in analyzed files",
            content=f"No test files were found in the imported file inventory for commit {build.commit_sha[:12]}. {caveat}",
            status="partial", gaps=[caveat], metadata={"signal_type": "capability_not_found",
                "inventory_source": "imported_repository_files", "sample_imported_paths": paths[:20]},
            repository=repository, build=build))
    ci_markers = (".github/workflows/", ".gitlab-ci.yml", ".circleci/config.yml", "azure-pipelines.yml", "jenkinsfile")
    if not any(any(marker in path.casefold() for marker in ci_markers) for path in paths):
        signals.append(_item(kind="analysis_summary", title="CI configuration not found in analyzed files",
            content=f"No recognized CI configuration file was found in the imported file inventory for commit {build.commit_sha[:12]}. {caveat}",
            status="partial", gaps=[caveat], metadata={"signal_type": "capability_not_found",
                "inventory_source": "imported_repository_files", "sample_imported_paths": paths[:20]},
            repository=repository, build=build))
    container_markers = {"dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"}
    if not any(os.path.basename(path).casefold() in container_markers for path in paths):
        signals.append(_item(kind="analysis_summary", title="Container configuration not found in analyzed files",
            content=f"No Docker or Compose configuration was found in the imported file inventory for commit {build.commit_sha[:12]}. {caveat}",
            status="partial", gaps=[caveat], metadata={"signal_type": "capability_not_found",
                "inventory_source": "imported_repository_files", "sample_imported_paths": paths[:20]},
            repository=repository, build=build))
    auth_features = [feature for feature in features if re.search(r"\b(auth|account|password|credential)\b",
        f"{feature.name} {feature.description}", re.I)]
    if auth_features:
        auth_text = " ".join(f"{feature.name} {feature.description}" for feature in auth_features).casefold()
        auth_refs = [ref for feature in auth_features for ref in _refs(feature.evidence)]
        for label, terms in (("Password recovery", ("password reset", "forgot password", "reset password")),
                             ("Email verification", ("email verification", "verify email", "email verified"))):
            if not any(term in auth_text for term in terms):
                signals.append(_item(kind="analysis_summary", title=f"{label} not found in analyzed authentication features",
                    content=f"{label} was not found in the analyzed authentication-related features for commit {build.commit_sha[:12]}. {caveat}",
                    refs=auth_refs, status="partial", gaps=[caveat],
                    metadata={"signal_type": "capability_not_found", "inventory_source": "functional_features",
                        "examined_feature_ids": [feature.id for feature in auth_features]},
                    repository=repository, build=build))
    ops_terms = ("logging", "logger", "exception", "error handling", "error_handler")
    if not any(any(term in path.casefold() for term in ops_terms) for path in paths):
        signals.append(_item(kind="analysis_summary", title="Logging or error-handling module not identified",
            content=f"No dedicated logging or error-handling file was identified in the imported file inventory for commit {build.commit_sha[:12]}. This does not establish that logging or error handling is absent. {caveat}",
            status="partial", gaps=[caveat], metadata={"signal_type": "capability_not_found",
                "inventory_source": "imported_repository_files", "sample_imported_paths": paths[:20]},
            repository=repository, build=build))
    return signals


def get_application_context(repository, build, *, max_items=12, max_tokens=1800, include_signals=False,
                           min_modules=3, aggregate_signals=False):
    """Create diverse evidence from stored analysis for exactly one build snapshot."""
    technical_analysis_id = getattr(build, "technical_analysis_id", None)
    if not technical_analysis_id:
        return []
    technical = RepositoryAnalysis.query.filter_by(id=technical_analysis_id,
        repository_import_id=repository.id, project_id=repository.project_id,
        branch_name=build.branch_name, commit_sha=build.commit_sha, status="completed").first()
    if not technical:
        return []
    functional = None
    if getattr(build, "functional_analysis_id", None):
        functional = FunctionalAnalysis.query.filter_by(id=build.functional_analysis_id,
            repository_import_id=repository.id, project_id=repository.project_id,
            technical_analysis_id=technical.id, branch_name=build.branch_name,
            commit_sha=build.commit_sha, status="completed").first()

    modules = _in_scope(RepositoryModule.query, repository, build).filter_by(analysis_id=technical.id).order_by(RepositoryModule.name.asc()).all()
    modules = [module for module in modules if _is_application_module(module)]
    valid_module_ids = {module.id for module in modules}
    items = []
    overview = (functional.overview_json or {}) if functional else {}
    purpose = (functional.application_purpose or "").strip() if functional else ""
    if purpose or overview:
        refs = _refs(overview.get("evidence") if isinstance(overview, dict) else [])
        overview_text = purpose or str(overview.get("summary") or overview.get("description") or "")
        if overview_text:
            items.append(_item(kind="analysis_summary", title="Application overview",
                content=f"Application purpose: {overview_text}", refs=refs, status="confirmed" if refs else "partial",
                gaps=[] if refs else ["Overview summary is stored, but has no file-and-line evidence reference."],
                metadata={"signal_type": "application_overview"}, repository=repository, build=build))
    if technical.technologies:
        technologies = technical.technologies if isinstance(technical.technologies, list) else [technical.technologies]
        for technology in technologies:
            if isinstance(technology, dict):
                name = technology.get("name") or technology.get("technology") or "Technology"
                desc = technology.get("evidence") or technology.get("description") or "Detected by repository analysis."
                refs = _refs([technology])
            else:
                name, desc, refs = str(technology), "Detected by repository analysis.", []
            items.append(_item(kind="analysis_summary", title=f"Technology: {name}", content=f"{name}: {desc}",
                refs=refs, status="confirmed" if refs else "partial", metadata={"signal_type": "technology"},
                repository=repository, build=build))

    functional_scope = _in_scope(FunctionalFeature.query, repository, build)
    features = functional_scope.filter_by(analysis_id=functional.id).order_by(FunctionalFeature.module_id, FunctionalFeature.name).all() if functional else []
    features = [feature for feature in features if feature.module_id is None or feature.module_id in valid_module_ids]
    if functional:
        roles = _in_scope(FunctionalUserRole.query, repository, build).filter_by(analysis_id=functional.id).order_by(FunctionalUserRole.role_name).all()
        rules = _in_scope(BusinessRule.query, repository, build).filter_by(analysis_id=functional.id).order_by(BusinessRule.name).all()
        workflows = _in_scope(FunctionalWorkflow.query, repository, build).filter_by(analysis_id=functional.id).order_by(FunctionalWorkflow.name).all()
        relationships = _in_scope(FunctionalModuleRelationship.query, repository, build).filter_by(analysis_id=functional.id).all()
        relationships = [item for item in relationships if item.source_module_id in valid_module_ids
            and item.target_module_id in valid_module_ids]
    else:
        roles, rules, workflows, relationships = [], [], [], []

    module_names = {module.id: module.name for module in modules}
    # Breadth first: one record from each module before additional records.
    grouped_features = {}
    for feature in features:
        module_label = module_names.get(feature.module_id, "Unassigned module")
        grouped_features.setdefault(module_label.casefold(), []).append(feature)
    ordered_features = []
    module_ids = list(grouped_features)
    index = 0
    while any(index < len(grouped_features[key]) for key in module_ids):
        for key in module_ids:
            if index < len(grouped_features[key]):
                ordered_features.append(grouped_features[key][index])
        index += 1
    for feature in ordered_features:
        refs = _refs(feature.evidence)
        module_name = module_names.get(feature.module_id, "Unassigned module")
        content = f"Feature: {feature.name}. Module: {module_name}. {feature.description}"
        if feature.user_actions:
            content += " User actions: " + "; ".join(map(str, feature.user_actions)) + "."
        if feature.validations:
            content += " Recorded validations: " + "; ".join(map(str, feature.validations)) + "."
        items.append(_item(kind="feature", title=feature.name, content=content, refs=refs,
            status=feature.evidence_status, confidence=float(feature.confidence or 0), module_id=feature.module_id,
            gaps=[] if feature.evidence_status == "confirmed" else ["Feature is marked as not fully confirmed."],
            metadata={"module_name": module_name, "signal_type": "feature"}, repository=repository, build=build))
    for module in modules:
        refs = [{"file_path": str(entry if isinstance(entry, str) else entry.get("file_path") or entry.get("path")),
            "start_line": entry.get("line_start") if isinstance(entry, dict) else None,
            "end_line": entry.get("line_end") if isinstance(entry, dict) else None}
            for entry in (module.evidence_files or []) if isinstance(entry, (str, dict)) and
            (isinstance(entry, str) or entry.get("file_path") or entry.get("path"))]
        items.append(_item(kind="analysis_summary", title=f"Module: {module.name}",
            content=f"Analyzed module: {module.name}. Source files recorded: {', '.join(ref['file_path'] for ref in refs[:8]) or 'no source paths recorded'}.",
            refs=refs, status="confirmed" if refs else "partial", module_id=module.id,
            metadata={"module_name": module.name, "signal_type": "module"}, repository=repository, build=build))
    for relationship in relationships:
        source = relationship.source_module.name if relationship.source_module else "Unknown module"
        target = relationship.target_module.name if relationship.target_module else "Unknown module"
        refs = _refs(relationship.evidence)
        items.append(_item(kind="analysis_summary", title=f"Module relationship: {source} → {target}",
            content=f"Recorded module relationship: {source} {relationship.relationship_type} {target}.",
            refs=refs, status="confirmed" if refs else "partial", module_id=relationship.source_module_id,
            gaps=[] if refs else ["Relationship record has no source reference."],
            metadata={"module_name": source, "related_module": target, "signal_type": "module_relationship"},
            repository=repository, build=build))
    for role in roles:
        items.append(_item(kind="user_role", title=role.role_name,
            content=f"User role: {role.role_name}. {role.description} Permissions recorded: {', '.join(map(str, role.permissions or [])) or 'none recorded'}.",
            refs=_refs(role.evidence), status=role.evidence_status,
            gaps=[] if role.evidence_status == "confirmed" else ["Role evidence is not confirmed."],
            metadata={"signal_type": "user_role"}, repository=repository, build=build))
    for rule in rules:
        items.append(_item(kind="rule", title=rule.name,
            content=f"Business rule: {rule.name}. {rule.description}", refs=_refs(rule.evidence),
            status=rule.evidence_status, confidence=float(rule.confidence or 0), module_id=rule.module_id,
            metadata={"signal_type": "business_rule", "rule_type": rule.rule_type}, repository=repository, build=build))
    for workflow in workflows:
        steps = list(workflow.steps or [])
        step_text = " ".join(f"Step {step.step_order}: {step.actor_action} — {step.system_action}" for step in steps)
        refs = _refs(workflow.evidence)
        for step in steps:
            refs.extend(_refs(step.evidence))
        items.append(_item(kind="workflow", title=workflow.name,
            content=f"Workflow: {workflow.name}. Trigger: {workflow.trigger}. {workflow.description} {step_text}".strip(),
            refs=refs, status=workflow.evidence_status, module_id=workflow.module_id,
            gaps=[] if workflow.evidence_status == "confirmed" else ["Workflow trace is marked incomplete."],
            metadata={"module_name": module_names.get(workflow.module_id), "signal_type": "workflow",
                "step_count": len(steps)}, repository=repository, build=build))

    if include_signals:
        items.extend(_signals(repository, build, technical, functional, features, workflows, []))

    # Select one evidence item per module before adding second items or generic
    # technology notes. This keeps a broad answer from repeating one feature.
    output, tokens = [], 0
    seen_module_feature = set()
    selected_ids = set()
    overview_items = [item for item in items if item.get("metadata", {}).get("signal_type") == "application_overview"]
    module_items = {}
    for item in items:
        module_id = item.get("module_id")
        if module_id is not None and item not in overview_items:
            module_label = ((item.get("metadata") or {}).get("module_name") or module_names.get(module_id) or str(module_id)).casefold()
            module_items.setdefault(module_label, []).append(item)
    module_priority = {"feature": 0, "workflow": 1, "analysis_summary": 2, "rule": 3, "user_role": 4}
    breadth_items = []
    for module_id in sorted(module_items):
        choice = min(module_items[module_id], key=lambda item: module_priority.get(item.get("chunk_type"), 5))
        breadth_items.append(choice)
        selected_ids.add(id(choice))
    signals = [item for item in items if (item.get("metadata") or {}).get("signal_type") in {
        "incomplete_workflow", "low_confidence_feature", "validation_not_recorded", "parse_failure", "capability_not_found"}]
    remainder = [item for item in items if id(item) not in selected_ids and item not in overview_items]
    remainder.sort(key=lambda item: (0 if (item.get("metadata") or {}).get("signal_type") in {
        "incomplete_workflow", "low_confidence_feature", "parse_failure", "validation_not_recorded"} else 1,
        module_priority.get(item.get("chunk_type"), 5),
        (item.get("metadata") or {}).get("module_name", "").casefold()))
    prioritized = overview_items[:1] + breadth_items + remainder
    if include_signals:
        signal_ids = {id(item) for item in signals}
        signal_priority = {"incomplete_workflow": 0, "low_confidence_feature": 1,
            "parse_failure": 2, "validation_not_recorded": 3, "capability_not_found": 4}
        signals.sort(key=lambda item: signal_priority.get((item.get("metadata") or {}).get("signal_type"), 5))
        signals_by_kind = {}
        for signal in signals:
            signals_by_kind.setdefault((signal.get("metadata") or {}).get("signal_type"), signal)
        signals = list(signals_by_kind.values())
        # Reserve room for gaps/signals while keeping the first structured items
        # spread across modules. Without this quota a large module inventory can
        # consume the entire structured portion of an enhancement answer.
        module_quota = min(max(1, int(min_modules)), max(1, int(max_items) - 2))
        selected_modules = breadth_items[:module_quota]
        signal_items = signals[:5]
        if aggregate_signals and signal_items:
            references = [reference for signal in signal_items
                for reference in (signal.get("metadata") or {}).get("source_references", [])]
            signal_text = "\n".join(f"- {signal['entity_name']}: {signal['original_content']}"
                for signal in signal_items)
            signal_group = _item(kind="analysis_summary", title="Evidence-based enhancement signals",
                content=signal_text, refs=references, status="partial",
                gaps=list(dict.fromkeys(gap for signal in signal_items for gap in (signal.get("evidence_gaps") or []))),
                metadata={"signal_type": "enhancement_signals", "signals":[{
                    "signal_type": (signal.get("metadata") or {}).get("signal_type"),
                    "title": signal.get("entity_name"),
                    "source_references": (signal.get("metadata") or {}).get("source_references", []),
                    "evidence_gaps": signal.get("evidence_gaps", [])} for signal in signal_items]},
                repository=repository, build=build)
            prioritized = overview_items[:1] + selected_modules + [signal_group] + [item for item in prioritized
                if id(item) not in signal_ids and item not in overview_items and item not in breadth_items]
        else:
            signal_quota = max(1, min(5, int(max_items) - len(overview_items[:1]) - len(selected_modules)))
            prioritized = overview_items[:1] + selected_modules + signals[:signal_quota] + [item for item in prioritized
                if id(item) not in signal_ids and item not in overview_items and item not in breadth_items]
    # Skip noisy unsupported helper paths and exclude low-quality duplicates by identity.
    for item in prioritized:
        path = item.get("file_path") or ""
        if any(part in _EXCLUDED_PATH_PARTS for part in path.replace("\\", "/").casefold().split("/")):
            continue
        key = (item.get("module_id"), item.get("chunk_type"), item.get("entity_name"))
        module_label = ((item.get("metadata") or {}).get("module_name") or module_names.get(item.get("module_id")) or "").casefold()
        module_identity = module_label or str(item.get("module_id"))
        if key in seen_module_feature:
            continue
        seen_module_feature.add(key)
        signal_type = (item.get("metadata") or {}).get("signal_type")
        if module_identity != "None" and item.get("module_id") is not None and signal_type not in {
                "incomplete_workflow", "low_confidence_feature", "validation_not_recorded"}:
            if any((existing.get("metadata") or {}).get("module_name", "").casefold() == module_identity
                    for existing in output):
                continue
        cost = estimate_tokens(item["original_content"])
        if tokens + cost > max_tokens:
            continue
        output.append(item)
        tokens += cost
        if len(output) >= max(0, int(max_items)):
            break
    return output
