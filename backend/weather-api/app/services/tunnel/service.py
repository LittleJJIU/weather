"""Bounded frame processing. Detection always receives the untouched source."""
import base64
import io
import logging
import os
import threading
import time
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError

from .detector import DetectorError, YoloDetector

WEIGHTS_DIR = Path(__file__).resolve().parents[3] / 'models' / 'tunnel' / 'sci'
VARIANTS = {'easy': '轻度低光', 'medium': '中度低光', 'difficult': '重度低光'}
MAX_FRAME_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 4_000_000
logger = logging.getLogger(__name__)


class InvalidFrame(ValueError):
    pass


class ProcessingBusy(RuntimeError):
    pass


class ModelUnavailable(RuntimeError):
    pass


class DetectorUnavailable(RuntimeError):
    pass


class Detector(Protocol):
    @property
    def available(self) -> bool: ...

    def predict(self, original: np.ndarray, frame_id: int, confidence: float | None = None) -> list[dict]: ...


def decode_frame(payload: bytes) -> np.ndarray:
    if not payload or len(payload) > MAX_FRAME_BYTES:
        raise InvalidFrame('图像大小超出限制')
    try:
        with Image.open(io.BytesIO(payload)) as image:
            if image.format not in {'JPEG', 'PNG'} or image.width * image.height > MAX_PIXELS:
                raise InvalidFrame('图像格式或分辨率不支持')
            image.verify()
        image = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
        if image is None or min(image.shape[:2]) < 8:
            raise InvalidFrame('图像无法解码')
        return image
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError, cv2.error) as exc:
        raise InvalidFrame('图像无法解码') from exc


class TunnelService:
    def __init__(self, weights_dir: Path = WEIGHTS_DIR, detector: Detector | None = None):
        self.weights_dir = weights_dir
        self.detector = detector
        self._models = {}
        self._gate = threading.BoundedSemaphore(1)

    def status(self):
        return {
            'enhancementReady': any((self.weights_dir / f'{name}.pt').is_file() for name in VARIANTS),
            'variants': [{'id': name, 'name': label, 'available': (self.weights_dir / f'{name}.pt').is_file()}
                         for name, label in VARIANTS.items()],
            'detectorReady': self.detector is not None and self.detector.available,
            'detectionInput': 'original',
            'maxFrameBytes': MAX_FRAME_BYTES,
            'maxPixels': MAX_PIXELS,
        }

    def _enhancer(self, variant: str):
        if variant not in VARIANTS:
            raise InvalidFrame('增强模型无效')
        if variant not in self._models:
            weights = self.weights_dir / f'{variant}.pt'
            if not weights.is_file():
                raise ModelUnavailable('增强权重不可用')
            from .sci import SciEnhancer
            self._models[variant] = SciEnhancer(weights, os.getenv('TUNNEL_SCI_DEVICE', 'auto'))
        return self._models[variant]

    def process(self, payload: bytes, variant: str, frame_id: int, timestamp: float,
                detect: bool = False, confidence: float | None = None, enhance: bool = True,
                wait_seconds: float = 0):
        # Only the single background scheduler waits briefly at this gate.
        # Browser frame requests retain immediate busy rejection, so they
        # cannot build an inference queue or repeatedly jump a waiting worker.
        acquired = self._gate.acquire(timeout=min(.25, wait_seconds)) if wait_seconds > 0 else self._gate.acquire(blocking=False)
        if not acquired:
            raise ProcessingBusy('处理服务繁忙')
        try:
            if detect and (self.detector is None or not self.detector.available):
                raise DetectorUnavailable('检测权重未配置')
            original = decode_frame(payload)
            started = time.perf_counter()
            enhanced = self._enhancer(variant).enhance(original.copy()) if enhance else original
            enhancement_ms = (time.perf_counter() - started) * 1000 if enhance else 0
            # Enhancement and detection can be toggled independently. Detection
            # always uses source pixels, including while enhancement is active.
            detection_started = time.perf_counter()
            detections = self.detector.predict(original, frame_id, confidence) if detect else []
            detection_ms = (time.perf_counter() - detection_started) * 1000 if detect else 0
            ok, encoded = cv2.imencode('.jpg', enhanced, [cv2.IMWRITE_JPEG_QUALITY, 92])
            if not ok:
                raise ModelUnavailable('处理画面编码失败')
            return {
                'frameId': frame_id, 'timestamp': timestamp,
                'width': original.shape[1], 'height': original.shape[0],
                'image': 'data:image/jpeg;base64,' + base64.b64encode(encoded).decode('ascii'),
                'enhancementMs': round(enhancement_ms, 2),
                'enhancementApplied': enhance,
                'detectionMs': round(detection_ms, 2),
                'processingMs': round((time.perf_counter() - started) * 1000, 2),
                'originalBrightness': round(float(cv2.cvtColor(original, cv2.COLOR_BGR2GRAY).mean()), 1),
                'enhancedBrightness': round(float(cv2.cvtColor(enhanced, cv2.COLOR_BGR2GRAY).mean()), 1),
                'detections': detections, 'detectionInput': 'original',
            }
        except (InvalidFrame, ProcessingBusy, ModelUnavailable, DetectorUnavailable):
            raise
        except DetectorError as exc:
            logger.error('Tunnel detection failed (%s)', type(exc.__cause__ or exc).__name__)
            raise ModelUnavailable('检测服务不可用，请检查模型配置与运行设备') from exc
        except Exception as exc:
            # Never log the submitted frame or encoded image data.
            logger.error('Tunnel frame processing failed (%s)', type(exc).__name__)
            raise ModelUnavailable('画面处理服务不可用') from exc
        finally:
            self._gate.release()


service = TunnelService(detector=YoloDetector())
