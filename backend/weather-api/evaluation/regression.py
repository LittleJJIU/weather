"""Offline regression classification over two already-completed runs."""
import json
from collections import defaultdict
from pathlib import Path

from evaluation.core.reporting import compare_metrics


DEFAULT_THRESHOLDS = {"absolute": 0.0, "relative": 0.0}


def _load_rows(path):
    rows = {}
    with (Path(path) / "predictions.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            rows[(row["case_id"], row["module"], row.get("repetition", 0))] = row
    return rows


def _outcome(row):
    if row.get("correct") is True:
        return "pass"
    if row.get("correct") is False or row.get("first_error_stage"):
        return "fail"
    return "unavailable"


def compare(baseline, candidate, thresholds=None):
    baseline, candidate = Path(baseline), Path(candidate)
    left_env = json.loads((baseline / "environment.json").read_text())
    right_env = json.loads((candidate / "environment.json").read_text())
    compatibility = ("mode", "dataset_id", "dataset_version", "dataset_sha256",
                     "selected_modules", "selected_cases", "repeats", "components",
                     "model_configuration")
    mismatches = {key: [left_env.get(key), right_env.get(key)] for key in compatibility
                  if left_env.get(key) != right_env.get(key)}
    left, right = _load_rows(baseline), _load_rows(candidate)
    if set(left) != set(right):
        mismatches["sample_set"] = [len(left), len(right)]
    if mismatches:
        raise ValueError("incompatible evaluation runs: " + ", ".join(mismatches))
    groups = defaultdict(list)
    details = []
    for key in sorted(left):
        before, after = _outcome(left[key]), _outcome(right[key])
        label = ("unavailable" if "unavailable" in {before, after} else
                 "regressed" if before == "pass" and after == "fail" else
                 "fixed" if before == "fail" and after == "pass" else
                 "persistent_failure" if before == after == "fail" else "stable")
        item = {"case_id": key[0], "module": key[1], "repetition": key[2],
                "baseline": before, "candidate": after, "classification": label,
                "category": right[key].get("category"), "tags": right[key].get("tags", [])}
        groups[label].append(item); details.append(item)
    metric_deltas = compare_metrics(json.loads((baseline / "metrics.json").read_text()),
                                    json.loads((candidate / "metrics.json").read_text()))
    limits = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    metric_regressions = {}
    for name, value in metric_deltas.items():
        if not name.endswith((".value", "macro_f1")):
            continue
        relative = (value["delta"] / abs(value["baseline"])
                    if value["baseline"] not in (0, None) else None)
        if (value["delta"] < -limits["absolute"]
                and (relative is None or relative < -limits["relative"])):
            metric_regressions[name] = {**value, "relative_delta": relative}
    scenarios = defaultdict(lambda: {"fixed": 0, "regressed": 0,
                                      "persistent_failure": 0, "stable": 0,
                                      "unavailable": 0})
    for item in details:
        scenarios[item["category"]][item["classification"]] += 1
    return {"compatible": True, "baseline": str(baseline), "candidate": str(candidate),
            "thresholds": limits, "summary": {name: len(values) for name, values in groups.items()},
            "fixed_cases": groups["fixed"], "regressed_cases": groups["regressed"],
            "persistent_failures": groups["persistent_failure"], "stable_cases": groups["stable"],
            "unavailable_cases": groups["unavailable"],
            "scenario_changes": dict(scenarios), "metric_deltas": metric_deltas,
            "metric_regressions": metric_regressions}
