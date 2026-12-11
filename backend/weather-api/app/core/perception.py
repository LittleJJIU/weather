"""
感知引擎 (Perception Engine)
============================
通过 HTTP 调用远端推理服务器完成目标检测。
远端服务器地址通过环境变量 INFERENCE_SERVER_URL 配置（默认 http://127.0.0.1:8000）。

这样模型可以运行在任何机器（本地 / 远端 GPU 服务器），主服务无需加载模型权重。
"""

import cv2
import time
import os
import numpy as np
import requests
from typing import List, Dict, Generator

# ── 2D/分割推理服务──────────────────────────────────────────────────────────
INFERENCE_SERVER_URL = os.getenv("INFERENCE_SERVER_URL", "http://127.0.0.1:8000")
INFERENCE_TIMEOUT = float(os.getenv("INFERENCE_TIMEOUT", "5.0"))

# ── 3D MonoDINO 检测服务────────────────────────────────────────────────────
MONODINO_SERVER_URL = os.getenv("MONODINO_SERVER_URL", "http://127.0.0.1:8003")

# ── 旧推理服务兼容参数──────────────────────────────────────────────────────
# 新版协议会返回 coordinate_space=image_pixels 和原图尺寸，无需猜测模型内部
# 的 letterbox 尺寸。仅当连接旧服务时，才使用以下参数修正坐标。
#   MODEL_INPUT_W / MODEL_INPUT_H : 远端模型的输入分辨率（如 YOLO 通常为 640×640）
#   MODEL_LETTERBOX             : 远端是否使用 letterbox（保持宽高比+填充），默认 true
# 若远端不 resize（输出坐标 = 输入分辨率），将 MODEL_INPUT_W/H 设为 640/360 即可
MODEL_INPUT_W  = int(os.getenv("MODEL_INPUT_W", "640"))
MODEL_INPUT_H  = int(os.getenv("MODEL_INPUT_H", "360"))
MODEL_LETTERBOX = os.getenv("MODEL_LETTERBOX", "true").lower() == "true"


def normalize_bbox(box, src_w: int, src_h: int, tgt_w: int, tgt_h: int, letterbox: bool = True):
    """
    将检测框坐标从模型输入空间 (src_w × src_h) 转换到显示帧空间 (tgt_w × tgt_h)。
    - 若 letterbox=True，假设远端做了保持宽高比的 letterbox（加黑边），反向去除 padding。
    - 若 letterbox=False，假设远端直接 stretch，按比例缩放即可。
    """
    x1, y1, x2, y2 = box
    if letterbox:
        scale = min(src_w / tgt_w, src_h / tgt_h)
        nw, nh = int(tgt_w * scale), int(tgt_h * scale)
        pad_x = (src_w - nw) // 2
        pad_y = (src_h - nh) // 2
        x1 = max(0.0, (x1 - pad_x) / scale)
        y1 = max(0.0, (y1 - pad_y) / scale)
        x2 = min(float(tgt_w), (x2 - pad_x) / scale)
        y2 = min(float(tgt_h), (y2 - pad_y) / scale)
    else:
        x1 = x1 * tgt_w / src_w
        y1 = y1 * tgt_h / src_h
        x2 = x2 * tgt_w / src_w
        y2 = y2 * tgt_h / src_h
    return [x1, y1, x2, y2]


# ── 置信度阈值（低于此值的检测结果不会被使用）────────────────────────────────
# One threshold is shared by the inference service and every backend caller.
# Keeping a second local default caused valid detections in the 0.25-0.50
# range to be silently discarded after the inference service returned them.
CONF_THRESHOLD = float(os.getenv("INFERENCE_CONF_THRESHOLD", "0.25"))
# video1/video4 → 2011_09_29，video2/video3 → 2011_09_26
# orig_w/orig_h: 该视频的原始分辨率，用于缩放内参
VIDEO_CALIB = {
    "video_1.mp4": {"fx": 718.3351, "fy": 718.3351, "cx": 600.3891, "cy": 181.5122, "orig_w": 1242, "orig_h": 375},
    "video_2.mp4": {"fx": 721.5377, "fy": 721.5377, "cx": 609.5593, "cy": 172.854,  "orig_w": 1242, "orig_h": 375},
    "video_3.mp4": {"fx": 721.5377, "fy": 721.5377, "cx": 609.5593, "cy": 172.854,  "orig_w": 1242, "orig_h": 375},
    "video_4.mp4": {"fx": 718.3351, "fy": 718.3351, "cx": 600.3891, "cy": 181.5122, "orig_w": 1242, "orig_h": 375},
}

DEFAULT_CALIB = {"fx": 721.5377, "fy": 721.5377, "cx": 609.5593, "cy": 172.854, "orig_w": 1242, "orig_h": 375}


def get_calib_for_video(video_path: str) -> dict:
    """根据视频文件名查找对应相机内参（原始分辨率下的值）。"""
    filename = os.path.basename(video_path) if video_path else ""
    calib = VIDEO_CALIB.get(filename)
    if calib is None:
        print(f"[Perception] 未找到 '{filename}' 的相机内参，使用默认值")
        return dict(DEFAULT_CALIB)
    return dict(calib)


def scale_calib(calib: dict, target_w: int, target_h: int) -> dict:
    """将原始分辨率下的内参缩放到目标分辨率。"""
    ow = calib.get("orig_w", 1242)
    oh = calib.get("orig_h", 375)
    sx = target_w / ow
    sy = target_h / oh
    return {
        "fx": calib["fx"] * sx,
        "fy": calib["fy"] * sy,
        "cx": calib["cx"] * sx,
        "cy": calib["cy"] * sy,
    }

# 延迟导入 SDK，避免未安装时影响 2D 模式正常启动
_monodino_client = None
def _get_monodino_client():
    global _monodino_client
    if _monodino_client is None:
        try:
            from app.inference.monodino_client import MonoDINOClient
            _monodino_client = MonoDINOClient(MONODINO_SERVER_URL)
        except ImportError:
            print("[Perception] MonoDINO client not available; 3D mode is disabled")
    return _monodino_client

# COCO Class Names (标准 91 类)
COCO_CLASS_NAMES = [
    '__background__', 'person', 'bicycle', 'car', 'motorcycle', 'airplane', 'bus',
    'train', 'truck', 'boat', 'traffic light', 'fire hydrant', 'N/A', 'stop sign',
    'parking meter', 'bench', 'bird', 'cat', 'dog', 'horse', 'sheep', 'cow',
    'elephant', 'bear', 'zebra', 'giraffe', 'N/A', 'backpack', 'umbrella', 'N/A', 'N/A',
    'handbag', 'tie', 'suitcase', 'frisbee', 'skis', 'snowboard', 'sports ball',
    'kite', 'baseball bat', 'baseball glove', 'skateboard', 'surfboard', 'tennis racket',
    'bottle', 'N/A', 'wine glass', 'cup', 'fork', 'knife', 'spoon', 'bowl',
    'banana', 'apple', 'sandwich', 'orange', 'broccoli', 'carrot', 'hot dog', 'pizza',
    'donut', 'cake', 'chair', 'couch', 'potted plant', 'bed', 'N/A', 'dining table',
    'N/A', 'N/A', 'toilet', 'N/A', 'tv', 'laptop', 'mouse', 'remote', 'keyboard', 'cell phone',
    'microwave', 'oven', 'toaster', 'sink', 'refrigerator', 'N/A', 'book',
    'clock', 'vase', 'scissors', 'teddy bear', 'hair drier', 'toothbrush'
]


class PerceptionEngine:
    """
    调用远端推理服务的感知引擎。
    接口与原来保持一致，对 streamer.py 透明。
    """

    def __init__(self):
        self.source = None
        self.cap = None
        self.is_running = False
        self.frame_id = 0
        self.detected_objects = []

        self._server_url = INFERENCE_SERVER_URL.rstrip('/')
        self._timeout = INFERENCE_TIMEOUT
        self._server_available = None  # None = 未检测，True/False = 检测结果
        self._model_info = "Remote (not connected)"
        self._server_error = ""
        self._session = None
        self._warmup = False
        self._resources = None

        # 兼容旧代码的属性
        self._model_loaded = False
        self.device = "remote"
        self.model = None

        print(f"[Perception] Initialized. Inference server: {self._server_url}")

    def _check_server(self) -> bool:
        """检查推理服务器是否可用"""
        try:
            resp = self._http().get(f"{self._server_url}/health", timeout=2.0)
            data = resp.json()
            status = data.get("status", "unknown")
            if resp.status_code == 200 and status in {"ok", "not_loaded", "loading"}:
                self._model_info = data.get("model", "Remote")
                self._server_available = True
                self._model_loaded = True
                self._server_error = ""
                self._warmup = status in {"not_loaded", "loading"}
                self._resources = data.get("resources")
                print(f"[Perception] Inference server connected: {self._model_info}")
                return True
            self._server_error = data.get("detail") or (
                f"Inference service is not ready: status={status}, "
                f"model_path={data.get('model_path', 'unknown')}"
            )
            print(f"[Perception] {self._server_error}")
        except Exception as e:
            self._server_error = f"Inference server not reachable ({self._server_url}): {e}"
            print(f"[Perception] {self._server_error}")

        self._server_available = False
        return False

    def _http(self):
        if self._session is None:
            self._session = requests.Session()
            self._session.trust_env = False
        return self._session

    def close(self):
        if self._session is not None:
            self._session.close()
            self._session = None

    def load_model(self):
        """兼容旧接口：检查推理服务器"""
        return self._check_server()

    def _ensure_server_checked(self):
        """首次调用时检查服务器"""
        if self._server_available is None:
            self._check_server()

    def start_stream(self, source):
        self.source = source
        self.cap = cv2.VideoCapture(source)
        self.is_running = True

    def stop_stream(self):
        self.is_running = False
        if self.cap:
            self.cap.release()

    def get_frame(self) -> Generator[bytes, None, None]:
        if not self.cap:
            return
        while self.is_running:
            ret, frame = self.cap.read()
            if not ret:
                break
            _, buffer = cv2.imencode('.jpg', frame)
            yield buffer.tobytes()

    def process_single_frame(self, image_bytes: bytes,
                             run_inference: bool = True,
                             model_type: str = "2d",
                             video_path: str = "",
                             device_id: str = "default",
                             tracking_low_confidence=None) -> Dict:
        """
        发送帧到推理服务器，返回检测结果。
        model_type: "2d" / "detection" → YOLO 2D 检测（默认）
                    "segmentation"      → 分割服务（沿用统一结果结构）
                    "3d"                → MonoDINO 3D 检测逻辑
        video_path: 当前视频路径，用于查找对应相机内参（3D模式使用）
        """
        if not run_inference:
            return {"detections": [], "timestamp": time.time(), "model": self._model_info}

        if model_type == "3d":
            return self._process_frame_3d(image_bytes, video_path=video_path)

        return self._process_frame_2d(image_bytes, device_id=device_id,
                                      tracking_low_confidence=tracking_low_confidence)

    def _process_frame_2d(self, image_bytes: bytes, device_id: str = "default",
                          tracking_low_confidence=None) -> Dict:
        """调用统一二维推理服务并兼容新旧两版响应。"""
        from app.core.detection_settings import get_detection_profile

        profile = get_detection_profile(device_id)
        inference_classes = profile["inference_classes"]
        if not inference_classes:
            return {
                "detections": [], "timestamp": time.time(),
                "model": self._model_info, "task": "detection",
                "schema_version": "1.0",
                "status": "disabled",
            }
        class_thresholds = profile["class_thresholds"]
        request_threshold = min(
            class_thresholds.get(name, CONF_THRESHOLD)
            for name in inference_classes
        )
        if tracking_low_confidence is not None:
            request_threshold = min(request_threshold, float(tracking_low_confidence))
        self._ensure_server_checked()

        if not self._server_available:
            if not hasattr(self, '_last_retry'):
                self._last_retry = 0
            if time.time() - self._last_retry > 10:
                self._last_retry = time.time()
                self._check_server()
            if not self._server_available:
                return {
                    "detections": [],
                    "timestamp": time.time(),
                    "model": "Unavailable",
                    "status": "unavailable",
                    "error": self._server_error or f"Inference server not reachable: {self._server_url}"
                }

        try:
            resp = self._http().post(
                f"{self._server_url}/detect/upload",
                files={"file": ("frame.jpg", image_bytes, "image/jpeg")},
                headers={"X-Weather-Realtime": "1"},
                params={
                    "conf": request_threshold,
                    "classes": ",".join(inference_classes),
                },
                timeout=self._timeout,
            )
            if not resp.ok:
                try:
                    detail = resp.json().get("detail", resp.text)
                except ValueError:
                    detail = resp.text
                raise RuntimeError(f"Inference service returned {resp.status_code}: {detail}")
            body = resp.json()
            data = body.get("data", body)
            if not isinstance(data, dict) or not isinstance(data.get("detections"), list):
                raise ValueError("Invalid detection response")

            coordinate_space = data.get("coordinate_space")
            image_meta = data.get("image") or {}
            source_width = int(image_meta.get("width") or MODEL_INPUT_W)
            source_height = int(image_meta.get("height") or MODEL_INPUT_H)

            detections = []
            service_counts = {}
            for d in data.get("detections", []):
                box = d.get("bbox", d.get("box", [0, 0, 0, 0]))
                label = d.get("class_name", d.get("label", "unknown"))
                service_counts[label] = service_counts.get(label, 0) + 1
                score = float(d.get("score", d.get("conf", 0.0)))
                if label not in inference_classes:
                    continue
                detection_threshold = class_thresholds.get(label, CONF_THRESHOLD)
                candidate_threshold = (min(detection_threshold, float(tracking_low_confidence))
                                       if tracking_low_confidence is not None else detection_threshold)
                if score < candidate_threshold:
                    continue
                if coordinate_space == "image_pixels":
                    # Ultralytics 已把框映射回提交图片的像素坐标。
                    normalized_box = normalize_bbox(
                        box, source_width, source_height, 640, 360, False
                    )
                else:
                    # 兼容未携带坐标元数据的旧推理服务。
                    normalized_box = normalize_bbox(
                        box, MODEL_INPUT_W, MODEL_INPUT_H, 640, 360, MODEL_LETTERBOX
                    )

                detection = {
                    "box": normalized_box, "label": label, "score": score,
                    "bbox": normalized_box, "class": label, "conf": score,
                    "class_id": d.get("class_id"),
                    "class_name": label,
                }
                if tracking_low_confidence is not None:
                    # Weak candidates may maintain an existing ByteTrack ID,
                    # but must not initialize new tracks below the user limit.
                    detection["tracking_only"] = score < detection_threshold
                # 任务特定字段为可选扩展；跟踪和规则引擎只依赖公共字段。
                for optional_field in ("segmentation", "bbox_2d", "bbox_3d", "alpha"):
                    if optional_field in d:
                        detection[optional_field] = d[optional_field]
                detections.append(detection)

            warmup, self._warmup = self._warmup, False
            self._resources = data.get("resources", self._resources)
            return {
                "detections": detections,
                "service_counts": service_counts,
                "status": "ok",
                "warmup": warmup,
                "resources": self._resources,
                "timestamp": time.time(),
                "model": data.get("model", self._model_info),
                "task": data.get("task", "detection"),
                "schema_version": data.get("schema_version", "legacy"),
                "inference_ms": data.get("inference_ms"),
            }

        except requests.Timeout:
            print(f"[Perception] 2D inference timeout after {self._timeout}s")
            return {"detections": [], "timestamp": time.time(), "model": "Timeout", "status": "timeout"}
        except Exception as e:
            print(f"[Perception] 2D inference error: {e}")
            self._server_available = None
            return {"detections": [], "timestamp": time.time(), "model": "Error", "status": "error", "error": str(e)}

    def _process_frame_3d(self, image_bytes: bytes, video_path: str = "") -> Dict:
        """3D MonoDINO 检测，根据 video_path 自动查找对应相机内参"""
        client = _get_monodino_client()
        if client is None:
            return {"detections": [], "timestamp": time.time(),
                    "model": "Unavailable", "status": "unavailable", "error": "MonoDINO client is not installed"}

        orig_calib = get_calib_for_video(video_path)

        try:
            nparr = np.frombuffer(image_bytes, np.uint8)
            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            if frame is None:
                raise ValueError("图片解码失败")

            # 输入帧是 640x360，内参按精确原始分辨率缩放
            h, w = frame.shape[:2]
            calib = scale_calib(orig_calib, w, h)

            result = client.detect_numpy(frame, calib=calib)
            detections = []
            service_counts = {}
            for d in result.get("detections", []):
                box = d["bbox_2d"]
                label = d["class_name"]
                service_counts[label] = service_counts.get(label, 0) + 1
                score = float(d["score"])
                if score < CONF_THRESHOLD:
                    continue
                det = {
                    "box": box, "label": label, "score": score,
                    "bbox": box, "class": label, "conf": score,
                    "class_id": d["class_id"],
                    "alpha":    d["alpha"],
                    "bbox_2d":  box,
                    "bbox_3d":  d["bbox_3d"],
                }
                detections.append(det)

            return {
                "detections":   detections,
                "service_counts": service_counts,
                "timestamp":    time.time(),
                "model":        "MonoDINO-3D",
                "inference_ms": result.get("inference_time_ms"),
            }

        except Exception as e:
            print(f"[Perception] 3D inference error: {e}")
            return {"detections": [], "timestamp": time.time(),
                    "model": "Error", "error": str(e)}

    def track_objects(self, frame, old_detections) -> List[Dict]:
        """跟踪由流工作线程的独立跟踪器处理，这里仅保留兼容接口。"""
        return old_detections


# 全局单例（轻量级初始化，不阻塞启动）
perception_system = PerceptionEngine()
