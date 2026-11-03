"""Standalone YOLO inference service used by the main FastAPI backend.

The service loads ``backend/weather-api/models/2Ddetect/best.pt`` by default. Its response keeps
the legacy ``box``/``label``/``score`` aliases while publishing a versioned,
task-aware contract for future segmentation and 3D providers.
"""

import argparse
import asyncio
import base64
import binascii
import copy
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

import cv2
import numpy as np
import torch
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Request, Response as FastAPIResponse, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.inference.base import InferenceProvider
from app.inference.yolo import YoloProvider
from app.inference.runtime import inference_executor, gpu_resources, InferenceBusy


BACKEND_ROOT = Path(__file__).resolve().parent
from app.core.paths import migrated_backend_path
PROJECT_ROOT = BACKEND_ROOT.parent.parent
DEFAULT_MODEL_PATH = BACKEND_ROOT / "models" / "2Ddetect" / "best.pt"
DEFAULT_CLASSES_PATH = BACKEND_ROOT / "models" / "2Ddetect" / "classes.yaml"

load_dotenv(Path(__file__).resolve().parent / ".env")

# Keep Ultralytics settings/cache inside the backend instead of creating a
# top-level ``Ultralytics`` directory when the user's global config location
# is unavailable. Ultralytics checks whether the parent exists before it
# creates its own subdirectory, so create our default root up front.
if "YOLO_CONFIG_DIR" not in os.environ:
    ultralytics_config_root = BACKEND_ROOT / ".ultralytics"
    ultralytics_config_root.mkdir(parents=True, exist_ok=True)
    os.environ["YOLO_CONFIG_DIR"] = str(ultralytics_config_root)

CONF_THRESHOLD = float(os.getenv("INFERENCE_CONF_THRESHOLD", "0.25"))
INFERENCE_IOU = float(os.getenv("INFERENCE_IOU", "0.7"))
INFERENCE_IMAGE_SIZE = int(os.getenv("INFERENCE_IMAGE_SIZE", "1280"))
INFERENCE_MAX_DETECTIONS = int(os.getenv("INFERENCE_MAX_DETECTIONS", "300"))


def _default_device() -> str:
    configured = os.getenv("INFERENCE_DEVICE")
    if configured:
        return configured
    return "0" if torch.cuda.is_available() else "cpu"


def _configured_path(name: str, default: Path) -> Path:
    value = os.getenv(name)
    if not value:
        return default.resolve()
    path = Path(value).expanduser()
    if not path.is_absolute():
        # Keep pre-integration .env model paths working after the move.
        if path.parts[:2] == ("backend", "models"):
            path = Path("backend/weather-api") / Path(*path.parts[1:])
        path = PROJECT_ROOT / path
    return Path(migrated_backend_path(str(path))).resolve()


_providers: Dict[str, InferenceProvider] = {}
_provider_lock = threading.Lock()


def _build_detection_provider() -> YoloProvider:
    provider_name = os.getenv("INFERENCE_PROVIDER", "yolo").lower()
    if provider_name != "yolo":
        raise RuntimeError(
            f"Unsupported INFERENCE_PROVIDER={provider_name!r}; available: yolo"
        )
    return YoloProvider(
        model_path=_configured_path("INFERENCE_MODEL_PATH", DEFAULT_MODEL_PATH),
        classes_path=_configured_path("INFERENCE_CLASSES_PATH", DEFAULT_CLASSES_PATH),
        device=_default_device(),
        image_size=INFERENCE_IMAGE_SIZE,
        iou=INFERENCE_IOU,
        max_detections=INFERENCE_MAX_DETECTIONS,
    )


# Add future segmentation/3D adapters here without changing the HTTP schema.
PROVIDER_FACTORIES: Dict[str, Callable[[], InferenceProvider]] = {
    "detection": _build_detection_provider,
}


def get_provider(task: str = "detection") -> InferenceProvider:
    """Return the lazily created provider registered for a task."""
    factory = PROVIDER_FACTORIES.get(task)
    if factory is None:
        available = ", ".join(sorted(PROVIDER_FACTORIES))
        raise KeyError(f"Unsupported inference task {task!r}; available: {available}")
    with _provider_lock:
        if task not in _providers:
            _providers[task] = factory()
        return _providers[task]


app = FastAPI(title="Traffic Inference Service", version="2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class Base64DetectRequest(BaseModel):
    """Backward-compatible JSON request used by the main backend."""

    image: str
    confidence_threshold: float = Field(CONF_THRESHOLD, ge=0.0, le=1.0)
    classes: Optional[List[str]] = None


def _decode_image(image_bytes: bytes) -> np.ndarray:
    frame = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError("Invalid image data")
    return frame


def _decode_base64_image(image: str) -> bytes:
    encoded = image.strip()
    if encoded.startswith("data:"):
        try:
            encoded = encoded.split(",", 1)[1]
        except IndexError as exc:
            raise ValueError("Invalid image data URL") from exc
    try:
        return base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid base64 image data") from exc


def _parse_classes(classes: Optional[str]) -> Optional[List[str]]:
    if classes is None:
        return None
    return [value.strip() for value in classes.split(",") if value.strip()]


def _infer_raw(
    image_bytes: bytes,
    confidence: float,
    task: str = "detection",
    classes: Optional[List[str]] = None,
):
    frame = _decode_image(image_bytes)
    started_at = time.perf_counter()
    output = get_provider(task).predict(frame, confidence, classes=classes)
    inference_ms = round((time.perf_counter() - started_at) * 1000, 1)
    return output, frame, inference_ms


def _infer(*args, **kwargs):
    try:
        return inference_executor.submit(_infer_raw, *args, **kwargs).result()
    except InferenceBusy:
        raise HTTPException(status_code=429, detail="推理队列已满，请稍后重试") from None


async def _infer_async(*args, priority=1, **kwargs):
    try:
        return await inference_executor.run(_infer_raw, *args, _priority=priority, **kwargs)
    except InferenceBusy:
        raise HTTPException(status_code=429, detail="推理队列已满，请稍后重试") from None


def _build_response(output, inference_ms: float) -> dict:
    payload = {
        "schema_version": "1.0",
        "task": output.task,
        "detections": output.detections,
        "model": output.model,
        "timestamp": time.time(),
        "count": len(output.detections),
        "inference_ms": inference_ms,
        "coordinate_space": "image_pixels",
        "resources": {**gpu_resources.snapshot(), "device": _default_device()},
        "image": {
            "width": output.image_width,
            "height": output.image_height,
        },
        **output.extra,
    }
    # Existing callers are split between top-level and ``data`` payloads.
    return {**payload, "data": payload.copy()}


def _annotate_frame(frame: np.ndarray, detections: list) -> np.ndarray:
    annotated = frame.copy()
    for detection in detections:
        x1, y1, x2, y2 = map(int, detection["bbox"])
        label = detection["class_name"]
        score = detection["score"]
        color = (0, 255, 100)
        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
        text = f"{label} {score:.2f}"
        (text_width, text_height), _ = cv2.getTextSize(
            text, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1
        )
        text_top = max(0, y1 - text_height - 6)
        cv2.rectangle(
            annotated,
            (x1, text_top),
            (x1 + text_width + 2, max(y1, text_height + 6)),
            color,
            -1,
        )
        cv2.putText(
            annotated,
            text,
            (x1 + 1, max(text_height + 1, y1 - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (0, 0, 0),
            1,
        )
    return annotated


@app.get("/health")
def health(response: FastAPIResponse):
    """Report configuration without loading the model into GPU memory."""
    provider_health = get_provider("detection").health()
    model_exists = provider_health["model_exists"]
    status = "ok" if provider_health["loaded"] else (
            "not_loaded" if model_exists else "missing_model"
        )
    if status == "missing_model":
        response.status_code = 503
    return {
        "status": status,
        "model": f"YOLO({Path(provider_health['model_path']).stem})",
        "schema_version": "1.0",
        "available_tasks": sorted(PROVIDER_FACTORIES),
        "conf_threshold": CONF_THRESHOLD,
        "execution": {"max_concurrent": 1, "pending": inference_executor.pending},
        "resources": {**gpu_resources.snapshot(), "device": _default_device()},
        **provider_health,
    }


@app.post("/v1/infer/{task}")
async def infer_task(
    task: str,
    file: UploadFile = File(...),
    conf: float = CONF_THRESHOLD,
    classes: Optional[str] = None,
):
    """Versioned task endpoint shared by current and future providers."""
    try:
        output, _, inference_ms = await _infer_async(
            await file.read(), conf, task=task, classes=_parse_classes(classes)
        )
        return _build_response(output, inference_ms)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/detect/upload")
@app.post("/detect")
async def detect(
    file: UploadFile = File(...),
    conf: float = CONF_THRESHOLD,
    classes: Optional[str] = None,
    request: Request = None,
):
    """Run 2D detection; old and versioned endpoint names share one contract."""
    try:
        output, _, inference_ms = await _infer_async(
            await file.read(), conf, classes=_parse_classes(classes),
            priority=0 if request is not None and request.headers.get("x-weather-realtime") == "1" else 1,
        )
        return _build_response(output, inference_ms)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/detect/base64")
def detect_base64(request: Base64DetectRequest):
    try:
        image_bytes = _decode_base64_image(request.image)
        output, _, inference_ms = _infer(
            image_bytes,
            request.confidence_threshold,
            classes=request.classes,
        )
        return _build_response(output, inference_ms)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/detect/annotated")
async def detect_annotated(file: UploadFile = File(...), conf: float = CONF_THRESHOLD):
    try:
        output, frame, inference_ms = await _infer_async(await file.read(), conf)
        annotated = _annotate_frame(frame, output.detections)
        encoded, buffer = cv2.imencode(
            ".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 80]
        )
        if not encoded:
            raise RuntimeError("Failed to encode annotated image")
        response = _build_response(output, inference_ms)
        response["annotated_image"] = (
            "data:image/jpeg;base64," + base64.b64encode(buffer).decode("utf-8")
        )
        return response
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/detect/visualize")
async def detect_visualize(file: UploadFile = File(...), conf: float = CONF_THRESHOLD):
    try:
        output, frame, _ = await _infer_async(await file.read(), conf)
        annotated = _annotate_frame(frame, output.detections)
        encoded, buffer = cv2.imencode(
            ".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 80]
        )
        if not encoded:
            raise RuntimeError("Failed to encode annotated image")
        return Response(content=buffer.tobytes(), media_type="image/jpeg")
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Traffic YOLO inference service")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="Development only")
    parser.add_argument("--model", help="Override backend/weather-api/models/2Ddetect/best.pt")
    parser.add_argument("--classes", help="Override backend/weather-api/models/2Ddetect/classes.yaml")
    parser.add_argument("--device", help="Ultralytics device, for example 0 or cpu")
    parser.add_argument("--frame-access-log", action="store_true", help="Log every successful frame request (off by default)")
    args = parser.parse_args()

    if args.model:
        os.environ["INFERENCE_MODEL_PATH"] = args.model
    if args.classes:
        os.environ["INFERENCE_CLASSES_PATH"] = args.classes
    if args.device:
        os.environ["INFERENCE_DEVICE"] = args.device

    print(f"[InferenceServer] Starting on {args.host}:{args.port}")
    model_path = _configured_path("INFERENCE_MODEL_PATH", DEFAULT_MODEL_PATH)
    print(f"[InferenceServer] Model: {model_path}")
    print("[InferenceServer] Model loading is lazy (first inference request)")
    # This service never launches asyncio subprocesses.  On Windows the
    # selector loop is more stable for Uvicorn socket accepts and avoids the
    # Proactor WinError 64 failure seen after client disconnects/reconnects.
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        print("[InferenceServer] WindowsSelectorEventLoopPolicy enabled")
    log_config = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    if not args.frame_access_log:
        log_config.setdefault("filters", {})["inference_access"] = {"()": "app.inference.runtime.InferenceAccessFilter"}
        log_config["loggers"]["uvicorn.access"]["filters"] = ["inference_access"]
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        reload=args.reload,
        loop="asyncio",
        log_config=log_config,
    )
