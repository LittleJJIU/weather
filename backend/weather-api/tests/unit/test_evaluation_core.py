"""Deterministic contracts for the unified evaluation core."""
import json
import tempfile
import unittest
from pathlib import Path

from evaluation.core.cases import BaseCase
from evaluation.core.config import load_config
from evaluation.core.datasets import filter_cases, load_dataset, load_dataset_selection
from evaluation.core.reporting import compare_metrics, compare_runs
from evaluation.core.traces import EvaluationTrace
from evaluation.metrics.classification import classification_metrics
from evaluation.metrics.latency import latency_metrics
from evaluation.metrics.ranking import ranking_metrics
from evaluation.evaluators import tools as tools_evaluator
from tests.__main__ import _normalized_test_id


ROOT = Path(__file__).resolve().parents[2]


class EvaluationCoreTest(unittest.TestCase):
    def test_versioned_case_dataset_and_filters(self):
        dataset = load_dataset(ROOT / "evaluation/datasets/intent/intent_core.v1.json")
        self.assertEqual(dataset.version, "1.0.0")
        self.assertEqual(len(dataset.cases), 10)
        selected = filter_cases(dataset.cases, tags=("historical-regression",))
        self.assertEqual({item.case_id for item in selected}, {
            "intent-alarm-unspecified-month-001", "intent-alarm-history-isolation-001"})

    def test_case_schema_rejects_unknown_capability_and_bad_history(self):
        base = {"case_id": "x", "category": "intent", "message": "x",
                "expected": {"primary_intent": "general_chat"}}
        with self.assertRaises(ValueError):
            BaseCase.from_dict({**base, "capabilities": ["invented"]})
        with self.assertRaises(ValueError):
            BaseCase.from_dict({**base, "history": [{"role": "system", "content": "x"}]})

    def test_all_dataset_selection_has_every_capability(self):
        dataset = load_dataset_selection("all", ROOT / "evaluation/datasets")
        capabilities = {capability for case in dataset.cases for capability in case.capabilities}
        self.assertEqual(capabilities, {
            "intent", "context", "routing", "tools", "rag", "response", "e2e", "performance"})
        self.assertEqual(len(dataset.cases), len({case.case_id for case in dataset.cases}))

    def test_modes_and_component_accounting(self):
        mock = load_config(ROOT / "evaluation/configs/mock.json")
        hybrid = load_config(ROOT / "evaluation/configs/hybrid.json")
        self.assertEqual(mock["components"]["llm"], "mock")
        self.assertEqual(hybrid["components"]["llm"], "live")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "live.json"
            path.write_text(json.dumps({"mode": "live", "isolated_environment": False}))
            with self.assertRaises(ValueError):
                load_config(path)

    def test_stage_not_reached_is_not_a_wrong_prediction(self):
        trace = EvaluationTrace("x", "mock", {})
        self.assertIsNone(trace.stages.get("intent"))
        trace.stage("intent", "not_reached")
        self.assertEqual(trace.stages["intent"].state, "not_reached")
        self.assertIsNone(trace.first_error_stage())

    def test_metrics_publish_denominators_and_missing_values(self):
        classification = classification_metrics([
            {"expected": "a", "predicted": "a"}, {"expected": "b", "predicted": None}])
        self.assertEqual(classification["accuracy"]["denominator"], 1)
        self.assertEqual(classification["excluded_missing"], 1)
        ranking = ranking_metrics([{"gold_ids": ["x"], "ranked_ids": ["y", "x"]}], k=2)
        self.assertEqual(ranking["hit_at_2"]["value"], 1)
        self.assertEqual(ranking["mrr"]["value"], .5)
        latency = latency_metrics([1, 2, None, 100])
        self.assertEqual(latency["denominator"], 3)
        self.assertEqual(latency["excluded_missing"], 1)

    def test_metric_comparison_only_compares_compatible_numeric_leaves(self):
        value = compare_metrics({"x": {"value": .5, "scope": "a"}},
                                {"x": {"value": .75, "scope": "a"}})
        self.assertEqual(value["x.value"]["delta"], .25)

    def test_run_comparison_rejects_incompatible_modes(self):
        with tempfile.TemporaryDirectory() as folder:
            left, right = Path(folder) / "left", Path(folder) / "right"
            left.mkdir(); right.mkdir()
            for path, mode in ((left, "mock"), (right, "hybrid")):
                (path / "environment.json").write_text(json.dumps({
                    "mode": mode, "dataset_id": "x", "dataset_version": "1",
                    "selected_modules": ["intent"], "components": {}}))
                (path / "metrics.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "incompatible"):
                compare_runs(left, right)

    def test_wrong_filter_rate_only_scores_executed_no_type_plans(self):
        rows = [
            {"wrong_filter": False}, {"wrong_filter": True}, {"wrong_filter": None},
        ]
        metric = tools_evaluator.summarize(rows)["wrong_filter_rate"]
        self.assertEqual(metric["numerator"], 1)
        self.assertEqual(metric["denominator"], 2)
        self.assertEqual(metric["value"], .5)

    def test_known_failure_comparison_normalizes_subtest_suffix(self):
        class FailedSubtest:
            def id(self):
                return "pkg.Case.test_method (value='unsafe')"
        self.assertEqual(_normalized_test_id(FailedSubtest()), "pkg.Case.test_method")


if __name__ == "__main__":
    unittest.main()
