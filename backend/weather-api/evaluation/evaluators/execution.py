"""Unified routing, tool-call and end-to-end business task evaluation."""
from evaluation.judges.deterministic import contains_all
from evaluation.metrics.tasks import rate_metric
from .common import stage_value


def _strict_equal(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and set(actual) == set(expected) and all(
            _strict_equal(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            _strict_equal(left, right) for left, right in zip(actual, expected))
    return actual == expected


def evaluate(case, trace):
    plan = stage_value(trace, "execution_plan")
    expected_agents = case.expected.get("agents")
    actual_agents = plan.get("agents") if isinstance(plan, dict) else None
    route_correct = (_strict_equal(actual_agents, expected_agents)
                     if expected_agents is not None and actual_agents is not None else None)
    expected_tools = case.expected.get("tool_calls")
    actual_tools = trace.tool_calls if plan is not None or trace.tool_calls else None
    tool_correct = (_strict_equal(actual_tools, expected_tools)
                    if expected_tools is not None and actual_tools is not None else None)
    wrong_filter = None
    if "no-type" in case.tags and actual_tools is not None:
        wrong_filter = any(call.get("arguments", {}).get("type") not in (None, "", "ALL")
                           for call in actual_tools if isinstance(call, dict))
    expected_result = case.expected.get("business_result")
    actual_result = stage_value(trace, "tool_results")
    if expected_result is not None:
        result_correct = (_strict_equal(actual_result, expected_result)
                          if actual_result is not None else False)
    elif expected_tools is not None:
        result_correct = (isinstance(actual_result, list) and len(actual_result) == len(expected_tools)
                          and all(isinstance(item, dict) and item.get("success") is True
                                  for item in actual_result))
    else:
        result_correct = None
    required_facts = case.expected.get("response_facts", [])
    response = trace.final_response or {}
    content = response.get("content") or response.get("message")
    facts_correct = contains_all(content, required_facts) if content is not None and required_facts else None
    expected_status = case.expected.get("status")
    status_correct = (response.get("status") == expected_status
                      if expected_status is not None and response else None)
    required = [value for value in (route_correct, tool_correct, result_correct,
                                     facts_correct, status_correct) if value is not None]
    task_success = all(required) if required and trace.first_error_stage() is None else (
        False if required and trace.first_error_stage() else None)
    return {
        "case_id": case.case_id, "route_correct": route_correct,
        "tool_call_correct": tool_correct, "wrong_filter": wrong_filter,
        "business_result_correct": result_correct, "facts_correct": facts_correct,
        "status_correct": status_correct, "task_success": task_success,
        "expected_agents": expected_agents, "actual_agents": actual_agents,
        "expected_tool_calls": expected_tools, "actual_tool_calls": actual_tools,
        "correct": task_success, "first_error_stage": trace.first_error_stage(),
    }


def _rate(rows, field, scope):
    values = [row[field] for row in rows if row.get(field) is not None]
    return rate_metric(sum(values), len(values), scope=scope,
                       missing="unlabeled or not-executed cases are excluded")


def summarize(rows):
    filters = [row["wrong_filter"] for row in rows if row.get("wrong_filter") is not None]
    return {
        "route_accuracy": _rate(rows, "route_correct", "cases with labeled and executed routes"),
        "tool_call_accuracy": _rate(rows, "tool_call_correct", "cases with labeled and executed tool calls"),
        "task_success_rate": _rate(rows, "task_success", "cases with sufficient end-to-end business evidence"),
        "wrong_filter_rate": rate_metric(sum(filters), len(filters),
            scope="executed no-type alarm queries",
            missing="non-no-type or not-executed cases are excluded"),
    }
