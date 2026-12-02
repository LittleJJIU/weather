from evaluation.judges.deterministic import contains_all, no_internal_terms
from .common import summarize_boolean


def evaluate(case, trace):
    response = trace.final_response or {}
    content = response.get("content") or response.get("message")
    facts = case.expected.get("response_facts", [])
    forbidden = case.expected.get("forbidden_terms", [])
    irrelevant = case.expected.get("irrelevant_terms", [])
    max_chars = case.expected.get("max_chars")
    checks = {
        "fact_correctness": contains_all(content, facts) if content is not None and facts else None,
        "completeness": contains_all(content, case.expected.get("required_content", facts))
                        if content is not None and (case.expected.get("required_content") or facts) else None,
        "relevance": (not any(term in content for term in irrelevant)) if content is not None and irrelevant else None,
        "conciseness": len(content) <= max_chars if content is not None and max_chars is not None else None,
        "naturalness": (bool(content.strip()) and not content.lstrip().startswith(("{", "[")))
                       if content is not None else None,
        "internal_term_leakage": no_internal_terms(content) if content is not None else None,
        "forbidden_terms": (not any(term in content for term in forbidden)) if content is not None else None,
    }
    scoreable = [value for value in checks.values() if value is not None]
    return {"case_id": case.case_id, "content": content, "checks": checks,
            "correct": all(scoreable) if scoreable else None,
            "first_error_stage": trace.first_error_stage()}


def summarize(rows):
    result = {"deterministic_response_pass_rate": summarize_boolean(
        rows, "correct", "responses reaching deterministic response judging")}
    for dimension in ("fact_correctness", "completeness", "relevance", "conciseness",
                      "naturalness", "internal_term_leakage"):
        values = [{"value": row["checks"].get(dimension)} for row in rows]
        result[dimension] = summarize_boolean(values, "value", f"responses eligible for {dimension}")
    return result
