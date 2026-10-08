"""Ultralytics YOLO inference provider."""

from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import yaml

from .base import InferenceOutput, InferenceProvider


def _normalise_names(names: Any) -> Dict[int, str]:
    if isinstance(names, list):
        return {index: str(name) for index, name in enumerate(names)}
    if isinstance(names, dict):
        return {int(index): str(name) for index, name in names.items()}
    raise ValueError(f"Unsupported model class names: {names!r}")


class YoloProvider(InferenceProvider):
    """Load one local YOLO checkpoint and expose a stable project contract."""

    def __init__(
        self,
        model_path: Path,
        classes_path: Path,
        device: str,
        image_size: int = 1280,
        iou: float = 0.7,
        max_detections: int = 300,
    ) -> None:
        self.model_path = model_path
        self.classes_path = classes_path
        self.device = device
        self.image_size = image_size
        self.iou = iou
        self.max_detections = max_detections
        self.model = None
        self.model_name = model_path.stem
        self.model_task = "detection"

    def load(self) -> None:
        if self.model is not None:
            return
        if not self.model_path.is_file():
            raise FileNotFoundError(
                f"YOLO weights not found: {self.model_path}. "
                "Set INFERENCE_MODEL_PATH or copy the checkpoint to "
                "backend/weather-api/models/2Ddetect/best.pt."
            )
        if not self.classes_path.is_file():
            raise FileNotFoundError(f"Class configuration not found: {self.classes_path}")

        from ultralytics import YOLO

        with self.classes_path.open("r", encoding="utf-8") as handle:
            expected_names = _normalise_names(yaml.safe_load(handle)["names"])

        model = YOLO(str(self.model_path))
        actual_names = _normalise_names(model.names)
        if actual_names != expected_names:
            raise ValueError(
                "YOLO checkpoint classes do not match "
                "backend/weather-api/models/2Ddetect/classes.yaml: "
                f"model={actual_names}, config={expected_names}"
            )

        raw_task = str(getattr(model, "task", "detect"))
        self.model_task = "segmentation" if raw_task == "segment" else "detection"
        self.model = model

    def predict(
        self,
        frame: np.ndarray,
        confidence: float,
        classes: Optional[List[str]] = None,
    ) -> InferenceOutput:
        self.load()
        height, width = frame.shape[:2]
        names = _normalise_names(self.model.names)
        name_to_id = {name: class_id for class_id, name in names.items()}
        class_ids = None
        if classes is not None:
            class_ids = [name_to_id[name] for name in classes if name in name_to_id]
            if not class_ids:
                return InferenceOutput(
                    detections=[],
                    model=f"YOLO({self.model_name})",
                    task=self.model_task,
                    image_width=width,
                    image_height=height,
                )
        results = self.model.predict(
            source=frame,
            conf=confidence,
            iou=self.iou,
            imgsz=self.image_size,
            max_det=self.max_detections,
            device=self.device,
            verbose=False,
            save=False,
            classes=class_ids,
        )
        if not results:
            raise RuntimeError("YOLO returned no inference result")

        result = results[0]
        detections = []
        boxes = result.boxes
        polygons = result.masks.xy if result.masks is not None else []
        if boxes is not None:
            xyxy = boxes.xyxy.detach().cpu().tolist()
            confidences = boxes.conf.detach().cpu().tolist()
            classes = boxes.cls.detach().cpu().tolist()
            for index, (coordinates, score, class_id_value) in enumerate(
                zip(xyxy, confidences, classes)
            ):
                class_id = int(class_id_value)
                bbox = [round(float(value), 2) for value in coordinates]
                class_name = str(result.names[class_id])
                confidence_value = round(float(score), 6)
                detection = {
                    # Canonical fields used by new providers and clients.
                    "bbox": bbox,
                    "class_id": class_id,
                    "class_name": class_name,
                    "score": confidence_value,
                    # Legacy aliases retained for existing project clients.
                    "box": bbox,
                    "label": class_name,
                    "conf": confidence_value,
                }
                if index < len(polygons):
                    detection["segmentation"] = {
                        "format": "polygon",
                        "points": [
                            [round(float(x), 2), round(float(y), 2)]
                            for x, y in polygons[index].tolist()
                        ],
                    }
                detections.append(detection)

        return InferenceOutput(
            detections=detections,
            model=f"YOLO({self.model_name})",
            task=self.model_task,
            image_width=width,
            image_height=height,
        )

    def health(self) -> Dict[str, Any]:
        return {
            "provider": "ultralytics",
            "model_path": str(self.model_path),
            "model_exists": self.model_path.is_file(),
            "loaded": self.model is not None,
            "task": self.model_task,
            "device": self.device,
        }
