"""Mock runner reuses one collected trace across applicable evaluators."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evaluation.core.config import load_config
from evaluation.runners import runner
from evaluation.adapters.full_pipeline import _FixedToolRuntime


ROOT = Path(__file__).resolve().parents[2]


class EvaluationRunnerTest(unittest.TestCase):
    def test_real_frozen_evidence_is_strictly_comparable_and_serializable(self):
        from evaluation.adapters.full_pipeline import collect_full_pipeline
        from evaluation.core.cases import BaseCase
        from evaluation.evaluators import execution
        from evaluation.judges.llm import attach_judgment
        config = load_config(ROOT / "evaluation/configs/hybrid.json")
        case = BaseCase("frozen", "single_turn", "查询最近三天危险裂缝告警",
                        capabilities=["execution", "response"])
        with patch("app.services.inspection_llm._complete", side_effect=AssertionError("offline")):
            trace = collect_full_pipeline(case, config)
        self.assertEqual(len(trace.tool_calls), 1)
        self.assertEqual(trace.tool_calls[0]["arguments"]["type"], "DANGER")
        with patch("app.services.inspection_llm.complete_summary", return_value=("{}", "judge")) as judge:
            attach_judgment(case, trace, config)
            judge.assert_called_once()
        payload = json.loads(judge.call_args.args[0][0]["content"])
        self.assertTrue(payload["tool_evidence"][0]["success"])
        report = json.dumps(trace.as_dict())
        self.assertNotIn("object at 0x", report)
        case.expected["tool_calls"] = json.loads(report)["tool_calls"]
        self.assertTrue(execution.evaluate(case, trace)["tool_call_correct"])
        case.expected["tool_calls"][0]["arguments"]["missing"] = None
        self.assertFalse(execution.evaluate(case, trace)["tool_call_correct"])

    def test_mock_run_writes_system_and_module_reports(self):
        config = load_config(ROOT / "evaluation/configs/mock.json")
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "run"
            with patch.object(runner, "collect_mock", wraps=runner.collect_mock) as collect:
                result = runner.run_evaluation(
                    ROOT / "tests/fixtures/evaluation_smoke.v1.json", config, output,
                    modules=("intent",))
            collect.assert_called_once()
            self.assertTrue((output / "report.md").is_file())
            self.assertTrue((output / "modules/intent.md").is_file())
            self.assertTrue((output / "predictions.jsonl").is_file())
            self.assertEqual(result["environment"]["selected_cases"], 4)
            self.assertEqual({row["module"] for row in result["predictions"]}, {"intent"})
            self.assertTrue((output / "monitor.json").is_file())

    def test_mock_and_live_components_are_not_aggregated(self):
        config = load_config(ROOT / "evaluation/configs/mock.json")
        with tempfile.TemporaryDirectory() as folder:
            result = runner.run_evaluation(
                ROOT / "tests/fixtures/evaluation_smoke.v1.json", config,
                Path(folder) / "run", modules=("intent",))
        self.assertEqual(result["environment"]["mode"], "mock")
        self.assertEqual(result["environment"]["components"]["llm"], "mock")
        self.assertTrue(all(row["mode"] == "mock" for row in result["predictions"]))

    def test_smoke_suite_generates_four_module_reports_and_monitor(self):
        config = load_config(ROOT / "evaluation/configs/mock.json")
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "run"
            result = runner.run_evaluation(ROOT / "tests/fixtures/evaluation_smoke.v1.json", config, output)
        self.assertEqual(set(result["metrics"]), {"intent", "execution", "rag", "response"})
        self.assertEqual(result["environment"]["dataset_id"], "fixtures/evaluation_smoke")
        self.assertEqual(result["metrics"]["execution"]["task_success_rate"]["value"], 1)
        self.assertEqual(result["metrics"]["rag"]["hit_at_3"]["value"], 1)
        self.assertEqual(result["metrics"]["response"]["overall_score"]["value"], 4.5)
        self.assertIn("latency", result["monitor"])

    def test_unavailable_adapter_is_reported_as_blocked_not_dropped(self):
        config = load_config(ROOT / "evaluation/configs/mock.json")
        with tempfile.TemporaryDirectory() as folder, patch.object(
                runner, "_collector", side_effect=RuntimeError("service unavailable")):
            result = runner.run_evaluation(
                ROOT / "tests/fixtures/evaluation_smoke.v1.json", config,
                Path(folder) / "run", modules=("intent",))
        row = result["predictions"][0]
        self.assertEqual(row["first_error_stage"], "collector")
        self.assertEqual(row["trace"]["stages"]["collector"]["state"], "blocked")

    def test_pending_candidate_cannot_run_with_real_model(self):
        config = load_config(ROOT / "evaluation/configs/hybrid.json")
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "human approval"):
                runner.run_evaluation(
                    ROOT / "evaluation/datasets/candidates/single_turn.v1.json", config,
                    Path(folder) / "run", modules=("intent",))

    def test_hybrid_fixed_runtime_returns_auditable_alarm_evidence(self):
        from types import SimpleNamespace
        execution = _FixedToolRuntime().execute(
            SimpleNamespace(name="get_recent_alarms"), None,
            {"type": None, "start_time": "2026-11-01 00:00:00",
             "end_time": "2026-12-01 00:00:00", "limit": 5})
        self.assertTrue(execution.handler_executed)
        self.assertFalse(execution.cached)
        self.assertTrue(execution.result["success"])
        self.assertIsNone(execution.result["type"])


if __name__ == "__main__":
    unittest.main()
