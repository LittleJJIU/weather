from .common import contains_expected, stage_value, summarize_boolean


def evaluate(case, trace):
    actual = stage_value(trace, "final_query")
    expected = case.expected.get("final_query")
    expected_memory = case.expected.get("memory_context")
    actual_memory = stage_value(trace, "memory_context")
    checks = []
    if expected is not None and actual is not None:
        checks.append(contains_expected(actual, expected))
    if expected_memory is not None and actual_memory is not None:
        checks.append(contains_expected(actual_memory, expected_memory))
    return {"case_id": case.case_id, "expected": expected, "actual": actual,
            "expected_memory": expected_memory, "actual_memory": actual_memory,
            "correct": all(checks) if checks else None,
            "first_error_stage": trace.first_error_stage()}


def summarize(rows):
    query_rows = [{"correct": contains_expected(row["actual"], row["expected"])
                   if row.get("expected") is not None and row.get("actual") is not None else None}
                  for row in rows]
    memory_rows = [{"correct": contains_expected(row["actual_memory"], row["expected_memory"])
                    if row.get("expected_memory") is not None and row.get("actual_memory") is not None else None}
                   for row in rows]
    return {
        "context_accuracy": summarize_boolean(rows, "correct", "context cases reaching all labeled stages"),
        "final_query_accuracy": summarize_boolean(
            query_rows, "correct", "context cases with expected and executed final query"),
        "long_term_memory_accuracy": summarize_boolean(
            memory_rows, "correct", "context cases with expected and executed memory context"),
    }
