from evaluation.metrics.tasks import rate_metric


def stage_value(trace, name):
    stage = trace.stages.get(name)
    return stage.value if stage and stage.state == "executed" else None


def contains_expected(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and contains_expected(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            contains_expected(left, right) for left, right in zip(actual, expected))
    return actual == expected


def exact_fields(expected, actual, fields):
    if actual is None:
        return {field: None for field in fields}
    return {field: actual.get(field) == expected.get(field) for field in fields if field in expected}


def summarize_boolean(rows, field, scope):
    usable = [row[field] for row in rows if row.get(field) is not None]
    return rate_metric(sum(bool(value) for value in usable), len(usable), scope=scope)


def required_outcome(checks):
    """Observed mismatches fail. Success requires every labeled check."""
    if False in checks:
        return False
    return True if checks and None not in checks else None
