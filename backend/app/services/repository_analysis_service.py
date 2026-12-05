"""Static repository analysis. It parses source text only and never imports or executes it."""
import ast
import re
import threading
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import PurePosixPath

from flask import current_app
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import CodeEntity, ImportedRepositoryFile, RepositoryAnalysis, RepositoryImport, RepositoryModule
from .processing_cancellation import ProcessingCancelled, raise_if_processing_cancelled


LANGUAGE_PARSERS = {
    "Python": "python", "JavaScript": "javascript", "TypeScript": "typescript", "Java": "java",
    "SQL": "sql", "HTML": "html", "CSS": "css", "Prisma": "prisma",
}
ACTIVE_ANALYSIS_STATES = {"queued", "processing"}
AUTH_PATTERN = re.compile(r"auth|authoriz|permission|jwt|token|login|logout|role|guard", re.I)
TECHNOLOGY_RULES = (
    ("React", re.compile(r"(?:from\s*['\"]react['\"]|require\s*\(\s*['\"]react['\"]|React\.createElement)")),
    ("Vite", re.compile(r"(?:from\s*['\"]vite['\"]|vite\.config\.)")),
    ("Express", re.compile(r"(?:from\s*['\"]express['\"]|require\s*\(\s*['\"]express['\"]|express\s*\(\))")),
    ("Flask", re.compile(r"(?:from\s+flask\s+import|import\s+flask|Flask\s*\()")),
    ("Django", re.compile(r"(?:from\s+django\b|import\s+django\b|django\.urls)")),
    ("Node.js", re.compile(r"(?:from\s*['\"]node:|require\s*\(\s*['\"](?:node:)?(?:fs|path|http|crypto)['\"])")),
    ("PostgreSQL", re.compile(r"(?:postgresql(?:\+\w+)?://|psycopg(?:2)?\b|\bpg\.Pool\b|\bJSONB\b)" , re.I)),
    ("MongoDB", re.compile(r"(?:mongodb(?:\+srv)?://|\bpymongo\b|\bmongoose\.connect\b)" , re.I)),
    ("Redis", re.compile(r"(?:redis://|\bredis\.createClient\b|\bRedis\s*\()" , re.I)),
)


def _node_text(node, source):
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(node):
    yield node
    for child in node.children:
        yield from _walk(child)


def _field(node, name):
    try:
        return node.child_by_field_name(name)
    except (AttributeError, KeyError):
        return None


def _entity(name, entity_type, start, end, metadata=None):
    if not name:
        return None
    return {"name": str(name)[:512], "entity_type": entity_type, "line_start": start,
            "line_end": end, "metadata": metadata or {}}


def _is_database_model(bases, content):
    framework_imported = bool(re.search(r"(?:sqlalchemy|flask_sqlalchemy|django\.db\.models|sqlmodel)", content, re.I))
    for base in bases:
        normalized = base.strip()
        if re.fullmatch(r"[A-Za-z_]\w*\.Model", normalized) and (normalized.startswith("db.") or framework_imported):
            return True
        if normalized.rsplit(".", 1)[-1] in {"SQLModel", "DeclarativeBase"} and framework_imported:
            return True
        if normalized.rsplit(".", 1)[-1] == "Base" and framework_imported:
            return True
        if normalized == "Model" and framework_imported:
            return True
    return False


def _python_entities(content):
    tree = ast.parse(content)
    result = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decorators = [ast.get_source_segment(content, dec) or "" for dec in node.decorator_list]
            end = getattr(node, "end_lineno", node.lineno)
            result.append(_entity(node.name, "function", node.lineno, end, {"async": isinstance(node, ast.AsyncFunctionDef), "decorators": decorators}))
            body = ast.get_source_segment(content, node) or ""
            if "<" in body and re.search(r"\breturn\s*\(?\s*<", body) and node.name[:1].isupper():
                result.append(_entity(node.name, "react_component", node.lineno, end))
            for decorator in decorators:
                match = re.search(r"[A-Za-z_]\w*\.(route|get|post|put|patch|delete)\s*\(\s*['\"]([^'\"]+)", decorator)
                if match:
                    methods = re.search(r"methods\s*=\s*\[([^]]*)\]", decorator)
                    method_names = re.findall(r"['\"]([A-Z]+)['\"]", methods.group(1)) if methods else [match.group(1).upper() if match.group(1).lower() != "route" else "GET"]
                    result.append(_entity(f"{','.join(method_names)} {match.group(2)}", "api_route", node.lineno, node.lineno, {"route": match.group(2)}))
                if AUTH_PATTERN.search(decorator):
                    result.append(_entity(decorator, "authentication_reference", node.lineno, node.lineno))
                if re.search(r"\.(?:before|after)(?:_app)?_request\s*$", decorator):
                    result.append(_entity(decorator, "middleware", node.lineno, node.lineno))
            if AUTH_PATTERN.search(node.name):
                result.append(_entity(node.name, "authentication_reference", node.lineno, end))
            for subnode in ast.walk(node):
                if isinstance(subnode, ast.Call) and isinstance(subnode.func, ast.Attribute) and subnode.func.attr == "relationship":
                    result.append(_entity(f"relationship:{node.name}", "database_relationship", subnode.lineno, getattr(subnode, "end_lineno", subnode.lineno), {"expression": ast.get_source_segment(content, subnode)}))
        elif isinstance(node, ast.ClassDef):
            bases = [ast.get_source_segment(content, base) or "" for base in node.bases]
            model_base = _is_database_model(bases, content)
            result.append(_entity(node.name, "database_model" if model_base else "class", node.lineno,
                                  getattr(node, "end_lineno", node.lineno), {"bases": bases}))
            if model_base:
                for child in node.body:
                    if isinstance(child, (ast.Assign, ast.AnnAssign)):
                        targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                        for target in targets:
                            if isinstance(target, ast.Name) and target.id == "__tablename__":
                                value = ast.literal_eval(child.value) if isinstance(child.value, ast.Assign) else ast.literal_eval(child.value)
                                result.append(_entity(str(value), "database_table", child.lineno, child.lineno, {"model": node.name}))
                    for call in ast.walk(child):
                        if isinstance(call, ast.Call) and getattr(call.func, "attr", getattr(call.func, "id", None)) == "relationship":
                            target = ast.literal_eval(call.args[0]) if call.args and isinstance(call.args[0], ast.Constant) else None
                            result.append(_entity(f"{node.name}.{target or 'relationship'}", "database_relationship",
                                call.lineno, getattr(call, "end_lineno", call.lineno), {"target": target}))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.name for alias in node.names]
            name = (f"from {node.module} import " if isinstance(node, ast.ImportFrom) else "import ") + ", ".join(names)
            result.append(_entity(name, "import", node.lineno, node.lineno, {"module": getattr(node, "module", None), "names": names}))
            if AUTH_PATTERN.search(name):
                result.append(_entity(name, "authentication_reference", node.lineno, node.lineno))
    return result


TREE_NODE_TYPES = {
    "function_declaration": "function", "function_definition": "function", "method_definition": "method", "method_declaration": "method",
    "class_declaration": "class", "class_definition": "class", "import_statement": "import",
    "import_declaration": "import", "export_statement": "export", "export_declaration": "export",
    "lexical_declaration": None,
}


def _tree_entities(language, content, path):
    from tree_sitter_language_pack import get_parser

    source = content.encode("utf-8")
    parser_language = "tsx" if language == "TypeScript" and path.lower().endswith(".tsx") else LANGUAGE_PARSERS[language]
    tree = get_parser(parser_language).parse(source)
    if tree.root_node.has_error:
        raise SyntaxError("The parser found syntax errors in this file.")
    result = []
    if language == "HTML":
        for line_number, line in enumerate(content.splitlines(), start=1):
            for match in re.finditer(r"<([a-z][\w.-]*-[\w.-]+)(?:\s|>|/)", line, re.I):
                result.append(_entity(match.group(1), "custom_element", line_number, line_number))
    elif language == "CSS":
        for line_number, line in enumerate(content.splitlines(), start=1):
            for match in re.finditer(r"(?<![\w-])([.#][A-Za-z_][\w-]*)\s*\{", line):
                result.append(_entity(match.group(1), "css_selector", line_number, line_number))
    elif language == "SQL":
        for line_number, line in enumerate(content.splitlines(), start=1):
            table = re.search(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"`]?([\w.]+)", line, re.I)
            if table:
                result.append(_entity(table.group(1), "database_table", line_number, line_number))
            if re.search(r"\bREFERENCES\s+", line, re.I):
                result.append(_entity(line.strip()[:180], "database_relationship", line_number, line_number))
    java_model_names = set()
    if language == "Java":
        lines = content.splitlines()
        for line_number, line in enumerate(lines, start=1):
            annotation = re.search(r"@(Entity|Table|GetMapping|PostMapping|PutMapping|PatchMapping|DeleteMapping|RequestMapping)\s*(?:\(\s*(?:name\s*=\s*)?['\"]([^'\"]*)['\"])?", line)
            if annotation:
                kind, argument = annotation.groups()
                if kind == "Entity":
                    class_decl = next((re.search(r"\bclass\s+(\w+)", candidate) for candidate in lines[line_number:line_number + 6]
                                       if re.search(r"\bclass\s+\w+", candidate)), None)
                    if class_decl:
                        java_model_names.add(class_decl.group(1))
                elif kind == "Table" and argument:
                    result.append(_entity(argument, "database_table", line_number, line_number))
                elif kind.endswith("Mapping"):
                    method = "GET" if kind == "GetMapping" else "POST" if kind == "PostMapping" else "PUT" if kind == "PutMapping" else "PATCH" if kind == "PatchMapping" else "DELETE" if kind == "DeleteMapping" else "REQUEST"
                    result.append(_entity(f"{method} {argument or '/'}", "api_route", line_number, line_number, {"route": argument or "/"}))
    for node in _walk(tree.root_node):
        kind = node.type
        entity_type = TREE_NODE_TYPES.get(kind)
        name_node = _field(node, "name")
        parent = node.parent
        if kind == "arrow_function" or kind == "function_expression":
            if parent and parent.type in {"variable_declarator", "pair"}:
                name_node = _field(parent, "name") or (parent.named_children[0] if parent.named_children else None)
                entity_type = "function"
        if entity_type in {"function", "method", "class"}:
            name = _node_text(name_node, source) if name_node else None
            if language == "Java" and entity_type == "class" and name in java_model_names:
                entity_type = "database_model"
            value = _entity(name, entity_type, node.start_point.row + 1, node.end_point.row + 1)
            if value:
                result.append(value)
                if entity_type == "function" and name[:1].isupper() and ("jsx" in content or "<" in _node_text(node, source)):
                    result.append(_entity(name, "react_component", value["line_start"], value["line_end"]))
        elif entity_type in {"import", "export"}:
            value = _node_text(node, source).strip()
            result.append(_entity(value[:512], entity_type, node.start_point.row + 1, node.end_point.row + 1))
            if entity_type == "import" and AUTH_PATTERN.search(value):
                result.append(_entity(value[:512], "authentication_reference", node.start_point.row + 1, node.end_point.row + 1))

        raw = _node_text(node, source).strip()
        if kind in {"call_expression", "decorated_definition", "decorator"}:
            route_match = re.search(r"(?:app|router|server|blueprint)\.(get|post|put|patch|delete|route)\s*\(\s*['\"]([^'\"]+)", raw, re.I)
            if route_match:
                result.append(_entity(f"{route_match.group(1).upper()} {route_match.group(2)}", "api_route", node.start_point.row + 1, node.end_point.row + 1, {"route": route_match.group(2)}))
            if re.search(r"\.(?:use)\s*\(", raw):
                result.append(_entity(raw[:160], "middleware", node.start_point.row + 1, node.end_point.row + 1))
        if AUTH_PATTERN.search(raw) and kind in {"identifier", "property_identifier", "member_expression", "call_expression"}:
            if len(raw) < 180:
                result.append(_entity(raw, "authentication_reference", node.start_point.row + 1, node.end_point.row + 1))
    return result


def _parse_file(file_row):
    language = file_row.language or ""
    if language not in LANGUAGE_PARSERS:
        return [], "unsupported", "No parser is configured for this language."
    try:
        if language == "Prisma":
            from .prisma_schema_service import parse_prisma_schemas
            schema = parse_prisma_schemas([file_row])
            entities = []
            for model in schema["models"]:
                model_line = model["evidence"][0]["line_start"]
                entities.append(_entity(model["name"], "database_model", model_line, model_line,
                    {"schema_source": "prisma_schema", "mapped_name": model.get("mapped_name")}))
                for field in model["fields"]:
                    ref = field["evidence"][0]
                    entities.append(_entity(f"{model['name']}.{field['name']}", "database_field",
                        ref["line_start"], ref["line_end"], {"type": field["type"],
                            "required": field["required"], "optional": field["optional"],
                            "is_list": field["is_list"], "schema_source": "prisma_schema"}))
                for relation in model["relationships"]:
                    ref = relation["evidence"][0]
                    entities.append(_entity(f"{relation['source_model']}.{relation['field']}->{relation['target_model']}",
                        "database_relationship", ref["line_start"], ref["line_end"],
                        {"cardinality": relation["cardinality"], "schema_source": "prisma_schema",
                         "via_model": relation.get("via_model")}))
            for enum in schema["enums"]:
                ref = enum["evidence"][0]
                entities.append(_entity(enum["name"], "database_enum", ref["line_start"], ref["line_end"],
                    {"values": [item["name"] for item in enum["values"]], "schema_source": "prisma_schema"}))
            return entities, "parsed", None
        if language == "Python":
            return _python_entities(file_row.content), "parsed", None
        return _tree_entities(language, file_row.content, file_row.path), "parsed", None
    except ImportError:
        entities = _fallback_entities(file_row)
        if entities is not None:
            return entities, "fallback", "Tree-sitter is not installed; basic syntax patterns were scanned."
        return [], "failed", "The tree-sitter language pack is not installed on the backend."
    except (SyntaxError, ValueError, UnicodeError) as error:
        return [], "failed", str(error)[:250]
    except Exception as error:
        return [], "failed", f"Parser error: {type(error).__name__}"[:250]


def _fallback_entities(file_row):
    """Conservative line-based extraction used only when the optional parser is unavailable."""
    language = file_row.language
    if language not in {"JavaScript", "TypeScript", "HTML", "CSS", "SQL"}:
        return None
    result = []
    for line_number, line in enumerate(file_row.content.splitlines(), start=1):
        stripped = line.strip()
        if language in {"JavaScript", "TypeScript"}:
            match = re.match(r"(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+(\w+)", stripped)
            if match:
                result.append(_entity(match.group(1), "function", line_number, line_number))
            match = re.match(r"(?:export\s+)?(?:default\s+)?class\s+(\w+)", stripped)
            if match:
                result.append(_entity(match.group(1), "class", line_number, line_number))
            match = re.match(r"(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[\w$]+)\s*=>", stripped)
            if match:
                name = match.group(1)
                result.append(_entity(name, "function", line_number, line_number))
                if name[:1].isupper():
                    result.append(_entity(name, "react_component", line_number, line_number))
            if stripped.startswith(("import ", "export ")):
                result.append(_entity(stripped[:512], "import" if stripped.startswith("import ") else "export", line_number, line_number))
            route = re.search(r"(?:app|router|server|blueprint)\.(get|post|put|patch|delete)\s*\(\s*['\"]([^'\"]+)", line)
            if route:
                result.append(_entity(f"{route.group(1).upper()} {route.group(2)}", "api_route", line_number, line_number, {"route": route.group(2)}))
            if re.search(r"\.use\s*\(", line):
                result.append(_entity(stripped[:160], "middleware", line_number, line_number))
            if AUTH_PATTERN.search(line):
                result.append(_entity(stripped[:180], "authentication_reference", line_number, line_number))
        elif language == "SQL":
            table = re.search(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"`]?([\w.]+)", line, re.I)
            if table:
                result.append(_entity(table.group(1), "database_table", line_number, line_number))
            if re.search(r"\bREFERENCES\s+", line, re.I):
                result.append(_entity(stripped[:180], "database_relationship", line_number, line_number))
        elif language == "HTML":
            for tag in re.finditer(r"<([a-z][\w.-]*-[\w.-]+)(?:\s|>|/)", line, re.I):
                result.append(_entity(tag.group(1), "react_component", line_number, line_number, {"custom_element": True}))
        elif language == "CSS":
            for selector in re.finditer(r"(?<![\w-])([.#][A-Za-z_][\w-]*)\s*\{", line):
                result.append(_entity(selector.group(1), "css_selector", line_number, line_number))
    return result


def _technology_evidence(files):
    found = {}
    for file_row in files:
        content = file_row.content
        for name, pattern in TECHNOLOGY_RULES:
            match = pattern.search(content)
            # Require source/config usage. A package dependency alone is not considered.
            if match:
                found.setdefault(name, []).append({"file_path": file_row.path, "line": content[:match.start()].count("\n") + 1})
    return [{"name": name, "evidence": evidence} for name, evidence in sorted(found.items())]


def _module_records(files):
    groups = defaultdict(list)
    for row in files:
        parts = PurePosixPath(row.path).parts
        key = "/".join(parts[:-1]) or "."
        groups[key].append(row.path)
    result = []
    for key, paths in sorted(groups.items()):
        leaf = key.split("/")[-1]
        label = "Repository root" if key == "." else re.sub(r"[-_]+", " ", leaf).title()
        result.append({"key": key, "name": label, "evidence_files": sorted(paths)})
    return result


def _analysis_snapshot(analysis):
    return analysis.to_dict() if analysis else None


def start_repository_analysis(app, repository_id, commit_sha, user_id):
    worker = threading.Thread(target=_run_analysis, args=(app, repository_id, commit_sha, user_id),
                              name=f"repository-analysis-{repository_id}", daemon=True)
    worker.start()


def _run_analysis(app, repository_id, commit_sha, user_id):
    with app.app_context():
        try:
            repository = db.session.get(RepositoryImport, repository_id)
            analysis = RepositoryAnalysis.query.filter_by(repository_import_id=repository_id, commit_sha=commit_sha).first()
            if not repository or not analysis:
                return
            analysis.status, analysis.stage, analysis.progress = "processing", "loading_snapshot", 2
            analysis.started_at = datetime.now(timezone.utc)
            analysis.error_message = None
            db.session.commit()
            rows = ImportedRepositoryFile.query.filter_by(repository_import_id=repository_id,
                branch_name=analysis.branch_name, commit_sha=commit_sha).order_by(ImportedRepositoryFile.path.asc()).all()
            analysis.total_files = len(rows)
            analysis.language_counts = dict(Counter(row.language for row in rows if row.language in LANGUAGE_PARSERS))
            analysis.technologies = _technology_evidence(rows)
            modules = _module_records(rows)
            RepositoryModule.query.filter_by(analysis_id=analysis.id).delete(synchronize_session=False)
            db.session.flush()
            module_rows = []
            for item in modules:
                module = RepositoryModule(analysis_id=analysis.id, repository_import_id=repository_id,
                    project_id=repository.project_id, commit_sha=commit_sha, module_key=item["key"],
                    name=item["name"], evidence_files=item["evidence_files"])
                db.session.add(module)
                module_rows.append(module)
            db.session.flush()
            def module_for_path(path):
                matches = [item for item in module_rows if path in (item.evidence_files or [])]
                return matches[0] if matches else None

            CodeEntity.query.filter_by(analysis_id=analysis.id).delete(synchronize_session=False)
            file_results, analyzed, failed = [], 0, 0
            for index, row in enumerate(rows, start=1):
                if index == 1 or index % 5 == 0:
                    raise_if_processing_cancelled(repository_id, commit_sha)
                entities, status, error = _parse_file(row)
                file_results.append({"file_path": row.path, "language": row.language, "status": status, "error": error})
                analyzed += status in {"parsed", "fallback"}
                failed += status == "failed"
                module = module_for_path(row.path)
                content = row.content
                seen_entities = set()
                for entity in entities:
                    start = max(1, entity["line_start"])
                    end = max(start, entity["line_end"])
                    # Path-based classifications only annotate extracted real declarations.
                    base_type = entity["entity_type"]
                    path_parts = row.path.lower().split("/")
                    if base_type in {"function", "method", "class"} and any(part in {"controllers", "controller"} for part in path_parts):
                        entity["entity_type"] = "controller"
                    elif base_type in {"function", "method", "class"} and any(part in {"services", "service"} for part in path_parts):
                        entity["entity_type"] = "service"
                    entity_key = (entity["entity_type"], entity["name"], start, end)
                    if entity_key in seen_entities:
                        continue
                    seen_entities.add(entity_key)
                    db.session.add(CodeEntity(analysis_id=analysis.id, repository_import_id=repository_id,
                        project_id=repository.project_id, commit_sha=commit_sha, file_path=row.path,
                        entity_type=entity["entity_type"], name=entity["name"], line_start=start, line_end=end,
                        metadata_json=entity.get("metadata") or {}, module_id=module.id if module else None))
                analysis.analyzed_files = analyzed
                analysis.failed_files = failed
                analysis.file_results = file_results
                analysis.progress = 10 + int(85 * index / max(1, len(rows)))
                analysis.stage = "parsing_source_files"
                if index % 20 == 0 or index == len(rows):
                    db.session.commit()
            analysis.status, analysis.stage, analysis.progress = "completed", "completed", 100
            analysis.completed_at = datetime.now(timezone.utc)
            analysis.file_results = file_results
            db.session.commit()
            app.logger.info("Repository analysis completed repository_id=%s user_id=%s commit=%s files=%s failed=%s entities=%s modules=%s",
                repository_id, user_id, commit_sha, analyzed, failed, len(analysis.entities), len(modules))
        except ProcessingCancelled as error:
            db.session.rollback()
            analysis = RepositoryAnalysis.query.filter_by(repository_import_id=repository_id, commit_sha=commit_sha).first()
            if analysis:
                analysis.status, analysis.stage = "failed", "stopped_by_user"
                analysis.error_message = str(error)[:500]
                db.session.commit()
            app.logger.info("Repository analysis stopped repository_id=%s commit=%s", repository_id, commit_sha)
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Repository analysis database failure repository_id=%s", repository_id)
            analysis = RepositoryAnalysis.query.filter_by(repository_import_id=repository_id, commit_sha=commit_sha).first()
            if analysis:
                analysis.status, analysis.stage = "failed", "failed"
                analysis.error_message = "Analysis results could not be saved to PostgreSQL."
                db.session.commit()
        except Exception:
            db.session.rollback()
            app.logger.exception("Repository analysis failed repository_id=%s", repository_id)
            analysis = RepositoryAnalysis.query.filter_by(repository_import_id=repository_id, commit_sha=commit_sha).first()
            if analysis:
                analysis.status, analysis.stage = "failed", "failed"
                analysis.error_message = "Repository analysis failed unexpectedly. Check the backend log."
                db.session.commit()
        finally:
            db.session.remove()


def analysis_snapshot(repository_id, commit_sha=None):
    query = RepositoryAnalysis.query.filter_by(repository_import_id=repository_id)
    if commit_sha:
        query = query.filter_by(commit_sha=commit_sha)
    return _analysis_snapshot(query.order_by(RepositoryAnalysis.created_at.desc()).first())
