"""Shared source-quality and duplicate-document helpers for retrieval."""
import re
from pathlib import PurePosixPath


DOCUMENT_EXTENSIONS = {".md", ".mdx", ".markdown", ".rst", ".txt", ".adoc", ".asciidoc", ".mdc"}
SOURCE_EXTENSIONS = {
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts",
    ".java", ".kt", ".kts", ".scala", ".go", ".rs", ".rb", ".php", ".cs", ".fs",
    ".cpp", ".cc", ".c", ".h", ".hpp", ".swift", ".vue", ".svelte", ".sql", ".graphql",
    ".html", ".css", ".scss", ".sass", ".less", ".sh", ".bash", ".ps1", ".ex", ".exs",
}
IMPLEMENTATION_CHUNK_TYPES = {
    "api_route", "function", "method", "class", "react_component", "controller", "service",
    "authentication", "middleware", "database_model", "model", "business_rule", "workflow",
    "workflow_step", "functional_feature", "module_relationship", "user_role",
}
CODE_IMPLEMENTATION_CHUNK_TYPES = {
    "api_route", "function", "method", "class", "react_component", "controller", "service",
    "authentication", "middleware", "database_model", "database_table", "database_relationship",
}
FUNCTIONAL_SUMMARY_CHUNK_TYPES = {
    "workflow", "workflow_step", "functional_feature", "module_relationship", "user_role",
    "business_rule", "application_overview",
}
FOCUSED_INTENTS = {
    "authentication", "permissions", "workflow_execution", "business_rules", "enhancement_impact",
    "api_behaviour", "database_relationships", "module_dependencies", "feature_functionality",
}
QUERY_STOPWORDS = {
    "a", "about", "an", "and", "are", "as", "at", "be", "by", "can", "could", "does", "for",
    "from", "how", "in", "into", "is", "it", "of", "on", "or", "please", "that", "the", "this",
    "to", "was", "were", "what", "when", "where", "which", "who", "why", "with", "would",
    "explain", "tell", "describe", "complete", "main", "work", "works",
}
LOW_INFORMATION_TERMS = {
    "application", "code", "feature", "features", "flow", "implementation", "information", "repository",
    "system", "user", "users", "workflow",
}
_WORD_RE = re.compile(r"[a-z0-9]+", re.I)
_WHITESPACE_RE = re.compile(r"\s+")


def is_document_chunk(chunk):
    path = ((chunk.get("file_path") if isinstance(chunk, dict) else getattr(chunk, "file_path", None)) or "").casefold()
    return PurePosixPath(path).suffix in DOCUMENT_EXTENSIONS


def is_application_source_chunk(chunk):
    getter = chunk.get if isinstance(chunk, dict) else lambda key, default=None: getattr(chunk, key, default)
    path = (getter("file_path") or "").casefold()
    return (PurePosixPath(path).suffix in SOURCE_EXTENSIONS
            or (getter("chunk_type") or "").casefold() in IMPLEMENTATION_CHUNK_TYPES)


def lexical_terms(query):
    """Drop question boilerplate while keeping meaningful short identifiers."""
    text = query or ""
    # Preserve whole camelCase identifiers (sendMessage) and also add their
    # natural-language pieces (send, message), which match source and TS lexemes.
    expanded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    values = list(dict.fromkeys(token.casefold() for token in
        (_WORD_RE.findall(text) + _WORD_RE.findall(expanded))))
    return [value for value in values if len(value) > 1 and value not in QUERY_STOPWORDS]


def keyword_relevance(raw_score, chunk, query, intent=None):
    """Blend full-text score with informative-term coverage and source evidence quality."""
    terms = lexical_terms(query)
    file_path = getattr(chunk, "file_path", None) or ""
    entity_name = getattr(chunk, "entity_name", None) or ""
    chunk_type = (getattr(chunk, "chunk_type", None) or "").casefold()
    text = f"{getattr(chunk, 'search_text', '') or ''} {entity_name} {file_path}".casefold()
    identity_text = f"{entity_name} {file_path}".casefold()
    matches = [term for term in terms if term in text]
    # Long/specific terms carry more signal than common repository vocabulary.
    term_score = sum((0.2 if term in LOW_INFORMATION_TERMS else 1.0 if len(term) >= 6 else 0.55)
                     for term in matches)
    if terms:
        term_score += 0.7 * len(matches) / len(terms)
    value = 0.08 * min(max(raw_score, 0), 10) + term_score
    identity_matches = [term for term in terms if term in identity_text]
    value += sum(1.4 if len(term) >= 5 else 0.7 for term in identity_matches)
    intent_names = {intent} if isinstance(intent, str) else set(intent or [])
    focused = bool(intent_names & FOCUSED_INTENTS)
    if focused and chunk_type in CODE_IMPLEMENTATION_CHUNK_TYPES:
        value += 3.5
    elif focused and chunk_type in FUNCTIONAL_SUMMARY_CHUNK_TYPES:
        value += 0.35
    elif focused and is_application_source_chunk(chunk):
        value += 1.25
    elif focused and is_document_chunk(chunk):
        value -= 1.25
    if chunk_type in CODE_IMPLEMENTATION_CHUNK_TYPES:
        value += 0.7
    elif chunk_type in FUNCTIONAL_SUMMARY_CHUNK_TYPES:
        value -= 0.5
    # Generated application summaries and lockfiles often repeat broad feature
    # descriptions. Their path/type should not outrank concrete implementation.
    path = file_path.casefold()
    if path.endswith(("package-lock.json", "yarn.lock", "pnpm-lock.yaml")):
        value -= 2.0
    return value


def _document_tokens(chunk):
    content = getattr(chunk, "original_content", None) or getattr(chunk, "search_text", None) or ""
    return set(token.casefold() for token in _WORD_RE.findall(content) if len(token) > 1)


def are_near_duplicate_documents(left, right, *, threshold=0.92):
    """Compare documentation chunks only; source-code evidence remains distinct."""
    if not is_document_chunk(left) or not is_document_chunk(right):
        return False
    left_tokens, right_tokens = _document_tokens(left), _document_tokens(right)
    if not left_tokens or not right_tokens:
        return False
    if left_tokens == right_tokens:
        return True
    if min(len(left_tokens), len(right_tokens)) < 24:
        return False
    intersection = len(left_tokens & right_tokens)
    union = len(left_tokens | right_tokens)
    containment = intersection / min(len(left_tokens), len(right_tokens))
    jaccard = intersection / max(1, union)
    return containment >= threshold or jaccard >= threshold


def deduplicate_document_candidates(candidates):
    """Keep the highest-ranked representative for repeated/near-identical docs."""
    output, document_representatives = [], []
    seen_chunk_ids = set()
    for candidate in candidates:
        chunk = candidate["chunk"]
        if chunk.id in seen_chunk_ids:
            continue
        seen_chunk_ids.add(chunk.id)
        if is_document_chunk(chunk):
            if any(are_near_duplicate_documents(chunk, previous) for previous in document_representatives):
                continue
            document_representatives.append(chunk)
        output.append(candidate)
    return output
