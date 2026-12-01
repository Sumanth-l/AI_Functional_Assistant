"""Find only explicit role and authentication evidence in source text."""
import re

from .functional_analysis_utils import evidence


ROLE_CHECK_PATTERNS = (
    re.compile(r"(?:req|request)\.(?:user|auth)\??\.role\s*={2,3}\s*['\"]([\w-]+)['\"]", re.I),
    re.compile(r"(?:hasRole|requireRole|authorize|roleRequired)\s*\(\s*['\"]([\w-]+)['\"]", re.I),
)
AUTH_PATTERNS = (
    ("JWT", re.compile(r"\b(?:jwt\.(?:sign|verify)|jwt_required|verify\s*\(.*token)", re.I)),
    ("OAuth", re.compile(r"\bpassport\.authenticate|oauth2?strategy|authorization_code", re.I)),
    ("Session", re.compile(r"\breq\.session|express-session|session\s*\(", re.I)),
    ("HTTP Basic", re.compile(r"basic\s+auth|authorization\s*:\s*basic", re.I)),
    ("Password hashing", re.compile(r"\b(?:bcrypt|argon2)\.(?:hash|compare)", re.I)),
)


def analyze_roles(files):
    roles = {}
    mechanisms = {}
    auth_findings = []
    role_check_findings = []
    for row in files:
        lines = row.content.splitlines()
        for index, line in enumerate(lines):
            line_num = index + 1
            # Role enums are evidence only when declared as a role/roles field.
            field = re.search(r"\brole\s*:\s*\{", line, re.I)
            if field:
                block = "\n".join(lines[index:min(len(lines), index + 16)])
                enum = re.search(r"enum\s*:\s*\[([^]]+)\]", block, re.I)
                if enum:
                    values = re.findall(r"['\"]([\w-]+)['\"]", enum.group(1))
                    end = min(len(lines), index + block.count("\n") + 1)
                    for value in values:
                        item = roles.setdefault(value, {"role_name": value, "description": f"The source declares a {value} role.", "permissions": [], "evidence": [], "evidence_status": "confirmed"})
                        item["evidence"].append(evidence(row.path, line_num, end, "Role field enum"))
            for pattern in ROLE_CHECK_PATTERNS:
                match = pattern.search(line)
                if match:
                    name = match.group(1)
                    item = roles.setdefault(name, {"role_name": name, "description": f"The source checks for the {name} role.", "permissions": [], "evidence": [], "evidence_status": "confirmed"})
                    finding = evidence(row.path, line_num, line_num, "Role-based condition")
                    item["evidence"].append(finding)
                    operation = re.search(r"(?:GET|POST|PUT|PATCH|DELETE)\s+[^'\"]+", line, re.I)
                    item["permissions"].append(operation.group(0) if operation else "Role-gated code branch")
                    role_check_findings.append({"role_name": name, **finding})
            for name, pattern in AUTH_PATTERNS:
                if pattern.search(line):
                    mechanisms.setdefault(name, []).append(evidence(row.path, line_num, line_num, "Authentication implementation reference"))
            if re.search(r"(?:authenticate|requireAuth|isAuthenticated|jwt_required|authorize|requireRole)\s*\(?", line, re.I):
                auth_findings.append(evidence(row.path, line_num, line_num, "Authentication or authorization reference"))

    auth_items = [{"name": name, "evidence": locations} for name, locations in sorted(mechanisms.items())]
    if roles or role_check_findings:
        finding = "Explicit role declarations or role checks were found in the scanned source."
        status = "confirmed"
    else:
        finding = "No explicit role-based access checks were identified in the scanned source files. This static finding does not replace a runtime access-control audit."
        status = "possible_interpretation"
    if auth_items:
        authentication_finding = "Authentication implementation references were found in source code."
        auth_status = "confirmed"
    else:
        authentication_finding = "No supported authentication mechanism was identified in the scanned source files."
        auth_status = "possible_interpretation"
    return {
        "roles": list(roles.values()),
        "authentication_mechanisms": auth_items,
        "authorization_findings": role_check_findings,
        "authentication_references": auth_findings,
        "role_finding": {"description": finding, "evidence_status": status},
        "authentication_finding": {"description": authentication_finding, "evidence_status": auth_status},
    }
