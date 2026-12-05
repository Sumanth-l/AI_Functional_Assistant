"""Deterministic, repository-independent query planning and bounded expansion."""
import re

from .retrieval_utils import lexical_terms


INTENT_PATTERNS = (
    ("module_inventory", re.compile(r"\b(?:what|which|list|show|name|tell me)\b.{0,80}\b(?:modules?|submodules?)\b|\bmodules?\b.{0,50}\b(?:in|of)\s+(?:this|the|my|our)\s+(?:application|app|system)\b", re.I)),
    ("enhancement_impact", re.compile(r"\b(future enhancements?|improvements?|what can be (?:improved|added)|roadmap|missing features?|recommendations?|impact (?:of(?: changing)?|would|will|might|could)|impact analysis|change request|add(?:ing)? (?:a )?(?:feature|capability)|new feature|modify|extend|introduce|remove|refactor)\b", re.I)),
    ("authentication", re.compile(r"\b(auth(?:entication|orization)?|sign[ -]?in|sign[ -]?up|log(?:s|ged|ging)?[ -]?(?:in|out)|registr(?:ation|ations?)|register(?:ing|ed)?|credential|password|token refresh|refresh token|session)\b", re.I)),
    ("permissions", re.compile(r"\b(permission|authori[sz]ation|authori[sz]e|access control|role|privilege|allowed|forbidden|who can)\b", re.I)),
    ("workflow_execution", re.compile(r"\b(workflow|flow|steps?|sequence|end.to.end|process|how (?:does|do|can|are|is|was|were|will)|what happens|handled?|created?|creating|creation|updated?|updating|assigned?|assignment|submit(?:ted|ting)?)\b", re.I)),
    ("business_rules", re.compile(r"\b(business rule|validation|validate|constraint|requirement|eligib(?:le|ility)|limit|threshold|invariant|must|cannot|not allowed)\b", re.I)),
    ("api_behaviour", re.compile(r"\b(api|endpoint|route|http|request|response|status code)\b", re.I)),
    ("database_relationships", re.compile(r"\b(database|model|schema|table|column|relationship|foreign key)\b", re.I)),
    ("module_dependencies", re.compile(r"\b(module|dependenc(?:y|ies)|import|integrat(?:e|ion)|connect(?:s|ed) to)\b", re.I)),
    ("feature_functionality", re.compile(r"\b(feature|functionality|capability|user can)\b", re.I)),
    ("architecture", re.compile(r"\b(architecture|technical stack|technology stack|technolog(?:y|ies)|system design|components interact|components? make up|system components|overall system|modules? interact)\b", re.I)),
)

_AUTH_ACTIONS = (
    (re.compile(r"\b(registr(?:ation|ations?)|register(?:ing|ed)?|sign[ -]?up|create an? account)\b", re.I), "registration signup create account email password validation duplicate account password hashing user persistence"),
    (re.compile(r"\b(log(?:s|ged|ging)?[ -]?in|sign[ -]?in|credential)\b", re.I), "login sign in credentials verify password hash account lookup access token refresh token cookie session"),
    (re.compile(r"\b(refresh|renew|expiry|expire|expired)\b", re.I), "refresh token verify signature expiry stored token issue renew access token cookie session"),
    (re.compile(r"\b(log(?:s|ged|ging)?[ -]?out|sign[ -]?out)\b", re.I), "logout sign out invalidate revoke refresh token clear cookie session"),
)

_DOMAIN_EXPANSIONS = (
    (re.compile(r"\b(message|messaging|chat|conversation|real[ -]?time|socket(?:\.io)?)\b", re.I), "sendMessage receiveMessage message controller message route message service socket.emit socket.on newMessage subscribeToMessages conversation sender recipient message model persist message broadcast emit event frontend chat component socket client"),
    (re.compile(r"\b(notification|notify|alert|delivery)\b", re.I), "notification dispatcher notification service notification model delivery provider send notification event subscription push email status"),
    (re.compile(r"\b(file|upload|attachment|document)\b", re.I), "file upload multipart form storage object key attachment metadata validation size type signed URL download"),
    (re.compile(r"\b(database|persist|stored|storage|record|model|schema|relationship)\b", re.I), "database model schema table fields create read update delete query transaction relationship foreign key persistence"),
    (re.compile(r"\b(api|endpoint|route|request|response|client)\b", re.I), "frontend API client fetch axios apiRequest HTTP method route registration controller handler response status"),
)

_GENERIC_TOPIC_WORDS = {
    "a", "about", "an", "and", "application", "app", "are", "as", "at", "be", "been", "being", "by",
    "can", "could", "done", "does", "do", "for", "from", "give", "how", "i", "in", "into", "is", "it",
    "main", "of", "on", "or", "please", "should", "system", "tell", "that", "the", "their", "this", "to",
    "us", "what", "when", "where", "which", "who", "why", "with", "would", "you", "your", "overview",
    "future", "enhancement", "enhancements", "improvement", "improvements", "improve", "add", "added", "adding",
    "feature", "features", "capability", "capabilities", "recommendation", "recommendations", "roadmap", "possible", "could", "user", "users",
    "architecture", "technical", "stack", "design", "module", "modules", "submodule", "submodules",
}


def extract_topic_terms(question):
    """Return discriminative query terms, excluding question boilerplate."""
    return [term for term in lexical_terms(question) if term not in _GENERIC_TOPIC_WORDS and len(term) > 1]


def understand_query(question):
    normalized = re.sub(r"\s+", " ", str(question or "")).strip()
    matched_intents = [name for name, pattern in INTENT_PATTERNS if pattern.search(normalized)]
    topic_terms = extract_topic_terms(normalized)
    if "module_inventory" in matched_intents:
        intent = "module_inventory"
        scope = "module_inventory"
    elif "enhancement_impact" in matched_intents:
        intent = "enhancement_impact"
        scope = "enhancement" if topic_terms else "broad_overview"
    elif "architecture" in matched_intents:
        intent = "architecture"
        scope = "architecture"
    elif not topic_terms:
        intent = "application_overview"
        scope = "broad_overview"
    else:
        intent = next((name for name in matched_intents if name not in {"feature_functionality"}), "specific")
        if intent == "workflow_execution":
            scope = "workflow"
        elif intent in {"module_dependencies", "database_relationships"}:
            scope = "architecture"
        else:
            scope = "specific"

    intents = list(dict.fromkeys(matched_intents))
    queries = [normalized] if normalized else []
    expansion_terms = []

    # Add domain expansions only when the question contains a meaningful topic.
    # Generic questions must never be steered toward one implementation area.
    if topic_terms:
        if "authentication" in intents:
            action_queries = [expansion for pattern, expansion in _AUTH_ACTIONS if pattern.search(normalized)]
            expansion_terms.extend(action_queries or ["authentication identity account credential verification session token cookie"])
            if re.search(r"\b(workflow|flow|complete|end.to.end|how|what happens)\b", normalized, re.I):
                expansion_terms.append("frontend form API client route controller service validation database token session")
        if "permissions" in intents:
            expansion_terms.append("role permission authorization access control policy guard middleware protected resource user action check allowed denied ownership scope")
        if "business_rules" in intents:
            expansion_terms.append("business rule validation required fields constraints eligibility limits defaults conditions invariant allowed denied error handling enforcement")
        if "workflow_execution" in intents and "authentication" not in intents:
            expansion_terms.append("frontend user action API client request route handler controller service database response workflow sequence validation business rules state changes integrations error handling")
        if "enhancement_impact" in intents:
            expansion_terms.append("change enhancement affected components modules dependencies call sites impact API routes services data models integrations configuration tests")
        for pattern, expansion in _DOMAIN_EXPANSIONS:
            if pattern.search(normalized):
                expansion_terms.append(expansion)
        if "api_behaviour" in intents:
            expansion_terms.append("API route handler request validation response status data persistence")
        elif "database_relationships" in intents:
            expansion_terms.append("database model fields foreign keys relationships source code")
        elif "module_dependencies" in intents:
            expansion_terms.append("module imports dependency call graph integration references")
        elif "feature_functionality" in intents:
            expansion_terms.append("user-facing feature UI behavior API implementation evidence")

    if intent == "module_inventory":
        strategy = "structured_module_inventory"
        expansion_terms = ["analyzed application module inventory module names responsibilities verified features source evidence"]
    elif scope in {"broad_overview", "architecture", "enhancement"}:
        strategy = "structured_first_diverse_hybrid"
        if scope != "enhancement":
            expansion_terms = []
    elif expansion_terms:
        strategy = "expanded_hybrid"
    else:
        strategy = "hybrid"

    if expansion_terms:
        queries.append(" ".join(dict.fromkeys(" ".join(expansion_terms).split())))
    queries = list(dict.fromkeys(query for query in queries if query))[:2]
    category = intent if intent != "specific" else (matched_intents[0] if matched_intents else "application_overview")
    return {"normalized_query": normalized, "category": category, "intent": intent, "scope": scope,
        "topic_terms": topic_terms, "strategy": strategy, "intents": intents, "queries": queries}
