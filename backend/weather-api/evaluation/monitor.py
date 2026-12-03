"""Shared trace monitor; it never executes or repeats a request."""
from evaluation.metrics.latency import latency_metrics
from evaluation.metrics.tasks import rate_metric


def _rate(numerator, denominator, scope):
    return rate_metric(numerator, denominator, scope=scope,
                       missing="unavailable when the producing component exposes no value")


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
    return {
        "latency": latency_metrics([trace.elapsed_ms for trace in traces]),
        "stage_latency": {name: latency_metrics(values) for name, values in sorted(stage_values.items())},
        "llm_calls": {"total": len(model_calls),
                      "mean_per_request": len(model_calls) / len(traces) if traces else None},
        "token_usage": {"input_total": sum(input_tokens) if input_tokens else None,
                        "output_total": sum(output_tokens) if output_tokens else None,
                        "observed_calls": min(len(input_tokens), len(output_tokens)),
                        "status": "available" if input_tokens and output_tokens else "unavailable"},
        "cache_hit_rate": _rate(sum(cache), len(cache), "model calls exposing cache metadata"),
        "timeout_rate": _rate(timeouts, len(traces), "collected requests"),
        "error_rate": _rate(errors, len(traces), "collected requests"),
        "degradation_rate": _rate(degraded, len(traces), "collected requests"),
    }
