def rate_metric(numerator, denominator, *, scope, missing="null"):
    return {
        "value": numerator / denominator if denominator else None,
        "numerator": numerator,
        "denominator": denominator,
        "scope": scope,
        "aggregation": "micro",
        "missing": missing,
    }
