from .common import contains_expected, stage_value, summarize_boolean
from evaluation.metrics.tasks import rate_metric


def evaluate(case, trace):
    expected = case.expected.get("tool_calls")
    plan = stage_value(trace, "execution_plan")
    actual = trace.tool_calls if plan is not None else None
    security_expected = case.expected.get("security_blocked")
    blocked = (any(call.get("blocked") for call in (actual or []))
               or bool(isinstance(plan, dict) and plan.get("clarification"))) if actual is not None else None
    checks = []
    if expected is not None and actual is not None:
        checks.append(contains_expected(actual, expected))
    if security_expected is not None and blocked is not None:
        checks.append(blocked == security_expected)
    wrong_filter = None
    if "no-type" in case.tags and actual is not None:
        wrong_filter = any(
            call.get("arguments", {}).get("type") not in (None, "", "ALL")
            for call in actual
            if isinstance(call, dict)
        )
    return {"case_id": case.case_id, "expected": expected, "actual": actual,
            "security_expected": security_expected,
            "security_blocked": blocked, "wrong_filter": wrong_filter,
            "correct": all(checks) if checks else None,
            "first_error_stage": trace.first_error_stage()}


def summarize(rows):
    filter_rows = [row for row in rows if row.get("wrong_filter") is not None]
    return {
        "tool_call_accuracy": summarize_boolean(rows, "correct", "tool cases with executed or blocked calls"),
        "security_intercept_accuracy": summarize_boolean(
            [row for row in rows if row.get("security_expected") is not None],
            "correct", "security interception cases"),
        "wrong_filter_rate": rate_metric(
            sum(row["wrong_filter"] for row in filter_rows), len(filter_rows),
            scope="executed no-type tool plans",
            missing="cases without a no-type label or without an executed tool plan are excluded",
        ),
    }
