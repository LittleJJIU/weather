import json
from datetime import datetime, timezone
from pathlib import Path


def dump_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n")


def write_reports(output, *, config, environment, module_metrics, monitor_metrics, predictions):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    dump_json(output / "config.json", config)
    dump_json(output / "environment.json", environment)
    dump_json(output / "metrics.json", module_metrics)
    dump_json(output / "monitor.json", monitor_metrics)
    with (output / "predictions.jsonl").open("w") as stream:
        for item in predictions:
            stream.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
    failures = [item for item in predictions
                if item.get("first_error_stage") or item.get("correct") is False]
    with (output / "failures.jsonl").open("w") as stream:
        for item in failures:
            stream.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
    reports = output / "modules"
    reports.mkdir()
    for name, metrics in module_metrics.items():
        rows = [item for item in predictions if item.get("module") == name]
        (reports / (name + ".md")).write_text(_module_markdown(name, metrics, rows))
    (reports / "monitor.md").write_text(_module_markdown("monitor", monitor_metrics, []))
    (output / "report.md").write_text(
        _system_markdown(environment, module_metrics, predictions, failures))


def _module_markdown(name, metrics, rows):
    failures = [row for row in rows if row.get("first_error_stage") or row.get("correct") is False]
    reasons = _failure_reasons(failures)
    return (f"# {name.title()} evaluation\n\n- Samples: {len(rows)}\n- Failures: {len(failures)}\n\n"
            + _reason_markdown(reasons)
            + "\n## Metrics\n\n"
            f"```json\n{json.dumps(metrics, ensure_ascii=False, indent=2)}\n```\n")


def _failure_reasons(failures):
    reasons = {}
    for row in failures:
        reason = row.get("first_error_stage") or "assertion_mismatch"
        reasons[reason] = reasons.get(reason, 0) + 1
    return reasons


def _reason_markdown(reasons):
    if not reasons:
        return "## Failure reasons\n\nNone.\n"
    lines = ["## Failure reasons", "", "| First error stage | Count |", "|---|---:|"]
    lines.extend(f"| {name} | {count} |" for name, count in sorted(reasons.items()))
    return "\n".join(lines) + "\n"


def _scenario_markdown(predictions):
    # A trace is shared by modules. De-duplicate it before latency/call totals.
    traces = {}
    for row in predictions:
        key = (row.get("case_id"), row.get("repetition"), row.get("mode"))
        traces.setdefault(key, (row.get("category", "unknown"), row.get("trace", {})))
    grouped = {}
    for category, trace in traces.values():
        item = grouped.setdefault(category, {"samples": 0, "latency": [], "calls": 0})
        item["samples"] += 1
        if trace.get("elapsed_ms") is not None:
            item["latency"].append(trace["elapsed_ms"])
        item["calls"] += len(trace.get("model_calls", []))
    lines = ["## Scenarios", "", "| Category | Samples | Mean latency (ms) | Model calls |",
             "|---|---:|---:|---:|"]
    for category, item in sorted(grouped.items()):
        mean = (sum(item["latency"]) / len(item["latency"])) if item["latency"] else None
        lines.append(f"| {category} | {item['samples']} | {mean if mean is not None else 'N/A'} | {item['calls']} |")
    return "\n".join(lines) + "\n"


def _system_markdown(environment, metrics, predictions, failures):
    components = "\n".join(f"  - {key}: `{value}`" for key, value in environment["components"].items())
    return ("# Inspection Agent evaluation report\n\n"
            f"- Generated: {datetime.now(timezone.utc).isoformat()}\n"
            f"- Mode: `{environment['mode']}`\n"
            f"- Dataset: `{environment['dataset_id']}@{environment['dataset_version']}`\n"
            f"- Git: `{environment['git_commit']}` (dirty={environment['git_dirty']})\n"
            f"- Predictions: {len(predictions)}\n- Failures: {len(failures)}\n- Components:\n{components}\n\n"
            "Mock, Hybrid and Live metrics are never aggregated together.\n\n"
            + _scenario_markdown(predictions) + "\n"
            + _reason_markdown(_failure_reasons(failures)) + "\n"
            + "## Modules\n\n" + "\n".join(f"- {name}" for name in metrics) + "\n")


def compare_metrics(baseline, candidate):
    def leaves(value, prefix=""):
        result = {}
        if isinstance(value, dict):
            for key, item in value.items():
                result.update(leaves(item, prefix + "." + key if prefix else key))
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            result[prefix] = value
        return result
    left, right = leaves(baseline), leaves(candidate)
    return {key: {"baseline": left[key], "candidate": right[key], "delta": right[key] - left[key]}
            for key in sorted(left.keys() & right.keys())}


def compare_runs(baseline, candidate):
    baseline, candidate = Path(baseline), Path(candidate)
    left_env = json.loads((baseline / "environment.json").read_text())
    right_env = json.loads((candidate / "environment.json").read_text())
    compatibility = ("mode", "dataset_id", "dataset_version", "selected_modules")
    mismatches = {key: [left_env.get(key), right_env.get(key)] for key in compatibility
                  if left_env.get(key) != right_env.get(key)}
    if mismatches:
        raise ValueError("incompatible evaluation runs: " + ", ".join(mismatches))
    deltas = compare_metrics(json.loads((baseline / "metrics.json").read_text()),
                             json.loads((candidate / "metrics.json").read_text()))
    left_monitor = json.loads((baseline / "monitor.json").read_text()) if (baseline / "monitor.json").exists() else {}
    right_monitor = json.loads((candidate / "monitor.json").read_text()) if (candidate / "monitor.json").exists() else {}
    monitor_deltas = compare_metrics(left_monitor, right_monitor)
    return {"compatible": True, "baseline": str(baseline), "candidate": str(candidate),
            "component_changes": {key: [left_env["components"].get(key), right_env["components"].get(key)]
                                  for key in left_env["components"]
                                  if left_env["components"].get(key) != right_env["components"].get(key)},
            "metric_deltas": deltas, "monitor_deltas": monitor_deltas}


def write_comparison(output, comparison):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    dump_json(output / "comparison.json", comparison)
    lines = ["# Evaluation comparison", "", f"- Baseline: `{comparison['baseline']}`",
             f"- Candidate: `{comparison['candidate']}`", "", "## Metric deltas", "",
             "| Metric | Baseline | Candidate | Delta |", "|---|---:|---:|---:|"]
    for key, value in comparison["metric_deltas"].items():
        lines.append(f"| {key} | {value['baseline']} | {value['candidate']} | {value['delta']} |")
    if comparison.get("monitor_deltas"):
        lines.extend(["", "## Monitor deltas", "",
                      "| Metric | Baseline | Candidate | Delta |", "|---|---:|---:|---:|"])
        for key, value in comparison["monitor_deltas"].items():
            lines.append(f"| {key} | {value['baseline']} | {value['candidate']} | {value['delta']} |")
    if "summary" in comparison:
        lines.extend(["", "## Case classification", ""] +
                     [f"- {key}: {value}" for key, value in comparison["summary"].items()])
    (output / "report.md").write_text("\n".join(lines) + "\n")
