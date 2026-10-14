import asyncio
import subprocess
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app.api.v1.simulation_factory import GenConfig, generate_simulation_video


class SimulationFailureTests(unittest.TestCase):
    def assert_failure_detail(self, stdout, stderr, expected):
        result = subprocess.CompletedProcess([], 1, stdout=stdout, stderr=stderr)
        db = Mock()
        with patch("app.api.v1.simulation_factory.subprocess.run", return_value=result):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(generate_simulation_video(GenConfig(mode="factory"), db))
        self.assertEqual(raised.exception.status_code, 500)
        self.assertIn(expected, raised.exception.detail)
        db.add.assert_not_called()
        db.commit.assert_not_called()

    def test_import_failure_printed_to_stdout_is_reported(self):
        self.assert_failure_detail("CRITICAL: No module named panda3d", "", "No module named panda3d")

    def test_stderr_error_is_reported(self):
        self.assert_failure_detail("Initializing engine", "Unable to open render buffer", "Unable to open render buffer")

    def test_silent_exit_reports_return_code(self):
        self.assert_failure_detail(None, None, "Process exited with code 1")


if __name__ == "__main__":
    unittest.main()
