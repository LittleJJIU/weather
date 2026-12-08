"""Deterministic adapter for evaluator and report contracts, not model quality."""
import time

from evaluation.core.traces import EvaluationTrace


def collect_mock(case, config):
    started = time.monotonic()
    trace = EvaluationTrace(case.case_id, "mock", dict(config["components"]))
    prediction = case.extensions.get("mock_prediction")
    if prediction is None:
        trace.stage("collector", state="blocked", error="mock_prediction_unavailable")
        trace.elapsed_ms = (time.monotonic() - started) * 1000
        return trace
    intent_fields = {key: prediction[key] for key in (
        "primary_intent", "secondary_intents", "alarm_type", "alarm_type_mode",
        "is_follow_up", "time_semantic") if key in prediction}
    if intent_fields and "validated_intent" not in prediction:
        prediction = {**prediction, "validated_intent": intent_fields,
                      "parsed_intent": intent_fields, "raw_model": intent_fields}
    if "agents" in prediction and "execution_plan" not in prediction:
        prediction = {**prediction, "execution_plan": {
            "agents": prediction["agents"], "dependencies": prediction.get("dependencies", [])}}
    if "status" in prediction and "response" not in prediction:
        prediction = {**prediction, "response": {
            "status": prediction["status"], "content": prediction.get("response_content", "")}}
    for name, key in (("raw_model", "raw_model"), ("parsed_intent", "parsed_intent"),
                      ("validated_intent", "validated_intent"), ("final_query", "final_query"),
                      ("memory_context", "memory_context"), ("tool_results", "tool_results"),
                      ("execution_plan", "execution_plan"), ("retrieval", "retrieval"),
                      ("judge", "judge"), ("diagnostics", "diagnostics")):
        if key in prediction:
            trace.stage(name, value=prediction[key])
    trace.model_calls = list(prediction.get("model_calls", []))
    trace.tool_calls = list(prediction.get("tool_calls", []))
    trace.agent_calls = list(prediction.get("agent_calls", []))
    trace.final_response = prediction.get("response")
    trace.elapsed_ms = prediction.get("elapsed_ms", (time.monotonic() - started) * 1000)
    return trace
