import math


def _percentile(values, fraction):
    if not values:
        return None
    values = sorted(values)
    index = max(0, math.ceil(len(values) * fraction) - 1)
    return values[index]


def latency_metrics(values):
    usable = [float(value) for value in values if value is not None]
    return {
        "mean_ms": sum(usable) / len(usable) if usable else None,
        "p50_ms": _percentile(usable, .50),
        "p95_ms": _percentile(usable, .95),
        "p99_ms": _percentile(usable, .99),
        "denominator": len(usable),
        "excluded_missing": len(values) - len(usable),
        "aggregation": "per completed sample; nearest-rank percentile",
    }
