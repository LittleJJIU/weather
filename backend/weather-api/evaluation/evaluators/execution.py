"""Unified routing, tool-call and end-to-end business task evaluation."""
from evaluation.judges.deterministic import contains_all
from evaluation.metrics.tasks import rate_metric
from .common import required_outcome, stage_value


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
    alarm_calls = [call for call in actual_tools or [] if isinstance(call, dict) and call.get("name") == "get_recent_alarms"]
    wrong_filter = None
    if "no-type" in case.tags and alarm_calls:
        wrong_filter = any(call.get("arguments", {}).get("type") not in (None, "", "ALL")
                           for call in alarm_calls)
    expected_result = case.expected.get("business_result")
    result_stage = trace.stages.get("tool_results")
    result_correct = None
    if result_stage and result_stage.state == "executed":
        actual_result = result_stage.value
        if expected_result is not None:
            result_correct = _strict_equal(actual_result, expected_result)
        elif expected_tools:
            result_correct = (isinstance(actual_result, list) and len(actual_result) == len(expected_tools)
                              and all(isinstance(item, dict) and item.get("success") is True
                                      for item in actual_result))
    elif result_stage and result_stage.state == "failed":
        result_correct = False
    required_facts = case.expected.get("response_facts", [])
    response = trace.final_response or {}
    content = response.get("content") or response.get("message")
    facts_correct = contains_all(content, required_facts) if content is not None and required_facts else None
    expected_status = case.expected.get("status")
    status_correct = (response["status"] == expected_status
                      if expected_status is not None and "status" in response else None)
    required = []
    if expected_agents is not None:
        required.append(route_correct)
    if expected_tools is not None:
        required.append(tool_correct)
    if expected_result is not None or expected_tools:
        required.append(result_correct)
    if required_facts:
        required.append(facts_correct)
    if expected_status is not None:
        required.append(status_correct)
    task_success = required_outcome(required)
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
