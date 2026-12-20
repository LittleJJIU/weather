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
from evaluation.monitor import summarize as summarize_monitor
from evaluation.evaluators import intent, rag
from evaluation.evaluators import execution as execution_evaluator
from evaluation.evaluators import response as response_evaluator
from evaluation.adapters.mock import collect_mock
from evaluation.regression import compare as compare_regression
from tests.__main__ import _normalized_test_id


ROOT = Path(__file__).resolve().parents[2]


class EvaluationCoreTest(unittest.TestCase):
    def test_versioned_case_dataset_and_filters(self):
        dataset = load_dataset(ROOT / "evaluation/datasets/archive/legacy/intent/intent_core.v1.json")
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
        self.assertEqual(capabilities, {"intent", "execution", "rag", "response"})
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

    def test_run_comparison_includes_rag_quality_and_monitor_latency(self):
        with tempfile.TemporaryDirectory() as folder:
            left, right = Path(folder) / "left", Path(folder) / "right"
            left.mkdir(); right.mkdir()
            environment = {"mode": "live", "dataset_id": "rag", "dataset_version": "1",
                           "selected_modules": ["rag"], "components": {"rag": "bge"}}
            for path, recall, latency in ((left, .8, 120.0), (right, .8, 70.0)):
                (path / "environment.json").write_text(json.dumps(environment))
                (path / "metrics.json").write_text(json.dumps({"rag": {"recall_at_5": {"value": recall}}}))
                (path / "monitor.json").write_text(json.dumps({"stage_latency": {
                    "rag_retrieval_ms": {"mean_ms": latency}}}))
            result = compare_runs(left, right)
            self.assertEqual(result["metric_deltas"]["rag.recall_at_5.value"]["delta"], 0)
            self.assertEqual(result["monitor_deltas"]["stage_latency.rag_retrieval_ms.mean_ms"]["delta"], -50)

    def test_slot_denominator_requires_observation_and_distinguishes_null(self):
        case = BaseCase("x", "intent", "查询", expected={"primary_intent": "alarm_query",
                        "alarm_type": None, "final_query": {"alarm_type": None}})
        rows = []
        for state in ("blocked", "not_reached"):
            trace = EvaluationTrace("x", "mock", {})
            trace.stage("validated_intent", state)
            trace.stage("final_query", state)
            rows.append(intent.evaluate(case, trace))
            self.assertEqual(rows[-1]["slot_checks"], {"alarm_type": None, "final_query": None})
        trace.stage("validated_intent", value={"primary_intent": "alarm_query"})
        rows.append(intent.evaluate(case, trace))
        self.assertIs(rows[-1]["slot_checks"]["alarm_type"], False)
        trace.stage("validated_intent", value={"primary_intent": "alarm_query", "alarm_type": None})
        rows.append(intent.evaluate(case, trace))
        self.assertIsNone(rows[-1]["correct"])
        trace.stage("final_query", value={"alarm_type": None})
        rows.append(intent.evaluate(case, trace))
        self.assertTrue(rows[-1]["correct"])
        metric = intent.summarize(rows)["slot_accuracy"]
        self.assertEqual((metric["numerator"], metric["denominator"]), (3, 4))

    def test_execution_denominator_distinguishes_unavailable_missed_and_failed(self):
        calls = [{"name": "get_recent_alarms", "arguments": {}}]
        case = BaseCase("x", "execution", "查询", expected={"tool_calls": calls}, tags=["no-type"])
        trace = EvaluationTrace("x", "mock", {})
        trace.stage("execution_plan", "blocked")
        rows = [execution_evaluator.evaluate(case, trace)]
        self.assertIsNone(rows[-1]["task_success"])
        trace.stage("execution_plan", value={"agents": ["technical"]})
        rows.append(execution_evaluator.evaluate(case, trace))
        self.assertIs(rows[-1]["tool_call_correct"], False)
        self.assertIs(rows[-1]["task_success"], False)
        self.assertIsNone(rows[-1]["wrong_filter"])
        trace.tool_calls = calls
        trace.stage("tool_results", "not_reached")
        rows.append(execution_evaluator.evaluate(case, trace))
        self.assertIsNone(rows[-1]["task_success"])
        trace.stage("tool_results", value=[{"success": False}])
        rows.append(execution_evaluator.evaluate(case, trace))
        self.assertIs(rows[-1]["task_success"], False)
        trace.stage("tool_results", value=[{"success": True}])
        trace.stage("judge", "failed")
        rows.append(execution_evaluator.evaluate(case, trace))
        self.assertIs(rows[-1]["task_success"], True)
        metric = execution_evaluator.summarize(rows)
        self.assertEqual(metric["wrong_filter_rate"]["denominator"], 3)
        self.assertEqual(metric["task_success_rate"]["denominator"], 3)
        self.assertEqual(metric["task_success_rate"]["numerator"], 1)
        case.expected["response_facts"] = ["危险"]
        self.assertIsNone(execution_evaluator.evaluate(case, trace)["correct"])

    def test_macro_recall_weights_each_executed_reviewed_question_equally(self):
        rows = []
        for gold, hits in [(["a"], ["a"]), (["b", "c", "d"], []), ([], ["e"]), (["f"], None)]:
            case = BaseCase("x", "rag", "查询", expected={"gold_chunk_ids": gold})
            trace = EvaluationTrace("x", "mock", {})
            if hits is not None:
                trace.stage("retrieval", value={"chunk_ids": hits})
            rows.append(rag.evaluate(case, trace))
        for k in (3, 5):
            metric = rag.summarize(rows)[f"recall_at_{k}"]
            self.assertEqual((metric["value"], metric["numerator"], metric["denominator"]), (.5, 1, 2))
            self.assertEqual(metric["aggregation"], "macro")

    def test_wrong_filter_rate_only_scores_executed_no_type_plans(self):
        rows = [
            {"wrong_filter": False}, {"wrong_filter": True}, {"wrong_filter": None},
        ]
        metric = execution_evaluator.summarize(rows)["wrong_filter_rate"]
        self.assertEqual(metric["numerator"], 1)
        self.assertEqual(metric["denominator"], 2)
        self.assertEqual(metric["value"], .5)

    def test_tool_arguments_distinguish_missing_from_explicit_null(self):
        self.assertFalse(execution_evaluator._strict_equal({}, {"alarm_type": None}))

    def test_mock_adapter_never_builds_prediction_from_expected(self):
        case = BaseCase.from_dict({
            "case_id": "no-oracle-leak", "category": "single_turn", "message": "你好",
            "capabilities": ["intent"], "expected": {"primary_intent": "general_chat"},
        })
        trace = collect_mock(case, {"mode": "mock", "components": {"llm": "mock"}})
        self.assertEqual(trace.stages["collector"].state, "blocked")
        self.assertNotIn("intent", trace.stages)

    def test_response_low_judge_score_is_not_a_pass(self):
        case = BaseCase.from_dict({
            "case_id": "low-response", "category": "single_turn", "message": "解释",
            "capabilities": ["response"], "expected": {"minimum_response_score": 3.0},
        })
        trace = EvaluationTrace("low-response", "mock", {})
        trace.final_response = {"content": "不完整"}
        trace.stage("judge", "executed", value={name: {"score": 2, "reason": "low"}
                                                for name in response_evaluator.DIMENSIONS})
        row = response_evaluator.evaluate(case, trace)
        self.assertFalse(row["quality_pass"])
        self.assertFalse(row["correct"])

    def test_known_failure_comparison_normalizes_subtest_suffix(self):
        class FailedSubtest:
            def id(self):
                return "pkg.Case.test_method (value='unsafe')"
        self.assertEqual(_normalized_test_id(FailedSubtest()), "pkg.Case.test_method")

    def test_regression_classifies_cases_without_model_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            baseline, candidate = Path(folder) / "baseline", Path(folder) / "candidate"
            baseline.mkdir(); candidate.mkdir()
            environment = {"mode": "mock", "dataset_id": "x", "dataset_version": "1",
                "dataset_sha256": "abc", "selected_modules": ["intent"], "selected_cases": 2,
                "repeats": 1, "components": {"llm": "mock"}}
            for path in (baseline, candidate):
                (path / "environment.json").write_text(json.dumps(environment))
                (path / "metrics.json").write_text(json.dumps({"intent": {"accuracy": {"value": 1}}}))
            left = [{"case_id": "fixed", "module": "intent", "correct": False, "category": "multi_turn"},
                    {"case_id": "regressed", "module": "intent", "correct": True, "category": "single_turn"}]
            right = [{"case_id": "fixed", "module": "intent", "correct": True, "category": "multi_turn"},
                     {"case_id": "regressed", "module": "intent", "correct": False, "category": "single_turn"}]
            for path, rows in ((baseline, left), (candidate, right)):
                (path / "predictions.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
            result = compare_regression(baseline, candidate)
            self.assertEqual(result["summary"]["fixed"], 1)
            self.assertEqual(result["summary"]["regressed"], 1)

    def test_regression_does_not_count_unavailable_as_stable(self):
        with tempfile.TemporaryDirectory() as folder:
            baseline, candidate = Path(folder) / "baseline", Path(folder) / "candidate"
            baseline.mkdir(); candidate.mkdir()
            environment = {"mode": "mock", "dataset_id": "x", "dataset_version": "1",
                "dataset_sha256": "abc", "selected_modules": ["intent"], "selected_cases": 1,
                "repeats": 1, "components": {"llm": "mock"}, "model_configuration": {}}
            for path in (baseline, candidate):
                (path / "environment.json").write_text(json.dumps(environment))
                (path / "metrics.json").write_text("{}")
                (path / "predictions.jsonl").write_text(json.dumps({
                    "case_id": "missing", "module": "intent", "correct": None,
                    "category": "single_turn"}) + "\n")
            result = compare_regression(baseline, candidate)
            self.assertEqual(result["summary"]["unavailable"], 1)
            self.assertEqual(result["summary"].get("stable", 0), 0)

    def test_monitor_aggregates_embedding_events_not_process_counters(self):
        outcomes = [
            {"embedding_operation": "query", "embedding_outcome": "success",
             "embedding_backend": "bge-m3", "embedding_latency_ms": 10,
             "embedding_timed_out": False, "embedding_fallback_used": False,
             "embedding_recovered": True, "circuit_breaker_state": "CLOSED",
             "warmup_status": "ready", "timeout_count": 900, "recovery_count": 700},
            {"embedding_operation": "query", "embedding_outcome": "timeout",
             "embedding_backend": "ngram", "embedding_latency_ms": 20,
             "embedding_timed_out": True, "embedding_fallback_used": True,
             "embedding_recovered": False, "circuit_breaker_state": "OPEN",
             "warmup_status": "timeout", "timeout_count": 901, "recovery_count": 700},
            {"embedding_operation": "query", "embedding_outcome": "busy",
             "embedding_backend": "ngram", "embedding_latency_ms": 5,
             "embedding_timed_out": False, "embedding_fallback_used": True,
             "embedding_recovered": False, "circuit_breaker_state": "OPEN",
             "warmup_status": "scheduled", "timeout_count": 901, "recovery_count": 700,
             "embedding_events": [{"embedding_operation": "warmup",
                 "embedding_outcome": "failure", "embedding_backend": "bge-m3",
                 "embedding_latency_ms": 30, "embedding_timed_out": False,
                 "embedding_fallback_used": False, "embedding_recovered": False,
                 "circuit_breaker_state": "OPEN", "warmup_status": "failed"}]},
        ]
        observations = []
        for index, diagnostics in enumerate(outcomes):
            trace = EvaluationTrace(str(index), "live", {})
            trace.stage("diagnostics", value=diagnostics)
            trace.elapsed_ms = 1
            observations.append({"trace": trace})
        embedding = summarize_monitor(observations)["intent_embedding"]
        query = embedding["query"]
        self.assertEqual(query["actual_requests"], 3)
        self.assertEqual(query["backend_counts"], {"bge-m3": 1, "ngram": 2})
        self.assertEqual(query["timeout_rate"]["numerator"], 1)
        self.assertEqual(query["fallback_rate"]["value"], 2 / 3)
        self.assertEqual(query["recovery_count"], 1)
        self.assertEqual(query["latency"]["p95_ms"], 20)
        self.assertEqual(embedding["background_warmup"]["actual_requests"], 1)

    def test_pattern_fast_path_is_not_embedding_denominator(self):
        trace = EvaluationTrace("fast", "live", {})
        trace.stage("diagnostics", value={"recognition_source": "rule_fastpath",
            "embedding_outcome": None, "embedding_timed_out": None,
            "embedding_fallback_used": None, "embedding_recovered": None})
        trace.elapsed_ms = 1
        result = summarize_monitor([{"trace": trace}])["intent_embedding"]["query"]
        self.assertEqual(result["actual_requests"], 0)
        self.assertEqual(result["fallback_rate"]["denominator"], 0)
        self.assertEqual(result["latency"], "unavailable")


if __name__ == "__main__":
    unittest.main()
