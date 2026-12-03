"""Deterministic, repository-independent intent classification and expansion."""
import re


INTENT_PATTERNS = (
    ("enhancement_impact", re.compile(
        r"\b(enhanc(?:e|ement|ing)|impact analysis|impact of|change request|"
        r"add(?:ing)? (?:a )?(?:feature|capability)|new feature|modify|extend|"
        r"introduce|remove|refactor)\b", re.I)),
    ("authentication", re.compile(
        r"\b(auth(?:entication|orization)?|sign[ -]?in|sign[ -]?up|log(?:s|ged|ging)?[ -]?(?:in|out)|"
        r"registr(?:ation|ations?)|register(?:ing|ed)?|credential|password|token refresh|refresh token|session)\b", re.I)),
    ("permissions", re.compile(
        r"\b(permission|authori[sz]ation|authori[sz]e|access control|role|privilege|"
        r"allowed|forbidden|who can)\b", re.I)),
    ("workflow_execution", re.compile(
        r"\b(workflow|flow|steps?|sequence|end.to.end|process|how does|how do|"
        r"how can|what happens|handled?|created?|creating|creation|updated?|updating|"
        r"assigned?|assignment|submit(?:ted|ting)?)\b", re.I)),
    ("business_rules", re.compile(
        r"\b(business rule|validation|validate|constraint|requirement|eligib(?:le|ility)|"
        r"limit|threshold|invariant|must|cannot|not allowed)\b", re.I)),
    ("api_behaviour", re.compile(r"\b(api|endpoint|route|http|request|response|status code)\b", re.I)),
    ("database_relationships", re.compile(r"\b(database|model|schema|table|column|relationship|foreign key)\b", re.I)),
    ("module_dependencies", re.compile(r"\b(module|dependenc(?:y|ies)|import|integrat(?:e|ion)|connect(?:s|ed) to)\b", re.I)),
    ("feature_functionality", re.compile(r"\b(feature|functionality|capability|user can)\b", re.I)),
)

_AUTH_ACTIONS = (
    (re.compile(r"\b(registr(?:ation|ations?)|register(?:ing|ed)?|sign[ -]?up|create an? account)\b", re.I),
     "registration signup create account email password validation duplicate account password hashing user persistence"),
    (re.compile(r"\b(log(?:s|ged|ging)?[ -]?in|sign[ -]?in|credential)\b", re.I),
     "login sign in credentials verify password hash account lookup access token refresh token cookie session"),
    (re.compile(r"\b(refresh|renew|expiry|expire|expired)\b", re.I),
     "refresh token verify signature expiry stored token issue renew access token cookie session"),
    (re.compile(r"\b(log(?:s|ged|ging)?[ -]?out|sign[ -]?out)\b", re.I),
     "logout sign out invalidate revoke refresh token clear cookie session"),
)

# Domain vocabularies are added only when the user's question signals that
# domain. Keeping these bounded makes the original wording remain the primary
# retrieval signal while bridging natural language to common code identifiers.
_DOMAIN_EXPANSIONS = (
    (re.compile(r"\b(message|messaging|chat|conversation|real[ -]?time|socket(?:\.io)?)\b", re.I),
     "sendMessage receiveMessage message controller message route message service socket.emit socket.on newMessage subscribeToMessages conversation sender recipient message model persist message broadcast emit event frontend chat component socket client"),
    (re.compile(r"\b(notification|notify|alert|delivery)\b", re.I),
     "notification dispatcher notification service notification model delivery provider send notification event subscription push email status"),
    (re.compile(r"\b(file|upload|attachment|document)\b", re.I),
     "file upload multipart form storage object key attachment metadata validation size type signed URL download"),
    (re.compile(r"\b(database|persist|stored|storage|record|model|schema|relationship)\b", re.I),
     "database model schema table fields create read update delete query transaction relationship foreign key persistence"),
    (re.compile(r"\b(api|endpoint|route|request|response|client)\b", re.I),
     "frontend API client fetch axios apiRequest HTTP method route registration controller handler response status"),
)


def understand_query(question):
    normalized = re.sub(r"\s+", " ", str(question or "")).strip()
    intents = [name for name, pattern in INTENT_PATTERNS if pattern.search(normalized)]
    category = intents[0] if intents else "application_overview"
    queries = [normalized] if normalized else []
    expansion_terms = []

    if "authentication" in intents:
        action_queries = [expansion for pattern, expansion in _AUTH_ACTIONS if pattern.search(normalized)]
        if not action_queries:
            action_queries = ["authentication identity account credential verification session token cookie"]
        expansion_terms.extend(action_queries)
        # A concise cross-layer query helps bridge the user interface and backend evidence.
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

    if category == "api_behaviour":
        expansion_terms.append("API route handler request validation response status data persistence")
    elif category == "database_relationships":
        expansion_terms.append("database model fields foreign keys relationships source code")
    elif category == "module_dependencies":
        expansion_terms.append("module imports dependency call graph integration references")
    elif category == "feature_functionality":
        expansion_terms.append("user-facing feature UI behavior API implementation evidence")

    # Keep calls bounded: the original question plus one intent-enriched query.
    if expansion_terms:
        queries.append(" ".join(dict.fromkeys(" ".join(expansion_terms).split())))
    queries = list(dict.fromkeys(query for query in queries if query))[:2]
    return {"normalized_query": normalized, "category": category, "intents": intents, "queries": queries}
