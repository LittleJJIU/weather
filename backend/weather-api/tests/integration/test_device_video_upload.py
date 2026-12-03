import asyncio
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi import UploadFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.api.v1 import devices


class DeviceVideoUploadTests(unittest.TestCase):
    def test_browser_video_is_saved_to_the_server_upload_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_path = root / "source.avi"
            writer = cv2.VideoWriter(
                str(source_path),
                cv2.VideoWriter_fourcc(*"MJPG"),
                5.0,
                (64, 48),
            )
            self.assertTrue(writer.isOpened())
            try:
                for value in (32, 96, 160):
                    frame = np.full((48, 64, 3), value, dtype=np.uint8)
                    writer.write(frame)
            finally:
                writer.release()

            upload_dir = root / "uploads"
            upload_dir.mkdir()
            upload = UploadFile(
                filename="../../camera.avi",
                file=io.BytesIO(source_path.read_bytes()),
            )

            with patch.object(devices, "DEVICE_VIDEO_DIR", upload_dir):
                result = asyncio.run(devices.upload_device_video(upload))

            saved_path = Path(result["path"])
            self.assertEqual(saved_path.parent, upload_dir.resolve())
            self.assertEqual(result["original_name"], "camera.avi")
            self.assertEqual(result["display_name"], "camera")
            self.assertTrue(saved_path.is_file())
            self.assertTrue(devices._is_readable_video(saved_path))


if __name__ == "__main__":
    unittest.main()
