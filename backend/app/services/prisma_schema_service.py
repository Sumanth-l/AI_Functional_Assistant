"""Generic, non-executing Prisma schema discovery and relationship extraction."""
import posixpath
import re

from .functional_analysis_utils import evidence


_BLOCK_RE = re.compile(r"(?m)^\s*(model|enum)\s+([A-Za-z_]\w*)\s*\{")
_FIELD_RE = re.compile(r"^\s*([A-Za-z_]\w*)\s+([A-Za-z_]\w*(?:\[\])?\??)(?:\s+(.*))?$")


def _mask_comments(text):
    """Replace comments with spaces while retaining newlines and source offsets."""
    chars = list(text)
    index, quote = 0, None
    while index < len(chars):
        char = chars[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in "'\"":
            quote = char
            index += 1
            continue
        if char == "/" and index + 1 < len(chars) and chars[index + 1] == "/":
            end = text.find("\n", index)
            end = len(chars) if end < 0 else end
            for cursor in range(index, end):
                chars[cursor] = " "
            index = end
            continue
        if char == "/" and index + 1 < len(chars) and chars[index + 1] == "*":
            end = text.find("*/", index + 2)
            end = len(chars) if end < 0 else end + 2
            for cursor in range(index, end):
                if chars[cursor] != "\n":
                    chars[cursor] = " "
            index = end
            continue
        index += 1
    return "".join(chars)


def _schema_blocks(path, content):
    masked = _mask_comments(content)
    for match in _BLOCK_RE.finditer(masked):
        depth, quote, escaped, end = 0, None, False, None
        for cursor in range(match.end() - 1, len(masked)):
            char = masked[cursor]
            if quote:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
                continue
            if char in "'\"":
                quote = char
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    end = cursor + 1
                    break
        if end is None:
            continue
        yield match.group(1), match.group(2), match.start(), end, content[match.end():end - 1], masked[match.end():end - 1]


def _attribute_value(text, name):
    match = re.search(rf"@{re.escape(name)}\s*\(\s*([^)]*)\)", text)
    if not match:
        return None
    value = match.group(1).strip()
    return value.strip('"\'')


def _array_names(value):
    match = re.search(r"\[([^]]*)\]", value or "")
    if not match:
        return []
    return [item.strip().strip('"\'') for item in match.group(1).split(",") if item.strip()]


def _parse_model(path, name, start, body, masked_body):
    base_line = masked_body[:0].count("\n")
    del base_line
    # Use the original body line count offsets supplied through a marked attribute below.
    fields, model_attributes = [], []
    body_lines, masked_lines = body.splitlines(), masked_body.splitlines()
    for index, (line, masked_line) in enumerate(zip(body_lines, masked_lines), start=1):
        stripped = masked_line.strip()
        absolute_line = body[:0].count("\n") + index
        if not stripped:
            continue
        if stripped.startswith("@@"):
            model_attributes.append((stripped, absolute_line))
            continue
        match = _FIELD_RE.match(masked_line)
        if not match:
            continue
        field_name, raw_type, attrs = match.group(1), match.group(2), match.group(3) or ""
        is_list = raw_type.endswith("[]")
        is_optional = raw_type.endswith("?")
        base_type = raw_type[:-2] if is_list else raw_type
        base_type = base_type[:-1] if base_type.endswith("?") else base_type
        field_line_evidence = evidence(path, absolute_line, absolute_line, f"Prisma schema field {name}.{field_name}")
        relation = re.search(r"@relation\s*(?:\(([^)]*)\))?", attrs)
        relation_args = relation.group(1) if relation else ""
        mapped = _attribute_value(attrs, "map")
        default = _attribute_value(attrs, "default")
        native = re.search(r"@db\.([A-Za-z_]\w*(?:\([^)]*\))?)", attrs)
        fields.append({"name": field_name, "type": base_type, "required": not is_optional and not is_list,
            "optional": is_optional, "is_list": is_list, "is_relation": bool(relation),
            "reference": base_type if relation else None,
            "relation_name": (re.match(r'\s*["\']([^"\']+)["\']', relation_args).group(1)
                if relation and re.match(r'\s*["\']([^"\']+)["\']', relation_args) else None),
            "relation_fields": _array_names(re.search(r"\bfields\s*:\s*(\[[^]]*\])", relation_args).group(1)
                if re.search(r"\bfields\s*:\s*(\[[^]]*\])", relation_args) else ""),
            "relation_references": _array_names(re.search(r"\breferences\s*:\s*(\[[^]]*\])", relation_args).group(1)
                if re.search(r"\breferences\s*:\s*(\[[^]]*\])", relation_args) else ""),
            "primary_key": bool(re.search(r"@id\b", attrs)), "unique": bool(re.search(r"@unique\b", attrs)),
            "default": default, "mapped_name": mapped, "native_type": native.group(1) if native else None,
            "allowed_values": [], "evidence": [field_line_evidence], "schema_source": "prisma_schema"})

    primary_fields = [field["name"] for field in fields if field["primary_key"]]
    unique_constraints, indexes = [], []
    model_map = None
    evidence_refs = [evidence(path, start, start, f"Prisma schema model {name}")]
    for attr, line in model_attributes:
        if attr.startswith("@@map"):
            model_map = _attribute_value(attr.replace("@@map", "@map", 1), "map")
        elif attr.startswith("@@id"):
            primary_fields.extend(_array_names(attr))
            unique_constraints.append({"kind": "primary_key", "fields": _array_names(attr), "evidence": [evidence(path, line, line, "Prisma compound primary key")]})
        elif attr.startswith("@@unique"):
            unique_constraints.append({"kind": "unique", "fields": _array_names(attr), "mapped_name": _attribute_value(attr.replace("@@unique", "@unique", 1), "map"),
                "evidence": [evidence(path, line, line, "Prisma compound unique constraint")]})
        elif attr.startswith("@@index"):
            indexes.append({"fields": _array_names(attr), "mapped_name": _attribute_value(attr.replace("@@index", "@index", 1), "map"),
                "index_type": (re.search(r"\btype\s*:\s*(\w+)", attr).group(1) if re.search(r"\btype\s*:\s*(\w+)", attr) else None),
                "unique": False, "evidence": [evidence(path, line, line, "Prisma schema index")]})
    for field in fields:
        if field["unique"]:
            unique_constraints.append({"kind": "unique", "fields": [field["name"]], "evidence": field["evidence"]})
        if field["primary_key"]:
            unique_constraints.append({"kind": "primary_key", "fields": [field["name"]], "evidence": field["evidence"]})
    return {"name": name, "file_path": path, "schema_file": path, "schema_group": posixpath.dirname(path),
        "schema_source": "prisma_schema", "model_type": "prisma_model", "fields": fields,
        "primary_key": list(dict.fromkeys(primary_fields)), "unique_constraints": unique_constraints,
        "indexes": indexes, "mapped_name": model_map, "evidence": evidence_refs, "relationships": []}


def _parse_enum(path, name, start, body, masked_body):
    values = []
    for index, (line, masked_line) in enumerate(zip(body.splitlines(), masked_body.splitlines()), start=1):
        match = re.match(r"^\s*([A-Za-z_]\w*)\s*(.*)$", masked_line)
        if not match or match.group(1).startswith("@@"):
            continue
        value_name, attrs = match.group(1), match.group(2)
        values.append({"name": value_name, "mapped_name": _attribute_value(attrs, "map"),
            "evidence": [evidence(path, start + index, start + index, f"Prisma enum {name}.{value_name}")]})
    return {"name": name, "file_path": path, "schema_file": path, "schema_group": posixpath.dirname(path),
        "schema_source": "prisma_schema", "values": values,
        "evidence": [evidence(path, start, start, f"Prisma schema enum {name}")]}


def parse_prisma_schemas(files):
    """Find and parse every .prisma file in an imported source-file collection."""
    models, enums = [], []
    for row in files:
        if posixpath.splitext(row.path)[1].casefold() != ".prisma":
            continue
        for kind, name, block_start, _end, body, masked_body in _schema_blocks(row.path, row.content):
            start_line = row.content[:block_start].count("\n") + 1
            if kind == "model":
                model = _parse_model(row.path, name, start_line, body, masked_body)
                # Rebase field and model line references to the containing schema block.
                for field in model["fields"]:
                    for ref in field["evidence"]:
                        ref["line_start"] += start_line
                        ref["line_end"] += start_line
                model["evidence"] = [evidence(row.path, start_line, start_line, f"Prisma schema model {name}")]
                models.append(model)
            else:
                enums.append(_parse_enum(row.path, name, start_line, body, masked_body))

    enum_values = {enum["name"]: [value["name"] for value in enum["values"]] for enum in enums}
    for model in models:
        for field in model["fields"]:
            if field["type"] in enum_values and model["schema_group"] == next(
                    (enum["schema_group"] for enum in enums if enum["name"] == field["type"]), model["schema_group"]):
                field["allowed_values"] = enum_values[field["type"]]

    by_group_name = {(model["schema_group"], model["name"]): model for model in models}
    models_by_name = {}
    for model in models:
        models_by_name.setdefault(model["name"], []).append(model)
    # First classify every implicit relation field so inverse cardinality checks
    # work regardless of model declaration order.
    for model in models:
        for field in model["fields"]:
            target = by_group_name.get((model["schema_group"], field["type"]))
            if target is None and len(models_by_name.get(field["type"], [])) == 1:
                target = models_by_name[field["type"]][0]
            if target and not field.get("is_relation"):
                field["is_relation"] = True
                field["reference"] = field["type"]
                field["evidence"] = [evidence(model["file_path"], field["evidence"][0]["line_start"],
                    field["evidence"][0]["line_end"], f"Prisma relation field {model['name']}.{field['name']}")]
    for model in models:
        for field in model["fields"]:
            if not field.get("is_relation"):
                continue
            target = by_group_name.get((model["schema_group"], field["type"]))
            if target is None and len(models_by_name.get(field["type"], [])) == 1:
                target = models_by_name[field["type"]][0]
            if not target:
                continue
            inverse = next((candidate for candidate in target["fields"]
                if candidate.get("is_relation") and candidate.get("type") == model["name"]
                and (not field.get("relation_name") or candidate.get("relation_name") == field.get("relation_name"))), None)
            if field["is_list"] and inverse and inverse["is_list"]:
                cardinality = "many_to_many"
            elif field["is_list"] or (inverse and inverse["is_list"]):
                cardinality = "one_to_many"
            else:
                cardinality = "one_to_one"
            relation = {"source_model": model["name"], "target_model": target["name"],
                "field": field["name"], "inverse_field": inverse["name"] if inverse else None,
                "cardinality": cardinality, "relation_name": field.get("relation_name"),
                "schema_source": "prisma_schema", "evidence": field["evidence"] + (inverse["evidence"] if inverse else [])}
            model["relationships"].append(relation)

    # Detect explicit many-to-many join models: two or more required singular
    # relation fields from the join record to distinct endpoint models.
    for join_model in models:
        refs = [field for field in join_model["fields"] if field.get("is_relation") and not field["is_list"]]
        if len(refs) < 2:
            continue
        for index, left in enumerate(refs):
            for right in refs[index + 1:]:
                if left["type"] == right["type"]:
                    continue
                relation = {"source_model": left["type"], "target_model": right["type"],
                    "via_model": join_model["name"], "field": left["name"], "inverse_field": right["name"],
                    "cardinality": "many_to_many", "relation_name": None, "schema_source": "prisma_schema",
                    "evidence": left["evidence"] + right["evidence"]}
                if not any(item.get("via_model") == join_model["name"] and
                    {item["source_model"], item["target_model"]} == {left["type"], right["type"]}
                    for item in join_model["relationships"]):
                    join_model["relationships"].append(relation)
                for endpoint_name in (left["type"], right["type"]):
                    endpoint_model = by_group_name.get((join_model["schema_group"], endpoint_name))
                    if endpoint_model and not any(item.get("via_model") == join_model["name"] and
                        {item["source_model"], item["target_model"]} == {left["type"], right["type"]}
                        for item in endpoint_model["relationships"]):
                        endpoint_model["relationships"].append(relation)

    return {"models": models, "enums": enums,
        "relationships": [relation for model in models for relation in model["relationships"]]}


_PRISMA_OPERATION_RE = re.compile(
    r"\b(?:this\.)?(?:prisma|tx|transaction|trx)\s*\.\s*([A-Za-z_]\w*)\s*\.\s*"
    r"(findUnique|findFirst|findMany|create|createMany|update|updateMany|upsert|delete|deleteMany)\s*\(", re.I)


def link_prisma_database_operations(endpoints, files, schema=None):
    """Annotate traced DB operations with Prisma model and schema evidence when provable."""
    schema = schema or parse_prisma_schemas(files)
    model_by_delegate = {model["name"].casefold(): model for model in schema["models"]}
    file_by_path = {row.path: row for row in files}
    for endpoint in endpoints:
        trace = endpoint.get("backend_trace") or {}
        for operation in trace.get("database_operations", []):
            ref = operation.get("evidence") or {}
            row = file_by_path.get(operation.get("file_path") or ref.get("file_path"))
            if not row:
                continue
            lines = row.content.splitlines()
            line_no = int(ref.get("line_start") or 1)
            if line_no < 1 or line_no > len(lines):
                continue
            match = _PRISMA_OPERATION_RE.search(lines[line_no - 1])
            if not match:
                continue
            model = model_by_delegate.get(match.group(1).casefold())
            if not model:
                continue
            operation["orm"] = "prisma"
            operation["model_name"] = model["name"]
            operation["schema_source"] = "prisma_schema"
            operation["schema_evidence"] = model["evidence"]
            operation["model_relationships"] = model["relationships"]
    return endpoints
