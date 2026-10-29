"""
PE-MONODINO 3D Detection SDK
==============================
在你的系统代码中直接 import 使用即可。

用法示例：

    from app.inference.monodino_client import MonoDINOClient

    # 初始化客户端（只需一次）
    client = MonoDINOClient("http://127.0.0.1:8003")

    # ---- 检测单张图片 ----
    result = client.detect_image("test.png")
    for det in result["detections"]:
        print(det["class_name"], det["score"], det["bbox_3d"])
        print(det["bbox_2d"])  # 已经是 [x1, y1, x2, y2] 数组格式

    # ---- 检测视频 ----
    result = client.detect_video("driving.mp4", frame_interval=5)
    for frame in result["results"]:
        print(f"Frame {frame['frame_id']}: {len(frame['detections'])} objects")

    # ---- 检测 numpy 数组（从摄像头/视频流读取的帧）----
    import cv2
    cap = cv2.VideoCapture("driving.mp4")
    ret, frame = cap.read()
    result = client.detect_numpy(frame)

    # ---- 传入自定义相机内参 ----
    result = client.detect_image("test.png", calib={
        "fx": 721.5, "fy": 721.5, "cx": 609.6, "cy": 172.9
    })
"""

import io
import cv2
import numpy as np
import requests
from typing import Optional, Dict, List, Any


def _normalize_detections(detections: list) -> list:
    """
    将检测结果中的 bbox_2d 从字典格式统一转为数组格式，
    方便追踪器直接使用。

    转换前: {"x1": 120.0, "y1": 80.0, "x2": 340.0, "y2": 210.0}
    转换后: [120.0, 80.0, 340.0, 210.0]
    """
    for det in detections:
        b = det["bbox_2d"]
        det["bbox_2d"] = [b["x1"], b["y1"], b["x2"], b["y2"]]
    return detections


class MonoDINOClient:
    """PE-MONODINO 3D检测 API 客户端"""

    def __init__(self, api_url: str = "http://127.0.0.1:8003"):
        """
        Args:
            api_url: API 服务地址，例如 "http://127.0.0.1:8003"
        """
        self.api_url = api_url.rstrip("/")

    def health(self) -> dict:
        """检查服务是否正常"""
        resp = requests.get(f"{self.api_url}/health")
        resp.raise_for_status()
        return resp.json()

    def detect_image(self, image_path: str,
                     threshold: float = 0.2,
                     calib: Dict[str, float] = None) -> dict:
        """
        检测单张图片中的3D目标

        Args:
            image_path: 图片文件路径
            threshold:  置信度阈值（0~1）
            calib:      相机内参 {"fx": ..., "fy": ..., "cx": ..., "cy": ...}

        Returns:
            {
                "status": "success",
                "inference_time_ms": 45.2,
                "num_detections": 3,
                "detections": [
                    {
                        "class_name": "Car",
                        "class_id": 1,
                        "score": 0.87,
                        "alpha": -1.57,
                        "bbox_2d": [x1, y1, x2, y2],          # 数组格式
                        "bbox_3d": {"h": .., "w": .., "l": .., "x": .., "y": .., "z": .., "ry": ..}
                    },
                    ...
                ]
            }
        """
        params = {"threshold": threshold}
        if calib:
            params["calib_fx"] = calib["fx"]
            params["calib_fy"] = calib["fy"]
            params["calib_cx"] = calib["cx"]
            params["calib_cy"] = calib["cy"]

        with open(image_path, "rb") as f:
            resp = requests.post(
                f"{self.api_url}/detect/image",
                files={"file": (image_path, f)},
                params=params
            )
        resp.raise_for_status()
        result = resp.json()
        result["detections"] = _normalize_detections(result["detections"])
        return result

    def detect_numpy(self, image_bgr: np.ndarray,
                     threshold: float = 0.2,
                     calib: Dict[str, float] = None) -> dict:
        """
        检测一个 numpy 数组图像（BGR格式，如 cv2.imread 的输出）

        Args:
            image_bgr: numpy 数组，shape (H, W, 3)，BGR 格式
            threshold: 置信度阈值
            calib:     相机内参

        Returns:
            同 detect_image，bbox_2d 为数组格式 [x1, y1, x2, y2]
        """
        # 将 numpy 编码为 PNG bytes
        success, buffer = cv2.imencode(".png", image_bgr)
        if not success:
            raise ValueError("Failed to encode image")
        img_bytes = io.BytesIO(buffer.tobytes())

        params = {"threshold": threshold}
        if calib:
            params["calib_fx"] = calib["fx"]
            params["calib_fy"] = calib["fy"]
            params["calib_cx"] = calib["cx"]
            params["calib_cy"] = calib["cy"]

        resp = requests.post(
            f"{self.api_url}/detect/image",
            files={"file": ("frame.png", img_bytes, "image/png")},
            params=params
        )
        resp.raise_for_status()
        result = resp.json()
        result["detections"] = _normalize_detections(result["detections"])
        return result

    def detect_video(self, video_path: str,
                     frame_interval: int = 5,
                     threshold: float = 0.2,
                     max_frames: int = -1,
                     calib: Dict[str, float] = None) -> dict:
        """
        检测视频中的3D目标

        Args:
            video_path:     视频文件路径
            frame_interval: 每N帧处理一帧
            threshold:      置信度阈值
            max_frames:     最多处理帧数（-1表示全部）
            calib:          相机内参

        Returns:
            {
                "status": "success",
                "total_frames": 300,
                "processed_frames": 60,
                "total_time_sec": 3.5,
                "results": [
                    {
                        "frame_id": 0,
                        "timestamp_sec": 0.0,
                        "detections": [...]   # bbox_2d 均为数组格式
                    },
                    ...
                ]
            }
        """
        params = {
            "frame_interval": frame_interval,
            "threshold": threshold,
            "max_frames": max_frames,
        }
        if calib:
            params["calib_fx"] = calib["fx"]
            params["calib_fy"] = calib["fy"]
            params["calib_cx"] = calib["cx"]
            params["calib_cy"] = calib["cy"]

        with open(video_path, "rb") as f:
            resp = requests.post(
                f"{self.api_url}/detect/video",
                files={"file": (video_path, f)},
                params=params
            )
        resp.raise_for_status()
        result = resp.json()
        # 视频结果每帧单独处理
        for frame in result["results"]:
            frame["detections"] = _normalize_detections(frame["detections"])
        return result

    def detect_video_stream(self, video_path: str,
                            frame_interval: int = 1,
                            threshold: float = 0.2,
                            calib: Dict[str, float] = None):
        """
        逐帧检测视频（生成器模式），适合实时处理或大视频。
        在本地解码视频，逐帧调用 API。

        Yields:
            (frame_id, bgr_image, detections_list)
            detections_list 中 bbox_2d 为数组格式 [x1, y1, x2, y2]
        """
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            raise ValueError(f"Cannot open video: {video_path}")

        frame_id = 0
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            if frame_id % frame_interval == 0:
                result = self.detect_numpy(frame, threshold, calib)
                # detect_numpy 内部已做 normalize，直接 yield
                yield frame_id, frame, result["detections"]

            frame_id += 1

        cap.release()


# ─── 便捷函数（不需要实例化也可直接调用）────────────────────────────────────────

_default_client = None

def _get_client(api_url="http://127.0.0.1:8003"):
    global _default_client
    if _default_client is None or _default_client.api_url != api_url:
        _default_client = MonoDINOClient(api_url)
    return _default_client

def detect_image(image_path, threshold=0.2, calib=None, api_url="http://127.0.0.1:8003"):
    """便捷函数：检测单张图片"""
    return _get_client(api_url).detect_image(image_path, threshold, calib)

def detect_video(video_path, frame_interval=5, threshold=0.2, max_frames=-1, calib=None, api_url="http://127.0.0.1:8003"):
    """便捷函数：检测视频"""
    return _get_client(api_url).detect_video(video_path, frame_interval, threshold, max_frames, calib)

def detect_numpy(image_bgr, threshold=0.2, calib=None, api_url="http://127.0.0.1:8003"):
    """便捷函数：检测numpy数组图片"""
    return _get_client(api_url).detect_numpy(image_bgr, threshold, calib)


# ─── 直接运行时的演示 ──────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="PE-MONODINO SDK 测试")
    parser.add_argument("--image", help="测试图片路径")
    parser.add_argument("--video", help="测试视频路径")
    parser.add_argument("--api", default="http://127.0.0.1:8003", help="API地址")
    parser.add_argument("--threshold", type=float, default=0.2)
    parser.add_argument("--frame_interval", type=int, default=5)
    args = parser.parse_args()

    client = MonoDINOClient(args.api)

    # 检查服务
    print("检查服务状态...")
    print(client.health())

    if args.image:
        print(f"\n正在检测图片: {args.image}")
        result = client.detect_image(args.image, args.threshold)
        print(f"推理耗时: {result['inference_time_ms']:.1f} ms")
        print(f"检测到 {result['num_detections']} 个目标:\n")

        for i, det in enumerate(result["detections"]):
            b3d = det["bbox_3d"]
            print(f"  [{i}] {det['class_name']}  "
                  f"score={det['score']:.3f}  "
                  f"bbox_2d={det['bbox_2d']}  "
                  f"位置=({b3d['x']:.2f}, {b3d['y']:.2f}, {b3d['z']:.2f})m  "
                  f"尺寸=({b3d['h']:.2f}, {b3d['w']:.2f}, {b3d['l']:.2f})m  "
                  f"朝向={b3d['ry']:.2f}rad")

    elif args.video:
        print(f"\n正在检测视频: {args.video}")
        result = client.detect_video(args.video, args.frame_interval, args.threshold)
        print(f"总帧数: {result['total_frames']}, 处理帧数: {result['processed_frames']}")
        print(f"总耗时: {result['total_time_sec']:.2f} 秒\n")

        for frame in result["results"]:
            n = len(frame["detections"])
            print(f"  帧 {frame['frame_id']}: {n} 个目标")
            for det in frame["detections"]:
                b3d = det["bbox_3d"]
                print(f"    - {det['class_name']}  score={det['score']:.3f}  "
                      f"bbox_2d={det['bbox_2d']}  "
                      f"depth={b3d['z']:.1f}m")
