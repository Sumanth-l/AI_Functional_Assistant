"""Repository-aware, source-line-preserving hierarchical chunk construction."""
import hashlib
import math
import re

from .functional_analysis_utils import module_for_path


TOKEN_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*|\d+|[^\w\s]", re.UNICODE)
SECRET_FILE = re.compile(r"(^|/)(?:\.env(?:\..*)?|\.npmrc|\.pypirc|credentials?(?:\.[^/]*)?|secrets?(?:\.[^/]*)?|id_rsa|id_ed25519|known_hosts)$", re.I)
SECRET_EXTENSION = {".pem", ".key", ".p12", ".pfx", ".der", ".jks"}
SECRET_LITERAL_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)(?:api[_-]?key|client[_-]?secret|password|access[_-]?token)\s*[:=]\s*['\"][^'\"]{8,}['\"]"),
)
ENTITY_CHUNK_TYPES = {
    "function": "function", "method": "method", "class": "class", "react_component": "react_component",
    "api_route": "api_route", "database_model": "database_model", "database_table": "database_table",
    "database_relationship": "database_relationship", "middleware": "middleware",
    "authentication_reference": "authentication", "import": "import", "export": "export",
}
AGGREGATED_ENTITY_TYPES = {"authentication_reference", "import", "export"}
ENTITY_BATCH_SIZE = 12


def estimate_tokens(text):
    """Bound chunks with the same lexical and UTF-8 byte guard as embedding requests."""
    value = str(text or "")
    lexical = len(TOKEN_PATTERN.findall(value))
    byte_bound = math.ceil(len(value.encode("utf-8", errors="replace")) / 3)
    return max(1, lexical, byte_bound)


def _split_long_line(line, start_line, max_tokens):
    """Split a single minified/very long source line to the token budget."""
    parts, offset = [], 0
    while offset < len(line):
        low, high, best = offset + 1, min(len(line), offset + max_tokens * 3), offset
        while low <= high:
            middle = (low + high) // 2
            if estimate_tokens(line[offset:middle]) <= max_tokens:
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        if best == offset:
            # A single Unicode codepoint can exceed a one-token byte budget;
            # real embedding budgets are much larger, but always make progress.
            best = offset + 1
        parts.append((line[offset:best], start_line, start_line))
        offset = best
    return parts


def is_secret_file(path, content):
    normalized = path.replace("\\", "/")
    basename = normalized.rsplit("/", 1)[-1]
    extension = "." + basename.rsplit(".", 1)[-1] if "." in basename else ""
    if SECRET_FILE.search(normalized) or extension.lower() in SECRET_EXTENSION:
        return True
    return any(pattern.search(content) for pattern in SECRET_LITERAL_PATTERNS)


def _digest(path, chunk_type, entity, start, end, content):
    value = "\0".join((path or "", chunk_type, entity or "", str(start or ""), str(end or ""), content))
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()


def _split_lines(content, start_line, max_tokens, overlap_tokens):
    lines = content.splitlines()
    if not lines:
        return [(content, start_line, start_line)]
    output, cursor = [], 0
    while cursor < len(lines):
        end, token_total = cursor, 0
        while end < len(lines):
            amount = estimate_tokens(lines[end])
            if end > cursor and token_total + amount > max_tokens:
                break
            if end == cursor and amount > max_tokens:
                # Bound generated/minified lines while keeping the original source line reference.
                output.extend(_split_long_line(lines[end], start_line + end, max_tokens))
                end += 1
                break
            token_total += amount
            end += 1
        if end > cursor and not (token_total == 0 and end == cursor + 1):
            output.append(("\n".join(lines[cursor:end]), start_line + cursor, start_line + end - 1))
        if end >= len(lines):
            break
        next_cursor = end
        overlap = 0
        while next_cursor > cursor and overlap < overlap_tokens:
            next_cursor -= 1
            overlap += estimate_tokens(lines[next_cursor])
        cursor = max(cursor + 1, next_cursor)
    return output


def _candidate(content, *, path=None, chunk_type, entity=None, module_id=None, start=None, end=None,
               parent_ref=None, metadata=None, max_tokens=1200, overlap_tokens=100):
    parent_key = parent_ref
    prefix = "\n".join(filter(None, [path, entity, chunk_type]))
    prefix_tokens = estimate_tokens(prefix) if prefix else 0
    # search_text includes path/entity/type in addition to source content.
    content_budget = max(1, max_tokens - prefix_tokens - 3)
    if estimate_tokens(content) <= content_budget:
        fragments = [(content, start, end, False)]
    else:
        # Oversized complete entities remain as unembedded parent records; children are indexed.
        fragments = [(content, start, end, True)]
        for index, (part, first_line, last_line) in enumerate(_split_lines(content, start or 1, content_budget, overlap_tokens)):
            fragments.append((part, first_line, last_line, False))
    result, anchor_key = [], None
    for index, (part, first, last, parent_only) in enumerate(fragments):
        digest = _digest(path, chunk_type, entity, first, last, part)
        key = f"{path or 'functional'}:{chunk_type}:{entity or ''}:{first}:{last}:{digest[:16]}"
        content_metadata = dict(metadata or {})
        content_metadata.update({"estimated_tokens": estimate_tokens(part), "parent_only": parent_only})
        result.append({"key": key, "parent_ref": anchor_key or parent_key, "file_path": path,
            "chunk_type": chunk_type, "entity_name": entity, "module_id": module_id,
            "start_line": first, "end_line": last, "content_hash": digest,
            "original_content": part, "search_text": "\n".join(filter(None, [path, entity, chunk_type, part])),
            "metadata": content_metadata, "embedding_status": "parent_only" if parent_only else "pending"})
        if index == 0:
            anchor_key = key
    return result


def _source_candidates(files, entities, modules, max_tokens, overlap_tokens):
    output, skipped = [], 0
    entities_by_path = {}
    for entity in entities:
        entities_by_path.setdefault(entity.file_path, []).append(entity)
    for file in files:
        path, content = file.path, file.content or ""
        if "\0" in content or is_secret_file(path, content):
            skipped += 1
            continue
        lines = content.splitlines()
        if not lines:
            continue
        file_entities = sorted(entities_by_path.get(path, []), key=lambda item: (item.line_start, -item.line_end, item.id))
        imports = [item for item in file_entities if item.entity_type == "import"]
        context_lines = [lines[index] for index in range(min(30, len(lines)))]
        context_content = "\n".join(context_lines)
        context_parts = _candidate(context_content, path=path, chunk_type="file_context", entity=file.file_name,
            module_id=module_for_path(path, modules).id if module_for_path(path, modules) else None,
            start=1, end=len(context_lines), metadata={"imports": [item.name for item in imports[:80]]},
            max_tokens=max_tokens, overlap_tokens=overlap_tokens)
        output.extend(context_parts)
        context_key = context_parts[0]["key"] if context_parts else None
        specs, covered = [], set(range(min(30, len(lines))))
        for entity in file_entities:
            first, last = max(1, entity.line_start), min(len(lines), entity.line_end)
            if last < first:
                continue
            covered.update(range(first - 1, last))
            text = "\n".join(lines[first - 1:last])
            chunk_type = ENTITY_CHUNK_TYPES.get(entity.entity_type)
            if not chunk_type:
                continue
            module_id = entity.module_id or (module_for_path(path, modules).id if module_for_path(path, modules) else None)
            specs.append((entity, text, first, last, chunk_type, module_id))
        # Group tiny parser records to reduce near-duplicate embedding requests,
        # retaining each original entity name and line range for traceability.
        grouped_specs = []
        buckets = {}
        for spec in specs:
            entity, _text, _first, _last, _chunk_type, _module_id = spec
            if entity.entity_type not in AGGREGATED_ENTITY_TYPES:
                grouped_specs.append(("single", spec))
                continue
            bucket = buckets.setdefault(entity.entity_type, [])
            bucket.append(spec)
            if len(bucket) >= ENTITY_BATCH_SIZE:
                grouped_specs.append(("group", (entity.entity_type, bucket[:])))
                buckets[entity.entity_type] = []
        for entity_type, bucket in buckets.items():
            if bucket:
                grouped_specs.append(("group", (entity_type, bucket)))

        keys_by_entity = {}
        # Outer classes precede their nested methods, allowing parent-child links to remain stable.
        for spec_kind, spec_value in grouped_specs:
            if spec_kind == "group":
                entity_type, group = spec_value
                first, last = min(item[2] for item in group), max(item[3] for item in group)
                chunk_type = ENTITY_CHUNK_TYPES[entity_type]
                module_id = next((item[5] for item in group if item[5] is not None), None)
                references = [{"name": item[0].name, "line_start": item[2], "line_end": item[3]}
                              for item in group]
                content = "\n".join(
                    f"{item[0].name} (lines {item[2]}-{item[3]}):\n{item[1]}" for item in group
                )
                entity_name = f"{entity_type.replace('_', ' ').title()} references ({len(group)})"
                output.extend(_candidate(content, path=path, chunk_type=chunk_type, entity=entity_name,
                    module_id=module_id, start=first, end=last, parent_ref=context_key,
                    metadata={"entity_type": entity_type, "entity_references": references},
                    max_tokens=max_tokens, overlap_tokens=overlap_tokens))
                continue

            entity, text, first, last, chunk_type, module_id = spec_value
            parent_ref = context_key
            containers = [(other, keys_by_entity.get(other.id)) for other, _, a, b, kind, _ in specs
                if other.id in keys_by_entity and a <= first and b >= last and (a < first or b > last)
                and kind in {"class", "database_model", "react_component"}]
            if containers:
                parent_ref = min(containers, key=lambda pair: pair[0].line_end - pair[0].line_start)[1] or parent_ref
            chunks = _candidate(text, path=path, chunk_type=chunk_type, entity=entity.name,
                module_id=module_id, start=first, end=last, parent_ref=parent_ref,
                metadata={"entity_type": entity.entity_type, "entity_metadata": entity.metadata_json or {}},
                max_tokens=max_tokens, overlap_tokens=overlap_tokens)
            output.extend(chunks)
            keys_by_entity[entity.id] = chunks[0]["key"]
        # Keep parser gaps (configuration, comments and unclassified code) retrievable.
        uncovered = [index for index in range(len(lines)) if index not in covered]
        cursor = 0
        while cursor < len(uncovered):
            first_index = uncovered[cursor]
            end_cursor = cursor + 1
            while end_cursor < len(uncovered) and uncovered[end_cursor] == uncovered[end_cursor - 1] + 1:
                end_cursor += 1
            last_index = uncovered[end_cursor - 1]
            gap = "\n".join(lines[first_index:last_index + 1]).strip()
            if gap:
                output.extend(_candidate(gap, path=path, chunk_type="file_section", entity=None,
                    module_id=module_for_path(path, modules).id if module_for_path(path, modules) else None,
                    start=first_index + 1, end=last_index + 1, parent_ref=context_key,
                    max_tokens=max_tokens, overlap_tokens=overlap_tokens))
            cursor = end_cursor
    return output, skipped


def _first_evidence(evidence_list):
    return next((item for item in (evidence_list or []) if item.get("file_path") and item.get("line_start")), {})


def _functional_candidates(functional_analysis, max_tokens, overlap_tokens):
    candidates = []
    if not functional_analysis:
        return candidates
    evidence = functional_analysis.overview_json.get("purpose_evidence", []) if functional_analysis.overview_json else []
    purpose = functional_analysis.application_purpose
    if purpose and evidence:
        source = _first_evidence(evidence)
        candidates.extend(_candidate(f"Application purpose: {purpose}", path=source.get("file_path"),
            chunk_type="application_overview", entity=purpose[:160], start=source.get("line_start"),
            end=source.get("line_end"), metadata={"evidence": evidence, "business_domain": functional_analysis.business_domain},
            max_tokens=max_tokens, overlap_tokens=overlap_tokens))
    for feature in functional_analysis.features:
        refs = feature.evidence or []
        if not refs:
            continue
        source = _first_evidence(refs)
        text = "\n".join([f"Feature: {feature.name}", feature.description,
            "User actions: " + "; ".join(feature.user_actions or []),
            "API endpoints: " + "; ".join(f"{item.get('method')} {item.get('path')}" for item in feature.api_endpoints or []),
            "Validations: " + "; ".join(feature.validations or [])])
        candidates.extend(_candidate(text, path=source.get("file_path"), chunk_type="functional_feature",
            entity=feature.name, module_id=feature.module_id, start=source.get("line_start"), end=source.get("line_end"),
            metadata={"evidence": refs, "evidence_status": feature.evidence_status}, max_tokens=max_tokens, overlap_tokens=overlap_tokens))
    for rule in functional_analysis.rules:
        refs = rule.evidence or []
        if not refs:
            continue
        source = _first_evidence(refs)
        content = f"Business rule: {rule.name}\nType: {rule.rule_type}\n{rule.description}"
        candidates.extend(_candidate(content, path=source.get("file_path"), chunk_type="business_rule",
            entity=rule.name, module_id=rule.module_id, start=source.get("line_start"), end=source.get("line_end"),
            metadata={"evidence": refs, "evidence_status": rule.evidence_status}, max_tokens=max_tokens, overlap_tokens=overlap_tokens))
    for role in functional_analysis.roles:
        refs = role.evidence or []
        if not refs:
            continue
        source = _first_evidence(refs)
        content = f"Declared role: {role.role_name}\n{role.description}\nPermissions: {'; '.join(role.permissions or [])}"
        candidates.extend(_candidate(content, path=source.get("file_path"), chunk_type="user_role",
            entity=role.role_name, start=source.get("line_start"), end=source.get("line_end"),
            metadata={"evidence": refs, "evidence_status": role.evidence_status}, max_tokens=max_tokens, overlap_tokens=overlap_tokens))
    for workflow in functional_analysis.workflows:
        refs = workflow.evidence or []
        if not refs:
            continue
        source = _first_evidence(refs)
        overview = f"Workflow: {workflow.name}\nTrigger: {workflow.trigger}\n{workflow.description}"
        candidates.extend(_candidate(overview, path=source.get("file_path"), chunk_type="workflow",
            entity=workflow.name, module_id=workflow.module_id, start=source.get("line_start"), end=source.get("line_end"),
            metadata={"evidence": refs, "evidence_status": workflow.evidence_status}, max_tokens=max_tokens, overlap_tokens=overlap_tokens))
        for step in workflow.steps:
            step_refs = step.evidence or []
            if not step_refs:
                continue
            step_source = _first_evidence(step_refs)
            content = f"Workflow {workflow.name}, step {step.step_order}:\nActor: {step.actor_action}\nSystem: {step.system_action}\nAPI: {step.api_endpoint or 'none'}"
            candidates.extend(_candidate(content, path=step_source.get("file_path"), chunk_type="workflow_step",
                entity=f"{workflow.name} step {step.step_order}", module_id=workflow.module_id,
                start=step_source.get("line_start"), end=step_source.get("line_end"),
                metadata={"evidence": step_refs, "workflow_id": workflow.id}, max_tokens=max_tokens, overlap_tokens=overlap_tokens))
    for relation in functional_analysis.module_relationships:
        refs = relation.evidence or []
        if not refs:
            continue
        source = _first_evidence(refs)
        source_name = relation.source_module.name if relation.source_module else "Unknown source module"
        target_name = relation.target_module.name if relation.target_module else "Unknown target module"
        content = f"Module relationship ({relation.relationship_type}): {source_name} -> {target_name}"
        candidates.extend(_candidate(content, path=source.get("file_path"), chunk_type="module_relationship",
            entity=f"{source_name} to {target_name}", module_id=relation.source_module_id,
            start=source.get("line_start"), end=source.get("line_end"),
            metadata={"evidence": refs, "target_module_id": relation.target_module_id},
            max_tokens=max_tokens, overlap_tokens=overlap_tokens))
    return candidates


def build_chunk_candidates(files, entities, modules, functional_analysis, *, max_tokens, overlap_tokens):
    code_chunks, skipped = _source_candidates(files, entities, modules, max_tokens, overlap_tokens)
    functional = _functional_candidates(functional_analysis, max_tokens, overlap_tokens)
    combined, seen = [], set()
    for item in code_chunks + functional:
        if item["content_hash"] not in seen:
            seen.add(item["content_hash"])
            combined.append(item)
    functional_types = {"functional_feature", "business_rule", "user_role", "workflow", "workflow_step", "module_relationship", "application_overview"}
    return {"chunks": combined, "source_count": sum(item["chunk_type"] not in functional_types for item in combined),
            "functional_count": sum(item["chunk_type"] in functional_types for item in combined),
            "skipped_secret_files": skipped}
