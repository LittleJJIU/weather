import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import paths


class MigratedBackendPathTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.backend = self.root / "backend/weather-api"
        self.video = self.backend / "uploads/device_videos/camera.avi"
        self.video.parent.mkdir(parents=True)
        self.video.touch()
        self.patch = patch.multiple(paths, PROJECT_ROOT=self.root, BACKEND_ROOT=self.backend)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_old_absolute_upload_path_reads_moved_file(self):
        old = str(self.root / "backend/uploads/device_videos/camera.avi")
        self.assertEqual(paths.migrated_backend_path(old), str(self.video))

    def test_old_repository_relative_upload_path_reads_moved_file(self):
        self.assertEqual(
            paths.migrated_backend_path("backend/uploads/device_videos/camera.avi"),
            str(self.video),
        )

    def test_existing_paths_take_precedence_over_migration(self):
        old = self.root / "backend/uploads/device_videos/camera.avi"
        old.parent.mkdir(parents=True)
        old.touch()
        self.assertEqual(paths.migrated_backend_path(str(old)), str(old))
        self.assertEqual(paths.migrated_backend_path(str(self.video)), str(self.video))

    def test_streams_external_files_and_missing_paths_are_unchanged(self):
        values = ["", "simulation", "rtsp://localhost/camera", "https://localhost/video",
                  str(self.root / "external/camera.avi"), "backend/uploads/missing.avi"]
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(paths.migrated_backend_path(value), value)
