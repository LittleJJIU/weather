from .common import summarize_boolean


def evaluate(case, trace):
    response = trace.final_response
    expected_status = case.expected.get("status", "success")
    actual_status = response.get("status") if isinstance(response, dict) else None
    return {"case_id": case.case_id, "expected_status": expected_status,
            "actual_status": actual_status,
            "correct": actual_status == expected_status if actual_status is not None else None,
            "first_error_stage": trace.first_error_stage()}


def summarize(rows):
    return {"task_success_rate": summarize_boolean(
        rows, "correct", "E2E cases producing a final response")}
