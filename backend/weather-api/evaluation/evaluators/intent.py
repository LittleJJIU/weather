"""Unified single-turn and multi-turn intent/slot evaluation."""
from evaluation.metrics.classification import classification_metrics
from evaluation.metrics.tasks import rate_metric
from .common import contains_expected, stage_value


ENTITY_FIELDS = ("secondary_intents", "alarm_type", "alarm_type_mode", "is_follow_up", "time_semantic")


def evaluate(case, trace):
    raw = stage_value(trace, "raw_model")
    parsed = stage_value(trace, "parsed_intent")
    validated = stage_value(trace, "validated_intent")
    final_query = stage_value(trace, "final_query")
    semantic = {**(validated or {}), **((validated or {}).get("entities") or {})}
    expected_primary = case.expected.get("primary_intent")
    predicted_primary = semantic.get("primary_intent")
    expected_slots = dict(case.expected.get("slots") or {})
    if not expected_slots:
        expected_slots.update({key: case.expected[key] for key in ENTITY_FIELDS if key in case.expected})
        if "final_query" in case.expected:
            expected_slots["final_query"] = case.expected["final_query"]
    actual_slots = {key: semantic.get(key) for key in ENTITY_FIELDS}
    actual_slots["final_query"] = final_query
    slot_checks = {key: contains_expected(actual_slots.get(key), value)
                   for key, value in expected_slots.items()}
    return {
        "case_id": case.case_id, "expected_primary": expected_primary,
        "predicted_primary": predicted_primary, "expected_slots": expected_slots,
        "actual_slots": actual_slots, "slot_checks": slot_checks,
        "raw_model": raw, "parsed": parsed, "validated": validated,
        "final_query": final_query,
        "correct": ((expected_primary == predicted_primary) and all(slot_checks.values())
                    if expected_primary is not None and predicted_primary is not None else None),
        "first_error_stage": trace.first_error_stage(),
    }


def summarize(rows):
    classification = classification_metrics([
        {"expected": row.get("expected_primary"), "predicted": row.get("predicted_primary")}
        for row in rows])
    slots = [value for row in rows for value in row.get("slot_checks", {}).values()]
    return {
        "accuracy": classification["accuracy"],
        "macro_f1": classification["macro_f1"],
        "slot_accuracy": rate_metric(sum(slots), len(slots),
            scope="human-labeled intent/entity/final-query slots",
            missing="unlabeled slots and stages not reached are excluded"),
    }
