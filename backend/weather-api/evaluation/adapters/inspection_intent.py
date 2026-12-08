"""Real IntentRecognizer adapter with raw/parsed/validated/final stage capture."""
import json
import time
from dataclasses import asdict, is_dataclass
from datetime import datetime
from unittest.mock import patch

from evaluation.core.traces import EvaluationTrace


def _jsonable(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if hasattr(value, "dict"):
        return _jsonable(value.dict())
    return str(value)


def collect_intent(case, config):
    from app.services import inspection_llm
    from app.services.inspection_agent.business_agents import get_agent_registry
    from app.services.inspection_agent.execution_planner import ExecutionPlanner
    from app.services.inspection_agent.intent_recognizer import IntentRecognizer
    from app.services.inspection_agent.intent_schemas import parse_model_intent
    from app.services.inspection_agent.memory.manager import InspectionContext
    from app.services.inspection_agent.query_context import (
        QueryResolution, merge_query_context, resolve_query_context,
    )
    from app.services.inspection_agent.time_ranges import SHANGHAI, now_shanghai

    started = time.monotonic()
    trace = EvaluationTrace(case.case_id, config["mode"], dict(config["components"]))
    reference = config.get("reference_time")
    now = datetime.fromisoformat(reference).astimezone(SHANGHAI) if reference else now_shanghai()
    previous = QueryResolution(**case.previous_query) if case.previous_query else None
    turns = [dict(item) for item in case.history]
    turns.append({"role": "user", "content": case.message})
    context = InspectionContext(turns, QueryResolution(case.message), previous_query_resolution=previous)
    raw = {"content": None, "model": None}
    complete = inspection_llm._complete

    def observed(*args, **kwargs):
        response, model = complete(*args, **kwargs)
        raw.update(content=response.get("content"), model=model)
        return response, model

    try:
        with patch.object(inspection_llm, "_complete", side_effect=observed):
            intent = IntentRecognizer().recognize(
                case.message, context=context,
                request_id="evaluation-" + case.case_id, now=now)
        if raw["content"] is not None:
            trace.stage("raw_model", value=dict(raw))
            try:
                parsed = parse_model_intent(raw["content"], message=case.message)
                trace.stage("parsed_intent", value=_jsonable(parsed))
            except Exception as error:
                trace.stage("parsed_intent", "failed", error=type(error).__name__)
        else:
            trace.stage("raw_model", "not_reached")
            trace.stage("parsed_intent", "not_reached")
        validated = _jsonable(intent)
        validated["recognition_source"] = intent.recognition_source
        trace.stage("validated_intent", value=validated)
        diagnostics = _jsonable(getattr(context, "intent_diagnostics", {}))
        trace.stage("diagnostics", value=diagnostics)
        trace.stage("pattern", value={
            "candidates": diagnostics.get("pattern_candidates", []),
            "matched_rule": diagnostics.get("matched_rule")})
        trace.stage("embedding", value={
            "backend": diagnostics.get("embedding_backend"),
            "candidates": diagnostics.get("embedding_candidates", []),
            "retrieved_example_ids": diagnostics.get("retrieved_example_ids", [])})
        trace.stage("validation", value={"status": diagnostics.get("validation_status")})
        trace.stage("fallback", value={
            "reason": diagnostics.get("fallback_reason"),
            "recognition_source": diagnostics.get("recognition_source")})
        if intent.recognition_source == "llm":
            resolution = merge_query_context(intent, case.message, previous, now)
        else:
            resolution = resolve_query_context(
                [{"role": "user", "content": case.message}], now, previous=previous)
        trace.stage("final_query", value=_jsonable(resolution))
        plan = ExecutionPlanner(get_agent_registry()).plan(intent, case.message, resolution)
        tasks = []
        for task in plan.tasks:
            tasks.append({"task_id": task.task_id, "agent": task.agent_name,
                          "task_type": task.task_type, "tool": task.tool_name,
                          "arguments": task.argument_dict(), "depends_on": list(task.depends_on)})
        plan_value = {"agents": [item["agent"] for item in tasks],
                      "dependencies": [item["depends_on"] for item in tasks], "tasks": tasks,
                      "clarification": plan.clarification}
        trace.stage("execution_plan", value=plan_value)
        trace.tool_calls = [{"name": item["tool"], "arguments": item["arguments"]}
                            for item in tasks if item["tool"]]
        trace.agent_calls = [{"name": item["agent"], "task_type": item["task_type"]}
                             for item in tasks]
        if raw["content"] is not None:
            trace.model_calls.append({"stage": "intent", "model": raw["model"],
                                      "input_tokens": None, "output_tokens": None,
                                      "thinking_enabled": config.get("thinking_enabled"),
                                      "cache_hit": None})
    except Exception as error:
        trace.stage("collector", "failed", error=type(error).__name__)
    trace.elapsed_ms = (time.monotonic() - started) * 1000
    return trace
