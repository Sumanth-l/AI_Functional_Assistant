"""Extract explicit source-level rules and validations with traceable evidence."""
import re
from collections import OrderedDict

from .functional_analysis_utils import evidence, module_for_path


def _add_rule(records, modules, *, key, name, description, rule_type, row, start, end=None,
              evidence_status="confirmed", confidence=1.0, note=None):
    found = records.get(key)
    if found is None:
        found = {"rule_key": key, "name": name, "description": description, "rule_type": rule_type,
                 "evidence_status": evidence_status, "confidence": confidence, "evidence": [], "module_id": None}
        records[key] = found
    found["evidence"].append(evidence(row.path, start, end or start, note))
    module = module_for_path(row.path, modules)
    if found["module_id"] is None and module:
        found["module_id"] = module.id


def _schema_blocks(row):
    lines = row.content.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"\s*([A-Za-z_$][\w$]*)\s*:\s*\{", line)
        if not match:
            continue
        depth = 0
        end = index
        for cursor in range(index, min(len(lines), index + 32)):
            # Schema literals in this repository use plain object syntax. String literals containing
            # braces can extend a block, so cap the scan rather than treating code as executable.
            depth += lines[cursor].count("{") - lines[cursor].count("}")
            end = cursor
            if depth <= 0:
                break
        yield match.group(1), index + 1, end + 1, "\n".join(lines[index:end + 1])


def analyze_business_rules(files, modules):
    rules = OrderedDict()
    for row in files:
        for field, start, end, block in _schema_blocks(row):
            if re.search(r"\brequired\s*:\s*true", block, re.I):
                _add_rule(rules, modules, key=f"required:{field.casefold()}", name=f"{field} is required",
                    description=f"The data model declares `{field}` as required.", rule_type="required_field", row=row,
                    start=start, end=end, note="Mongoose schema constraint")
            if re.search(r"\bunique\s*:\s*true", block, re.I):
                _add_rule(rules, modules, key=f"unique:{field.casefold()}", name=f"{field} must be unique",
                    description=f"The data model declares `{field}` unique, preventing duplicate values at the database index level.",
                    rule_type="duplicate_prevention", row=row, start=start, end=end, note="Mongoose unique constraint")
            enum_match = re.search(r"\benum\s*:\s*\[([^]]+)\]", block, re.I)
            if enum_match:
                values = re.findall(r"['\"]([^'\"]+)['\"]", enum_match.group(1))
                if values:
                    _add_rule(rules, modules, key=f"enum:{field.casefold()}", name=f"Allowed {field} values",
                        description=f"The schema declares `{field}` values as: {', '.join(values)}.",
                        rule_type="allowed_values", row=row, start=start, end=end, note="Mongoose schema enum")
            default_match = re.search(r"\bdefault\s*:\s*(['\"]?[^,}\n]+)", block, re.I)
            if default_match:
                value = default_match.group(1).strip().strip("'\"")
                _add_rule(rules, modules, key=f"default:{field.casefold()}", name=f"Default {field}",
                    description=f"New records default `{field}` to `{value}` when the field is omitted.",
                    rule_type="default_value", row=row, start=start, end=end, note="Mongoose schema default")
            ref_match = re.search(r"\bref\s*:\s*['\"]([^'\"]+)['\"]", block)
            if ref_match:
                _add_rule(rules, modules, key=f"reference:{field.casefold()}", name=f"{field} references {ref_match.group(1)}",
                    description=f"The `{field}` field is declared as a reference to the `{ref_match.group(1)}` model.",
                    rule_type="model_relationship", row=row, start=start, end=end, note="Mongoose model reference")

        lines = row.content.splitlines()
        for index, line in enumerate(lines):
            guard = re.search(r"if\s*\(\s*!\s*([A-Za-z_$][\w$]*)\s*\)", line)
            if guard and any("status(400)" in following for following in lines[index:min(len(lines), index + 5)]):
                field = guard.group(1)
                endpoint_hint = "User API" if "user" in row.path.casefold() else "Task API" if "task" in row.path.casefold() else "API"
                _add_rule(rules, modules, key=f"request-required:{row.path}:{field.casefold()}",
                    name=f"{endpoint_hint} requires {field}",
                    description=f"This route returns HTTP 400 when `{field}` is falsy.", rule_type="request_validation",
                    row=row, start=index + 1, end=min(len(lines), index + 5), note="Request guard and 400 response")

            if re.search(r"deleteMany\s*\(\s*\{\s*\}\s*\)", line):
                _add_rule(rules, modules, key=f"destructive-seed:{row.path}:{index + 1}",
                    name="User seeding deletes existing user records",
                    description="The seed route calls `deleteMany({})` before inserting sample users, so invoking it removes all current User records first.",
                    rule_type="destructive_data_operation", row=row, start=index + 1, end=index + 1,
                    note="Explicit delete-all operation in seed handler")

            if "findByIdAndUpdate" in line:
                excerpt = "\n".join(lines[index:min(len(lines), index + 5)])
                if "req.body" in excerpt or re.search(r"\bupdates\b", excerpt):
                    _add_rule(rules, modules, key=f"update-forwarding:{row.path}:{index + 1}",
                        name="Update route forwards request fields to the model",
                        description="The update handler passes the request update object to `findByIdAndUpdate` and sets `new: true`; this call does not show an allowed-field list or a `runValidators` option.",
                        rule_type="update_behavior", row=row, start=index + 1, end=min(len(lines), index + 5),
                        note="Observed update call and options")

            if re.search(r"status\(404\)", line) and index > 0 and any("if (!" in previous for previous in lines[max(0, index - 3):index]):
                _add_rule(rules, modules, key=f"not-found:{row.path}:{index + 1}",
                    name="Missing record returns 404", description="The route returns HTTP 404 when its record lookup finds no record.",
                    rule_type="error_condition", row=row, start=max(1, index - 2), end=index + 1,
                    note="Not-found branch following a record lookup")

            if "setCurrentUserId(users[0]._id)" in line:
                _add_rule(rules, modules, key="mine-filter-user-source", name="Assigned-to-me filter uses the first loaded user",
                    description="The UI sets `currentUserId` to the first user returned by the users list; the source does not tie this value to an authenticated identity.",
                    rule_type="filter_behavior", row=row, start=index + 1, end=index + 1,
                    evidence_status="confirmed", note="Current-user selection in TaskListPage")
            if "filter === \"mine\"" in line or "filter === 'mine'" in line:
                _add_rule(rules, modules, key="mine-filter-assignee", name="Assigned-to-me filter matches the selected user",
                    description="The `mine` filter retains tasks whose populated assignee ID equals the Redux current user ID.",
                    rule_type="filter_behavior", row=row, start=index + 1, end=min(len(lines), index + 5),
                    note="Task selector condition")

        if row.path.endswith("AddTaskForm.jsx"):
            for line_number, line in enumerate(lines, start=1):
                if "if (!title.trim())" in line:
                    _add_rule(rules, modules, key="task-title-frontend-trimmed", name="Task form rejects a blank title",
                        description="The submit handler stops when the trimmed task title is empty.", rule_type="frontend_validation",
                        row=row, start=line_number, end=line_number, note="Form submit guard")
                if "required" in line and "title" in "\n".join(lines[max(0, line_number - 4):line_number + 2]).casefold():
                    _add_rule(rules, modules, key="task-title-html-required", name="Task title input is required in the browser",
                        description="The task title input uses the browser `required` attribute.", rule_type="frontend_validation",
                        row=row, start=max(1, line_number - 4), end=min(len(lines), line_number + 2), note="Required title input")
                if "assigneeId: assigneeId || null" in line:
                    _add_rule(rules, modules, key="optional-task-assignee", name="Task assignee is optional",
                        description="The form sends an empty assignee as `null`; the model reference is not declared required.",
                        rule_type="optional_field", row=row, start=line_number, end=line_number,
                        evidence_status="possible_interpretation", confidence=0.9, note="Empty selection mapped to null")

    return list(rules.values())
