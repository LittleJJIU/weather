import cv2
import os
import uuid
from typing import Tuple, Generator, Optional, Dict, Any
import numpy as np

class VideoProcessor:
    """
    Handles video reading and writing.
    """
    def __init__(self, output_dir: str = "static/videos"):
        self.output_dir = output_dir
        os.makedirs(self.output_dir, exist_ok=True)

    def start_recording(self, width: int, height: int, fps: float = 30.0) -> Tuple[str, cv2.VideoWriter]:
        """
        Initializes a VideoWriter.
        Returns: (relative_path, VideoWriter_object)
        """
        filename = f"{uuid.uuid4()}.mp4"
        filepath = os.path.join(self.output_dir, filename)
        
        fourcc = cv2.VideoWriter_fourcc(*'avc1')
        if not cv2.VideoWriter_fourcc(*'avc1'):
             fourcc = cv2.VideoWriter_fourcc(*'mp4v')

        writer = cv2.VideoWriter(filepath, fourcc, fps, (width, height))
        return filepath, writer

    def stop_recording(self, writer: cv2.VideoWriter):
        if writer:
            writer.release()

    def get_video_info(self, filepath: str) -> Optional[Dict[str, Any]]:
        if not os.path.exists(filepath):
            return None
        cap = cv2.VideoCapture(filepath)
        if not cap.isOpened():
            return None
        
        info = {
            "fps": cap.get(cv2.CAP_PROP_FPS),
            "frame_count": int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
            "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            "duration": 0
        }
        if info["fps"] > 0:
            info["duration"] = info["frame_count"] / info["fps"]
            
        cap.release()
        return info

    def stream_video_frames(self, filepath: str) -> Generator[Optional[np.ndarray], None, None]:
        """
        A generator that opens a video file and yields its frames one by one.
        """
        if not os.path.exists(filepath):
            print(f"Video file not found: {filepath}")
            return

        cap = cv2.VideoCapture(filepath)
        if not cap.isOpened():
            print(f"Could not open video file: {filepath}")
            return
            
        try:
            while cap.isOpened():
                ret, frame = cap.read()
                if not ret:
                    break
                yield frame
        finally:
            cap.release()
