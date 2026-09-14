"""
远端推理服务器 (Inference Server)
==================================
独立运行的 FastAPI 服务，暴露目标检测接口。
可部署在本地或远端 GPU 服务器，主服务通过 HTTP 调用它。

启动方式:
    python inference_server.py
    # 或指定端口/主机:
    python inference_server.py --host 0.0.0.0 --port 8001

接口:
    GET  /health          - 健康检查，返回模型状态
    POST /detect          - 检测：接受图片，返回检测结果 JSON
    POST /detect/annotated - 检测：返回结果 + 标注后图片 base64
"""

import argparse
import base64
import binascii
import time
import os
import sys
import numpy as np
import cv2

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field
import uvicorn

app = FastAPI(title="CV Inference Server", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- 模型加载 (延迟加载) ---
_model = None
_model_type = "none"
_device_name = "cpu"


def get_model():
    """获取或初始化检测模型（懒加载）"""
    global _model, _model_type, _device_name

    if _model is not None:
        return _model

    import torch
    _device_name = "cuda" if torch.cuda.is_available() else "cpu"

    # 优先尝试加载自定义模型权重（放在 inference_server.py 同目录下）
    script_dir = os.path.dirname(os.path.abspath(__file__))
    custom_weights = os.path.join(script_dir, "custom_model.pt")

    if os.path.exists(custom_weights):
        try:
            # 尝试用 ultralytics YOLO 加载
            from ultralytics import YOLO
            _model = YOLO(custom_weights)
            _model_type = f"Custom({os.path.basename(custom_weights)})"
            print(f"[InferenceServer] Loaded custom model: {custom_weights} on {_device_name}")
            return _model
        except Exception as e:
            print(f"[InferenceServer] Failed to load custom model: {e}")

    # 回退：Torchvision Faster R-CNN（标准 COCO 模型，不需要额外权重）
    try:
        import torchvision
        from torchvision.models.detection import (
            fasterrcnn_resnet50_fpn,
            FasterRCNN_ResNet50_FPN_Weights,
        )

        print(f"[InferenceServer] Loading Faster R-CNN on {_device_name}...")
        weights = FasterRCNN_ResNet50_FPN_Weights.DEFAULT
        _model = fasterrcnn_resnet50_fpn(weights=weights)
        _model.to(_device_name)
        _model.eval()
        _model_type = f"FasterRCNN-ResNet50 ({_device_name})"
        print("[InferenceServer] Faster R-CNN loaded.")
        return _model
    except Exception as e:
        print(f"[InferenceServer] Failed to load Faster R-CNN: {e}")

    # 最后回退：YOLO nano（会自动下载）
    try:
        from ultralytics import YOLO
        _model = YOLO("yolov8n.pt")
        _model_type = f"YOLOv8n ({_device_name})"
        print("[InferenceServer] YOLOv8n loaded as fallback.")
        return _model
    except Exception as e:
        raise RuntimeError(f"No model available: {e}")


COCO_LABELS = [
    '__background__', 'person', 'bicycle', 'car', 'motorcycle', 'airplane', 'bus',
    'train', 'truck', 'boat', 'traffic light', 'fire hydrant', 'N/A', 'stop sign',
    'parking meter', 'bench', 'bird', 'cat', 'dog', 'horse', 'sheep', 'cow',
    'elephant', 'bear', 'zebra', 'giraffe', 'N/A', 'backpack', 'umbrella', 'N/A', 'N/A',
    'handbag', 'tie', 'suitcase', 'frisbee', 'skis', 'snowboard', 'sports ball',
    'kite', 'baseball bat', 'baseball glove', 'skateboard', 'surfboard', 'tennis racket',
    'bottle', 'N/A', 'wine glass', 'cup', 'fork', 'knife', 'spoon', 'bowl',
    'banana', 'apple', 'sandwich', 'orange', 'broccoli', 'carrot', 'hot dog', 'pizza',
    'donut', 'cake', 'chair', 'couch', 'potted plant', 'bed', 'N/A', 'dining table',
    'N/A', 'N/A', 'toilet', 'N/A', 'tv', 'laptop', 'mouse', 'remote', 'keyboard',
    'cell phone', 'microwave', 'oven', 'toaster', 'sink', 'refrigerator', 'N/A', 'book',
    'clock', 'vase', 'scissors', 'teddy bear', 'hair drier', 'toothbrush'
]

CONF_THRESHOLD = float(os.getenv("INFERENCE_CONF_THRESHOLD", "0.45"))


class Base64DetectRequest(BaseModel):
    """Backward-compatible JSON request used by the main backend."""

    image: str
    confidence_threshold: float = Field(CONF_THRESHOLD, ge=0.0, le=1.0)


def _run_fasterrcnn(model, frame: np.ndarray, conf: float):
    """Faster R-CNN 推理"""
    import torch
    import torchvision

    img_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    img_tensor = torchvision.transforms.functional.to_tensor(img_rgb).to(_device_name)

    with torch.no_grad():
        predictions = model([img_tensor])

    pred = predictions[0]
    boxes = pred['boxes'].cpu().numpy()
    labels_arr = pred['labels'].cpu().numpy()
    scores_arr = pred['scores'].cpu().numpy()

    detections = []
    for box, label, score in zip(boxes, labels_arr, scores_arr):
        if score >= conf:
            x1, y1, x2, y2 = box.astype(int).tolist()
            class_name = COCO_LABELS[label] if label < len(COCO_LABELS) else str(label)
            detections.append({
                "box": [x1, y1, x2, y2],
                "label": class_name,
                "score": float(score),
            })
    return detections


def _run_yolo(model, frame: np.ndarray, conf: float):
    """YOLO 推理"""
    results = model(frame, verbose=False, conf=conf)
    detections = []
    for res in results:
        for box in res.boxes:
            x1, y1, x2, y2 = [int(v) for v in box.xyxy[0].tolist()]
            score = float(box.conf[0])
            cls = int(box.cls[0])
            label = model.names[cls]
            detections.append({
                "box": [x1, y1, x2, y2],
                "label": label,
                "score": score,
            })
    return detections


def _detect(image_bytes: bytes, conf: float = CONF_THRESHOLD):
    """核心检测逻辑，返回 (detections, frame)"""
    nparr = np.frombuffer(image_bytes, np.uint8)
    frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError("Invalid image data")

    model = get_model()

    # 判断模型类型
    try:
        # Torchvision model 的 __class__ 不包含 'YOLO'
        if hasattr(model, 'predict') and hasattr(model, 'names'):
            detections = _run_yolo(model, frame, conf)
        else:
            detections = _run_fasterrcnn(model, frame, conf)
    except Exception as e:
        raise RuntimeError(f"Inference failed: {e}")

    return detections, frame


def _build_detection_response(detections: list, elapsed: float | None = None) -> dict:
    """Return both the current flat payload and the legacy ``data`` wrapper."""
    payload = {
        "detections": detections,
        "model": _model_type,
        "timestamp": time.time(),
        "count": len(detections),
    }
    if elapsed is not None:
        payload["inference_ms"] = round(elapsed * 1000, 1)

    return {**payload, "data": payload.copy()}


def _decode_base64_image(image: str) -> bytes:
    """Decode plain base64 or a data-URL image."""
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


def _annotate_frame(frame: np.ndarray, detections: list) -> np.ndarray:
    """Draw detections on a copy of a BGR frame."""
    annotated = frame.copy()
    for detection in detections:
        x1, y1, x2, y2 = detection["box"]
        label = detection["label"]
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
def health():
    """健康检查"""
    model_ready = _model is not None
    return {
        "status": "ok" if model_ready else "loading",
        "model": _model_type if model_ready else "not_loaded",
        "device": _device_name,
        "conf_threshold": CONF_THRESHOLD,
    }


@app.post("/detect/upload")
@app.post("/detect")
async def detect(file: UploadFile = File(...), conf: float = CONF_THRESHOLD):
    """
    接受图片文件，返回检测结果列表。

    Returns:
        {
            "detections": [{"box": [x1,y1,x2,y2], "label": str, "score": float}, ...],
            "model": str,
            "timestamp": float,
            "count": int
        }
    """
    try:
        image_bytes = await file.read()
        t0 = time.time()
        detections, _ = _detect(image_bytes, conf)
        elapsed = time.time() - t0

        return _build_detection_response(detections, elapsed)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/detect/base64")
def detect_base64(request: Base64DetectRequest):
    """Accept the legacy JSON/base64 request format used by ``detect/frame``."""
    try:
        image_bytes = _decode_base64_image(request.image)
        t0 = time.time()
        detections, _ = _detect(image_bytes, request.confidence_threshold)
        return _build_detection_response(detections, time.time() - t0)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/detect/annotated")
async def detect_annotated(file: UploadFile = File(...), conf: float = CONF_THRESHOLD):
    """
    接受图片文件，返回检测结果 + 标注后图片（base64 JPEG）。

    Returns:
        {
            "detections": [...],
            "annotated_image": "data:image/jpeg;base64,...",
            "model": str,
            "timestamp": float,
            "count": int
        }
    """
    try:
        image_bytes = await file.read()
        detections, frame = _detect(image_bytes, conf)

        annotated = _annotate_frame(frame, detections)

        _, buffer = cv2.imencode('.jpg', annotated, [cv2.IMWRITE_JPEG_QUALITY, 80])
        b64 = base64.b64encode(buffer).decode('utf-8')

        return {
            "detections": detections,
            "annotated_image": f"data:image/jpeg;base64,{b64}",
            "model": _model_type,
            "timestamp": time.time(),
            "count": len(detections),
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/detect/visualize")
async def detect_visualize(file: UploadFile = File(...), conf: float = CONF_THRESHOLD):
    """Return a raw annotated JPEG for compatibility with older callers."""
    try:
        image_bytes = await file.read()
        detections, frame = _detect(image_bytes, conf)
        annotated = _annotate_frame(frame, detections)
        encoded, buffer = cv2.imencode(
            ".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 80]
        )
        if not encoded:
            raise RuntimeError("Failed to encode annotated image")
        return Response(content=buffer.tobytes(), media_type="image/jpeg")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CV Inference Server")
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8001, help="Port (default: 8001)")
    parser.add_argument("--reload", action="store_true", help="Enable hot reload (dev only)")
    args = parser.parse_args()

    print(f"[InferenceServer] Starting on {args.host}:{args.port}")
    print(f"[InferenceServer] Will load model on first request (lazy loading)")
    uvicorn.run(app, host=args.host, port=args.port, reload=args.reload)
