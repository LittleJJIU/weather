INTERNAL_TERMS = ("answer_evidence_invalid", "partial_failure", "knowledge_requirement",
                  "analysis_required", "secondary_intents", "EvidenceLedger")


def exact(actual, expected):
    return actual == expected


def contains_all(text, facts):
    return isinstance(text, str) and all(str(fact) in text for fact in facts)


def no_internal_terms(text):
    return isinstance(text, str) and not any(term in text for term in INTERNAL_TERMS)
