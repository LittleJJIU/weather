from evaluation.metrics.latency import latency_metrics
from evaluation.metrics.tasks import rate_metric


def evaluate(case, trace):
    known_in = [call.get("input_tokens") for call in trace.model_calls if call.get("input_tokens") is not None]
    known_out = [call.get("output_tokens") for call in trace.model_calls if call.get("output_tokens") is not None]
    known_cache = [call.get("cache_hit") for call in trace.model_calls if call.get("cache_hit") is not None]
    return {"case_id": case.case_id, "elapsed_ms": trace.elapsed_ms,
            "model_calls": len(trace.model_calls),
            "input_tokens": sum(known_in) if known_in else None,
            "output_tokens": sum(known_out) if known_out else None,
            "token_usage_calls": min(len(known_in), len(known_out)),
            "thinking_calls": sum(bool(call.get("thinking_enabled")) for call in trace.model_calls),
            "cache_hits": sum(bool(value) for value in known_cache),
            "cache_observed_calls": len(known_cache),
            "timeouts": sum(stage.error == "timeout" for stage in trace.stages.values()),
            "degraded": bool((trace.final_response or {}).get("status") == "degraded")}


def summarize(rows):
    completed = [row for row in rows if row.get("elapsed_ms") is not None]
    return {
        "latency": latency_metrics([row.get("elapsed_ms") for row in rows]),
        "model_calls_total": sum(row["model_calls"] for row in rows),
        "model_calls_mean": (sum(row["model_calls"] for row in rows) / len(rows)) if rows else None,
        "input_tokens_total": (sum(row["input_tokens"] for row in rows if row["input_tokens"] is not None)
                               if any(row["input_tokens"] is not None for row in rows) else None),
        "output_tokens_total": (sum(row["output_tokens"] for row in rows if row["output_tokens"] is not None)
                                if any(row["output_tokens"] is not None for row in rows) else None),
        "token_usage_coverage": rate_metric(sum(row["token_usage_calls"] for row in rows),
                                            sum(row["model_calls"] for row in rows),
                                            scope="recorded model calls"),
        "cache_hit_rate": rate_metric(sum(row["cache_hits"] for row in rows),
                                      sum(row["cache_observed_calls"] for row in rows),
                                      scope="model calls exposing cache metadata"),
        "timeout_rate": rate_metric(sum(bool(row["timeouts"]) for row in rows), len(rows),
                                    scope="evaluated requests"),
        "degradation_rate": rate_metric(sum(row["degraded"] for row in rows), len(rows),
                                        scope="evaluated requests"),
        "completed_samples": len(completed),
    }
