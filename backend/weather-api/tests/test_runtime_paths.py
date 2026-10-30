import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core import paths


class RuntimeConfigPathTests(unittest.TestCase):
    def test_legacy_root_config_is_moved_to_runtime_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            backend_root = root / "backend" / "weather-api"
            config_root = root / ".runtime" / "weather-api" / "config"
            backend_root.mkdir(parents=True)
            legacy = backend_root / "camera_rules.json"
            legacy.write_text('{"camera-a": {}}', encoding="utf-8")

            with patch.object(paths, "BACKEND_ROOT", backend_root), patch.object(
                paths, "CONFIG_ROOT", config_root
            ):
                target = paths.runtime_config_path("camera_rules.json")

            self.assertEqual(target, config_root / "camera_rules.json")
            self.assertEqual(target.read_text(encoding="utf-8"), '{"camera-a": {}}')
            self.assertFalse(legacy.exists())

    def test_config_filename_cannot_escape_runtime_directory(self):
        with self.assertRaises(ValueError):
            paths.runtime_config_path("../outside.json")


if __name__ == "__main__":
    unittest.main()
