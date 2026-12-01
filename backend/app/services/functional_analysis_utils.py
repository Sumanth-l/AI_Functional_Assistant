import re
import posixpath
from pathlib import PurePosixPath


def evidence(file_path, line_start, line_end=None, description=None):
    item = {"file_path": file_path, "line_start": int(line_start), "line_end": int(line_end or line_start)}
    if description:
        item["description"] = description
    return item


def matching_lines(files, pattern, *, flags=re.I):
    compiled = re.compile(pattern, flags)
    results = []
    for row in files:
        for line_number, line in enumerate(row.content.splitlines(), start=1):
            if compiled.search(line):
                results.append((row, line_number, line))
    return results


def module_for_path(path, modules):
    candidates = []
    for module in modules:
        key = module.module_key
        if key == "." or path == key or path.startswith(key.rstrip("/") + "/"):
            candidates.append(module)
    return max(candidates, key=lambda item: len(item.module_key), default=None)


def resolve_relative_import(source_path, import_value, file_paths):
    if not import_value.startswith("."):
        return None
    candidate = PurePosixPath(source_path).parent.joinpath(import_value)
    normalized = posixpath.normpath(str(candidate))
    matches = [path for path in file_paths if path == normalized or path.startswith(normalized + ".") or path.startswith(normalized + "/")]
    return sorted(matches, key=lambda path: (len(path), path))[0] if matches else None


def slug(value):
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")[:180]
