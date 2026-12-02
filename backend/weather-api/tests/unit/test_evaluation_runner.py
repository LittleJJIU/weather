"""Mock runner reuses one collected trace across applicable evaluators."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evaluation.core.config import load_config
from evaluation.runners import runner


ROOT = Path(__file__).resolve().parents[2]


class EvaluationRunnerTest(unittest.TestCase):
    def test_mock_run_writes_system_and_module_reports(self):
        config = load_config(ROOT / "evaluation/configs/mock.json")
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "run"
            with patch.object(runner, "collect_mock", wraps=runner.collect_mock) as collect:
                result = runner.run_evaluation(
                    ROOT / "evaluation/datasets/intent/intent_core.v1.json", config, output,
                    modules=("intent", "routing", "performance"), tags=("fastpath",))
            collect.assert_called_once()
            self.assertTrue((output / "report.md").is_file())
            self.assertTrue((output / "modules/intent.md").is_file())
            self.assertTrue((output / "predictions.jsonl").is_file())
            self.assertEqual(result["environment"]["selected_cases"], 1)
            self.assertEqual({row["module"] for row in result["predictions"]},
                             {"intent", "routing", "performance"})

    def test_mock_and_live_components_are_not_aggregated(self):
        config = load_config(ROOT / "evaluation/configs/mock.json")
        with tempfile.TemporaryDirectory() as folder:
            result = runner.run_evaluation(
                ROOT / "evaluation/datasets/intent/intent_core.v1.json", config,
                Path(folder) / "run", modules=("intent",), tags=("fastpath",))
        self.assertEqual(result["environment"]["mode"], "mock")
        self.assertEqual(result["environment"]["components"]["llm"], "mock")
        self.assertTrue(all(row["mode"] == "mock" for row in result["predictions"]))

    def test_full_suite_generates_all_eight_module_reports_without_duplicate_collection(self):
        config = load_config(ROOT / "evaluation/configs/mock.json")
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "run"
            result = runner.run_evaluation("all", config, output)
        self.assertEqual(set(result["metrics"]), {
            "intent", "context", "routing", "tools", "rag", "response", "e2e", "performance"})
        self.assertEqual(result["environment"]["dataset_id"], "suite/all")
        self.assertIn("generation_quality", result["metrics"]["rag"])
        self.assertEqual(result["metrics"]["context"]["long_term_memory_accuracy"]["denominator"], 1)

    def test_unavailable_adapter_is_reported_as_blocked_not_dropped(self):
        config = load_config(ROOT / "evaluation/configs/mock.json")
        with tempfile.TemporaryDirectory() as folder, patch.object(
                runner, "_collector", side_effect=RuntimeError("service unavailable")):
            result = runner.run_evaluation(
                ROOT / "evaluation/datasets/intent/intent_core.v1.json", config,
                Path(folder) / "run", modules=("intent",), tags=("fastpath",))
        row = result["predictions"][0]
        self.assertEqual(row["first_error_stage"], "collector")
        self.assertEqual(row["trace"]["stages"]["collector"]["state"], "blocked")


if __name__ == "__main__":
    unittest.main()
