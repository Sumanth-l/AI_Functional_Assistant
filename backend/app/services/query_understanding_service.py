"""Small deterministic query classification and selective query expansion."""
import re


QUERY_TYPES = (
    ("user_permissions", re.compile(r"\b(role|permission|authori[sz]|access|login|auth)\b", re.I)),
    ("workflow_execution", re.compile(r"\b(workflow|flow|step|sequence|created?|submit|process)\b", re.I)),
    ("api_behaviour", re.compile(r"\b(api|endpoint|route|http|request|response|status code)\b", re.I)),
    ("database_relationships", re.compile(r"\b(database|model|schema|table|column|relationship|foreign key)\b", re.I)),
    ("business_rules", re.compile(r"\b(rule|validat|require|must|default|allowed|constraint)\b", re.I)),
    ("module_dependencies", re.compile(r"\b(module|depend|import|connect|integrat)\b", re.I)),
    ("feature_functionality", re.compile(r"\b(feature|function|how does|what happens|support|user can)\b", re.I)),
)


def understand_query(question):
    normalized = re.sub(r"\s+", " ", question).strip()
    categories = [name for name, pattern in QUERY_TYPES if pattern.search(normalized)]
    category = categories[0] if categories else "application_overview"
    # Expand only questions that imply a multi-step or cross-layer trace.
    needs_trace = bool(re.search(r"\b(how|workflow|flow|created?|updated?|handled?|end.to.end|across)\b", normalized, re.I))
    queries = [normalized]
    if needs_trace and len(normalized.split()) <= 24:
        if category in {"workflow_execution", "feature_functionality"}:
            queries.extend([f"frontend UI API route backend model {normalized}", f"business rules validation workflow {normalized}"])
        elif category == "api_behaviour":
            queries.append(f"route handler validation database model {normalized}")
        elif category == "database_relationships":
            queries.append(f"model relationship referenced by source code {normalized}")
    return {"normalized_query": normalized, "category": category, "queries": list(dict.fromkeys(queries))}
