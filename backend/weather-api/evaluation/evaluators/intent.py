from evaluation.metrics.classification import classification_metrics
from .common import contains_expected, stage_value, summarize_boolean


def evaluate(case, trace):
    raw = stage_value(trace, "raw_model")
    parsed = stage_value(trace, "parsed_intent")
    validated = stage_value(trace, "validated_intent")
    query = stage_value(trace, "final_query")
    expected = case.expected
    semantic = {**(validated or {}), **((validated or {}).get("entities") or {})}
    checks = {field: contains_expected(semantic.get(field), expected[field]) for field in (
        "primary_intent", "secondary_intents", "alarm_type", "alarm_type_mode",
        "is_follow_up", "time_semantic",
    ) if field in expected}
    if "final_query" in expected:
        checks["final_query"] = contains_expected(query, expected["final_query"])
    return {"case_id": case.case_id, "raw_model": raw, "parsed": parsed,
            "validated": validated, "semantic": semantic, "final_query": query, "checks": checks,
            "correct": all(checks.values()) if checks else None,
            "first_error_stage": trace.first_error_stage()}


def summarize(rows):
    labels = [{"expected": row.get("expected_primary"), "predicted": row.get("predicted_primary")}
              for row in rows if "expected_primary" in row]
    return {
        "case_accuracy": summarize_boolean(rows, "correct", "intent cases reaching a scoreable stage"),
        "classification": classification_metrics(labels) if labels else None,
    }
