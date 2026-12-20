"""Isolated in-process adapter for real Agent orchestration and business tools."""
import os
import time
from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import asdict, is_dataclass
from types import SimpleNamespace
from unittest.mock import patch

from evaluation.core.traces import EvaluationTrace


class _FixedToolRuntime:
    """Hybrid-only deterministic tool boundary; no handler or external I/O runs."""
    def execute(self, spec, context, args):
        from app.services.inspection_agent.tool_runtime import ToolExecution
        if spec.name == "get_recent_alarms":
            result = {"success": True, "source": "evaluation-hybrid-fixture",
                      "total": 1, "returned_count": 1,
                      "type": args.get("type"), "start_time": args.get("start_time"),
                      "end_time": args.get("end_time"),
                      "records": [{"id": "hybrid-alarm-1",
                                   "type_code": args.get("type") or "NORMAL",
                                   "createTime": args.get("end_time")}]}
        elif spec.name == "search_inspection_knowledge":
            result = {"success": True, "source": "inspection_knowledge",
                      "query": args.get("query", ""), "found": True,
                      "code": "knowledge_found", "returned_count": 1,
                      "chunks": [{"source_id": "hybrid-doc#hybrid-chunk",
                          "chunk_id": "hybrid-chunk", "document_id": "hybrid-doc",
                          "title": "隔离评测固定资料", "section": "固定业务工具",
                          "page": None, "source": "evaluation-hybrid-fixture",
                          "document_version": "1", "knowledge_status": "verified",
                          "approval_status": "评测夹具", "vector_score": 1.0, "rank": 1,
                          "content": "隔离评测固定知识结果，不代表生产知识库。",
                          "content_truncated": False}]}
        elif spec.name == "segment_crack_image":
            attachment = args.get("attachment_id", "0" * 32)
            result_id, overlay_id = "e" * 32, "f" * 32
            result = {"success": True, "result_id": result_id,
                      "attachment_id": attachment, "overlay_attachment_id": overlay_id,
                      "metrics": {"detected": True, "type": "普通裂缝", "width_unit": "px",
                                  "min_width_px": 1.0, "max_width_px": 2.0,
                                  "avg_width_px": 1.5, "crack_pixels": 10,
                                  "image_width": 16, "image_height": 12},
                      "result_url": "/api/v1/agent/inspection/perception-results/" + result_id}
        else:
            result = {"success": False, "code": "tool_unavailable",
                      "error": "Hybrid 固定工具未实现该能力。"}
        return ToolExecution(result, handler_executed=True, latency_ms=0.0,
                             breaker_backend="evaluation-hybrid")


def _value(value):
    if is_dataclass(value):
        return {key: _value(item) for key, item in asdict(value).items()}
    if hasattr(value, "dict"):
        return _value(value.dict())
    if isinstance(value, Mapping):
        return {key: _value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_value(item) for item in value]
    return value


def collect_full_pipeline(case, config):
    if config["mode"] not in {"hybrid", "live"}:
        raise ValueError("full pipeline adapter requires hybrid or live mode")
    if not config.get("isolated_environment"):
        raise ValueError("full pipeline evaluation requires isolated_environment=true")
    if case.extensions.get("side_effecting") and (
            config["mode"] == "hybrid" or not config.get("allow_side_effects")):
        raise ValueError("side-effecting case requires explicit isolated authorization")
    token_key = config.get("token_env")
    token = os.getenv(token_key) if token_key else None
    if config["mode"] == "live" and not token:
        raise ValueError("live evaluation token is unavailable")
    token = token or "evaluation-hybrid-isolated-token"
    from app.services.inspection_agent.execution_plan import thaw
    from app.services.inspection_agent.memory.manager import InspectionContext
    from app.services.inspection_agent.orchestrator import AgentOrchestrator
    from app.services.inspection_agent.intent_recognizer import IntentRecognizer
    from app.services.inspection_agent.intent_schemas import parse_model_intent
    from app.services.inspection_agent.query_context import QueryResolution
    from app.services import inspection_llm

    trace = EvaluationTrace(case.case_id, config["mode"], dict(config["components"]))
    captured = {"raw": None, "model": None, "validated": None}
    recognizer = IntentRecognizer()

    class ObservedRecognizer:
        def recognize(self, *args, **kwargs):
            complete = inspection_llm._complete

            def observed(*call_args, **call_kwargs):
                response, model = complete(*call_args, **call_kwargs)
                captured.update(raw=response.get("content"), model=model)
                return response, model

            with patch.object(inspection_llm, "_complete", side_effect=observed):
                value = recognizer.recognize(*args, **kwargs)
            captured["validated"] = value
            return value

    previous = QueryResolution(**case.previous_query) if case.previous_query else None
    turns = [dict(item) for item in case.history] + [{"role": "user", "content": case.message}]
    context = InspectionContext(turns, QueryResolution(case.message), previous_query_resolution=previous)
    started = time.monotonic()
    events = []
    with ExitStack() as stack:
        if config["mode"] == "hybrid":
            runtime = _FixedToolRuntime()
            stack.enter_context(patch("app.services.inspection_agent.orchestrator.get_tool_runtime",
                                      return_value=runtime))
            stack.enter_context(patch("app.services.inspection_agent.execution.get_tool_runtime",
                                      return_value=runtime))
        outcome = AgentOrchestrator(recognizer=ObservedRecognizer()).run(
            case.message, "evaluation-" + case.case_id,
            SimpleNamespace(id=config.get("evaluation_user_id", 1),
                            role=config.get("evaluation_role", "admin")),
            token, context_loader=lambda: context, trace=events)
    if captured["raw"] is not None:
        trace.stage("raw_model", value={"content": captured["raw"], "model": captured["model"]})
        try:
            trace.stage("parsed_intent", value=_value(parse_model_intent(
                captured["raw"], message=case.message)))
        except Exception as error:
            trace.stage("parsed_intent", state="failed", error=type(error).__name__)
    else:
        trace.stage("raw_model", state="not_reached")
        trace.stage("parsed_intent", state="not_reached")
    if captured["validated"] is not None:
        trace.stage("validated_intent", value=_value(captured["validated"]))
    if outcome.query_resolution is not None:
        trace.stage("final_query", value=_value(outcome.query_resolution))
    if outcome.execution_plan is not None:
        tasks = [{"task_id": item.task_id, "agent": item.agent_name, "task_type": item.task_type,
                  "tool": item.tool_name, "arguments": item.argument_dict(),
                  "depends_on": list(item.depends_on)} for item in outcome.execution_plan.tasks]
        trace.stage("execution_plan", value={"agents": [item["agent"] for item in tasks],
                                             "tasks": tasks})
    results, tool_calls = [], []
    for result in outcome.task_results:
        for event in thaw(result.evidence.get("tool_executions", ())):
            arguments = event.get("validated_arguments", {})
            tool_calls.append({"name": event.get("name"), "arguments": arguments})
            results.append(event.get("result"))
    trace.tool_calls = tool_calls
    if results:
        trace.stage("tool_results", value=results)
        knowledge = next((item for call, item in zip(tool_calls, results)
                          if call.get("name") == "search_inspection_knowledge"), None)
        chunks = (knowledge or {}).get("results") or (knowledge or {}).get("chunks")
        if isinstance(chunks, list):
            trace.stage("retrieval", value={"chunk_ids": [item.get("chunk_id") for item in chunks
                                                           if isinstance(item, dict) and item.get("chunk_id")],
                                             "results": _value(chunks)})
    trace.agent_calls = [{"name": item.agent_name, "status": item.status,
                          "task_id": getattr(item, "task_id", "")} for item in outcome.task_results]
    trace.final_response = {"status": outcome.status, "completion_status": outcome.completion_status,
                            "content": outcome.content,
                            "error_code": outcome.error_code, "sources": _value(outcome.sources)}
    diagnostics = _value(getattr(context, "intent_diagnostics", {}))
    diagnostics.update(timing=_value(outcome.timing), events=events)
    trace.stage("diagnostics", value=diagnostics)
    timing = outcome.timing or {}
    calls = timing.get("model_calls_by_stage", {})
    trace.model_calls = [{"stage": stage, "input_tokens": None, "output_tokens": None,
                          "cache_hit": None, "thinking_enabled": config.get("thinking_enabled")}
                         for stage, count in calls.items() for _ in range(count)]
    trace.elapsed_ms = timing.get("total_ms") or (time.monotonic() - started) * 1000
    return trace
