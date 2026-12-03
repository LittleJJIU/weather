"""Lazy, local-only YOLO26s inference for the tunnel's original frames."""
import math
import os
from pathlib import Path

import numpy as np

DETECTOR_WEIGHTS = Path(__file__).resolve().parents[3] / 'models' / 'tunnel' / 'yolo26s' / 'best.pt'
DETECTION_CLASSES = {0: 'person', 1: 'Safety helmet', 2: 'Reflective Vest'}


class DetectorError(RuntimeError):
    pass


class YoloDetector:
    """Called only while TunnelService holds its single-frame resource gate."""

    def __init__(self, weights: Path = DETECTOR_WEIGHTS):
        self.weights = weights
        self._model = None
        self._device = None

    @property
    def available(self) -> bool:
        return self.weights.is_file()

    def _load(self):
        if self._model is not None:
            return self._model
        if not self.available:
            raise DetectorError('检测权重未配置')
        import torch
        from ultralytics import YOLO

        device = os.getenv('TUNNEL_YOLO_DEVICE', 'auto')
        if device == 'auto':
            device = '0' if torch.cuda.is_available() else 'cpu'
        model = YOLO(str(self.weights), task='detect')
        if model.task != 'detect' or model.names != DETECTION_CLASSES:
            raise DetectorError('检测权重类别不匹配')
        self._device = device
        self._model = model
        return model

    def predict(self, original: np.ndarray, frame_id: int, confidence: float | None = None) -> list[dict]:
        try:
            # Each browser supplies its own threshold; never store a user's
            # setting on the shared model or rebuild the model when it changes.
            confidence = float(os.getenv('TUNNEL_YOLO_CONFIDENCE', '0.25') if confidence is None else confidence)
            if not math.isfinite(confidence) or not 0 < confidence < 1:
                raise DetectorError('检测置信度配置无效')
            model = self._load()
            result = model.predict(
                source=original, imgsz=640, conf=confidence,
                device=self._device, max_det=100, verbose=False, save=False,
            )[0]
            if result.boxes is None:
                return []
            # Ultralytics returns xyxy in source-image pixels, including when
            # inference uses a letterboxed 640-pixel tensor internally.
            xyxy = result.boxes.xyxy.detach().cpu().numpy()
            scores = result.boxes.conf.detach().cpu().numpy()
            classes = result.boxes.cls.detach().cpu().numpy()
            height, width = original.shape[:2]
            detections = []
            for box, score, class_id in zip(xyxy, scores, classes):
                if not np.isfinite(box).all() or not np.isfinite(score) or not np.isfinite(class_id):
                    continue
                name = DETECTION_CLASSES.get(int(class_id))
                x1, y1, x2, y2 = np.clip(box, [0, 0, 0, 0], [width, height, width, height])
                if name is None or x2 <= x1 or y2 <= y1:
                    continue
                detections.append({'class_name': name, 'score': float(score),
                                   'bbox': [float(x1), float(y1), float(x2), float(y2)]})
            return detections
        except DetectorError:
            raise
        except Exception as exc:
            raise DetectorError('检测模型加载或推理失败') from exc
