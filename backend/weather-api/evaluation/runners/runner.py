import json
import time
from dataclasses import replace
from pathlib import Path

from evaluation.adapters.mock import collect_mock
from evaluation.adapters.inspection_intent import collect_intent
from evaluation.adapters.http_live import collect_http
from evaluation.core.datasets import filter_cases, load_dataset_selection
from evaluation.core.environment import environment_metadata
from evaluation.core.reporting import write_reports
from evaluation.core.traces import EvaluationTrace
from evaluation.evaluators import MODULES, load_evaluator


def _collector(case, config):
    if config.get("collector_options", {}).get("drop_history"):
        case = replace(case, history=[], previous_query=None)
    if config["mode"] == "mock":
        return collect_mock(case, config)
    if set(case.capabilities).intersection({"intent", "context", "routing", "tools"}):
        return collect_intent(case, config)
    if config["mode"] == "live":
        return collect_http(case, config)
    raise ValueError("hybrid case lacks a registered real-model adapter")


def run_evaluation(dataset_path, config, output, *, modules=("all",), categories=(), tags=(),
                   repeats=1, case_ids=()):
    dataset = load_dataset_selection(dataset_path, Path(__file__).resolve().parents[1] / "datasets")
    selected_modules = MODULES if "all" in modules else tuple(modules)
    cases = filter_cases(dataset.cases, categories=categories, tags=tags, case_ids=case_ids)
    predictions, per_module = [], {name: [] for name in selected_modules}
    for repetition in range(repeats):
        for case in cases:
            applicable = [name for name in selected_modules if name in case.capabilities]
            if not applicable:
                continue
            try:
                # One full-chain sample feeds every applicable metric.
                trace = _collector(case, config)
            except Exception as exc:
                # Capability/service unavailability is an explicit blocked stage,
                # never a fabricated prediction or a silently omitted sample.
                trace = EvaluationTrace(case.case_id, config["mode"],
                                        dict(config["components"]))
                trace.stage("collector", state="blocked",
                            error=f"{type(exc).__name__}: {exc}")
            for name in applicable:
                evaluator = load_evaluator(name)
                row = evaluator.evaluate(case, trace)
                row.update(module=name, repetition=repetition, mode=config["mode"],
                           category=case.category, tags=list(case.tags),
                           components=dict(trace.components), trace=trace.as_dict())
                if name == "intent":
                    row["expected_primary"] = case.expected.get("primary_intent")
                    row["predicted_primary"] = (row.get("semantic") or {}).get("primary_intent")
                per_module[name].append(row)
                predictions.append(row)
    metrics = {name: load_evaluator(name).summarize(rows) for name, rows in per_module.items()}
    environment = environment_metadata(config, dataset)
    environment.update(repeats=repeats, selected_modules=list(selected_modules), selected_cases=len(cases))
    write_reports(output, config=config, environment=environment,
                  module_metrics=metrics, predictions=predictions)
    return {"metrics": metrics, "predictions": predictions, "environment": environment}


def failed_case_ids(path):
    path = Path(path)
    if path.is_dir():
        path = path / "failures.jsonl"
    result = set()
    with path.open() as stream:
        for line in stream:
            value = json.loads(line)
            if value.get("first_error_stage") or value.get("correct") is False:
                result.add(value["case_id"])
    return result
