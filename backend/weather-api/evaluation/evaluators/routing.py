from evaluation.metrics.tasks import rate_metric
from .common import stage_value, summarize_boolean


def evaluate(case, trace):
    plan = stage_value(trace, "execution_plan")
    expected = case.expected.get("agents")
    actual = plan.get("agents") if isinstance(plan, dict) else None
    requested = set(expected or [])
    redundant = len([item for item in (actual or []) if item not in requested]) if actual is not None else None
    dependencies = plan.get("dependencies") if isinstance(plan, dict) else None
    expected_dependencies = case.expected.get("dependencies")
    checks = []
    if expected is not None and actual is not None:
        checks.append(actual == expected)
    if expected_dependencies is not None and dependencies is not None:
        checks.append(dependencies == expected_dependencies)
    return {"case_id": case.case_id, "expected_agents": expected, "actual_agents": actual,
            "redundant_calls": redundant, "correct": all(checks) if checks else None,
            "first_error_stage": trace.first_error_stage()}


def summarize(rows):
    eligible = [row for row in rows if row.get("redundant_calls") is not None]
    return {
        "routing_accuracy": summarize_boolean(rows, "correct", "routing cases reaching execution planning"),
        "redundant_agent_call_rate": rate_metric(
            sum(row["redundant_calls"] for row in eligible),
            sum(len(row.get("actual_agents") or []) for row in eligible),
            scope="executed agent calls in scoreable routing cases"),
    }
