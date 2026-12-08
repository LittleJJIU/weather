"""Shared trace monitor; it never executes or repeats a request."""
from evaluation.metrics.latency import latency_metrics
from evaluation.metrics.tasks import rate_metric


def _rate(numerator, denominator, scope):
    return rate_metric(numerator, denominator, scope=scope,
                       missing="unavailable when the producing component exposes no value")


def _embedding_summary(events, *, available):
    if not available:
        return {"status": "unavailable",
                "reason": "intent embedding operation events were not exposed"}
    backends, outcomes, breakers = {}, {}, {}
    for event in events:
        backend = event.get("embedding_backend")
        outcome = event.get("embedding_outcome")
        state = event.get("circuit_breaker_state")
        if backend: backends[backend] = backends.get(backend, 0) + 1
        if outcome: outcomes[outcome] = outcomes.get(outcome, 0) + 1
        if state: breakers[state] = breakers.get(state, 0) + 1
    latencies = [event.get("embedding_latency_ms") for event in events
                 if isinstance(event.get("embedding_latency_ms"), (int, float))]
    fallback_count = sum(event.get("embedding_fallback_used") is True for event in events)
    timeout_count = sum(event.get("embedding_timed_out") is True for event in events)
    recovered = sum(event.get("embedding_recovered") is True for event in events)
    degraded = {name: count for name, count in outcomes.items() if name != "success"}
    return {
        "status": "available",
        "actual_requests": len(events),
        "backend_counts": backends,
        "latency": latency_metrics(latencies) if latencies else "unavailable",
        "fallback_rate": _rate(fallback_count, len(events), "intent embedding operation events"),
        "timeout_rate": _rate(timeout_count, len(events), "intent embedding operation events"),
        "degradation_reasons": degraded,
        "circuit_breaker_states": breakers,
        "recovery_count": recovered,
        "final_circuit_breaker_state": next((event.get("circuit_breaker_state")
            for event in reversed(events) if event.get("circuit_breaker_state")), "unavailable"),
        "final_warmup_status": next((event.get("warmup_status")
            for event in reversed(events) if event.get("warmup_status")), "unavailable"),
    }


def summarize(observations):
    traces = [item["trace"] for item in observations]
    model_calls = [call for trace in traces for call in trace.model_calls]
    input_tokens = [call["input_tokens"] for call in model_calls if call.get("input_tokens") is not None]
    output_tokens = [call["output_tokens"] for call in model_calls if call.get("output_tokens") is not None]
    cache = [call["cache_hit"] for call in model_calls if call.get("cache_hit") is not None]
    stage_values = {}
    for trace in traces:
        diagnostics = trace.stages.get("diagnostics")
        timing = (diagnostics.value or {}).get("timing", {}) if diagnostics and diagnostics.state == "executed" else {}
        for name, value in timing.items():
            if name.endswith("_ms") and isinstance(value, (int, float)):
                stage_values.setdefault(name, []).append(value)
        for name, stage in trace.stages.items():
            if stage.latency_ms is not None:
                stage_values.setdefault(name + "_ms", []).append(stage.latency_ms)
    errors = sum(any(stage.state in {"failed", "blocked"} for stage in trace.stages.values())
                 for trace in traces)
    timeouts = sum(any(stage.error and "timeout" in stage.error.lower() for stage in trace.stages.values())
                   for trace in traces)
    degraded = sum((trace.final_response or {}).get("status") == "degraded" for trace in traces)
    intent_diagnostics = []
    for trace in traces:
        stage = trace.stages.get("diagnostics")
        if stage and stage.state == "executed" and isinstance(stage.value, dict):
            intent_diagnostics.append(stage.value)
    embedding_instrumented = any("embedding_outcome" in item for item in intent_diagnostics)
    embedding_events = []
    for item in intent_diagnostics:
        if item.get("embedding_outcome"):
            embedding_events.append(item)
        for event in item.get("embedding_events", ()):
            if isinstance(event, dict) and event.get("embedding_outcome"):
                embedding_events.append(event)
    query_embedding_events = [item for item in embedding_events
                              if item.get("embedding_operation", "query") == "query"]
    warmup_embedding_events = [item for item in embedding_events
                               if item.get("embedding_operation") == "warmup"]
    fast_paths = sum(item.get("recognition_source") == "rule_fastpath" for item in intent_diagnostics)
    fallbacks = sum(item.get("recognition_source") in {
        "rule_fallback", "embedding_fallback", "hybrid_fallback"} for item in intent_diagnostics)
    backends = {}
    sources = {}
    for item in intent_diagnostics:
        backend = item.get("embedding_backend")
        source = item.get("recognition_source")
        if backend: backends[backend] = backends.get(backend, 0) + 1
        if source: sources[source] = sources.get(source, 0) + 1
    return {
        "latency": latency_metrics([trace.elapsed_ms for trace in traces]),
        "stage_latency": {name: latency_metrics(values) for name, values in sorted(stage_values.items())},
        "llm_calls": {"total": len(model_calls),
                      "mean_per_request": len(model_calls) / len(traces) if traces else None},
        "intent_recognition": {
            "observed_requests": len(intent_diagnostics),
            "pattern_fast_path_rate": (fast_paths / len(intent_diagnostics)
                                       if intent_diagnostics else None),
            "fallback_rate": (fallbacks / len(intent_diagnostics)
                              if intent_diagnostics else None),
            "embedding_backends": backends or None,
            "recognition_sources": sources or None,
            "llm_intent_calls": sum(call.get("stage") == "intent" for call in model_calls),
        },
        "intent_embedding": {
            "query": _embedding_summary(query_embedding_events, available=embedding_instrumented),
            "background_warmup": _embedding_summary(
                warmup_embedding_events,
                available=any("embedding_events" in item for item in intent_diagnostics)),
            "note": "per-operation events only; process cumulative counters are not summed",
        },
        "token_usage": {"input_total": sum(input_tokens) if input_tokens else None,
                        "output_total": sum(output_tokens) if output_tokens else None,
                        "observed_calls": min(len(input_tokens), len(output_tokens)),
                        "status": "available" if input_tokens and output_tokens else "unavailable"},
        "cache_hit_rate": _rate(sum(cache), len(cache), "model calls exposing cache metadata"),
        "timeout_rate": _rate(timeouts, len(traces), "collected requests"),
        "error_rate": _rate(errors, len(traces), "collected requests"),
        "degradation_rate": _rate(degraded, len(traces), "collected requests"),
    }
