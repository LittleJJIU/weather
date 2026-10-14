"""Blocking decoders run in killable child processes, with a single latest-frame slot."""
import multiprocessing as mp
import ipaddress
import os
import queue
import time
from pathlib import Path

import cv2
import numpy as np


def create_demo(path):
    """Local looping video fixture; visibly labelled DEMO, never robot telemetry."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 12, (640, 360))
    if not writer.isOpened():
        raise RuntimeError("Cannot create demo video; configure ROBOT_DEMO_VIDEO")
    try:
        for i in range(96):
            frame = np.full((360, 640, 3), (35, 25, 15), dtype=np.uint8)
            cv2.putText(frame, "DEMO / SYNTHETIC TEST VIDEO", (25, 45), cv2.FONT_HERSHEY_SIMPLEX, .7, (255, 200, 70), 2)
            cv2.putText(frame, f"frame {i:03d} - no robot connected", (25, 85), cv2.FONT_HERSHEY_SIMPLEX, .6, (230, 230, 230), 1)
            cv2.line(frame, (100+i*4, 150), (140+i*4, 300), (10, 10, 10), 4)
            cv2.circle(frame, (60+i*5, 120), 12, (255, 160, 60), -1)
            writer.write(frame)
    finally:
        writer.release()


def offer(slot, value):
    try:
        slot.put_nowait(value)
    except queue.Full:
        try:
            slot.get_nowait()
        except queue.Empty:
            pass
        try:
            slot.put_nowait(value)
        except queue.Full:
            pass


def capture_loop(source, slot, stop, preview_fps):
    # No imports of robot SDK. Each camera failure is contained in this process.
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|stimeout;3000000")
    while not stop.is_set():
        cap = None
        try:
            kind, cfg = source["sourceType"], source.get("sourceConfig", {})
            if kind == "demo":
                path = cfg.get("path") or source["demoPath"]
                if not Path(path).is_file():
                    raise RuntimeError("Demo file missing")
                cap = cv2.VideoCapture(path)
            elif kind in ("rtsp", "http-mjpeg"):
                url = cfg.get("url", "")
                expected = ("rtsp://", "rtsps://") if kind == "rtsp" else ("http://", "https://")
                if not url.startswith(expected):
                    raise RuntimeError("Invalid configured video URL")
                cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 3000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 3000])
            elif kind == "_edge-rtp":
                address = str(ipaddress.ip_address(cfg.get("bindAddress", "0.0.0.0")))
                port = int(cfg["port"])
                payload = int(cfg.get("payloadType", 96))
                clock = int(cfg.get("clockRate", 90000))
                if not 1024 <= port <= 65535:
                    raise ValueError("Invalid UDP port")
                if not 0 <= payload <= 127 or not 1 <= clock <= 1000000:
                    raise ValueError("Invalid RTP settings")
                pipeline = (
                    f'udpsrc address={address} port={port} timeout=5000000000 ! '
                    f'application/x-rtp,media=video,clock-rate={clock},encoding-name=H264,payload={payload} ! '
                    'rtph264depay ! h264parse ! avdec_h264 ! videoconvert ! '
                    'appsink max-buffers=1 drop=true sync=false'
                )
                cap = cv2.VideoCapture(pipeline, cv2.CAP_GSTREAMER)
            else:
                raise RuntimeError("Unsupported direct capture source")
            if not cap.isOpened():
                raise RuntimeError("Cannot open video source")
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            file_fps = cap.get(cv2.CAP_PROP_FPS)
            interval = 1 / (min(60, max(1, file_fps)) if kind == "demo" and file_fps > 0 else preview_fps)
            last_output = 0.
            decoded_count, fps_started, decoded_fps = 0, time.monotonic(), 0.
            while not stop.is_set():
                started = time.monotonic()
                ok, frame = cap.read()
                if not ok or frame is None:
                    if kind == "demo":
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        ok, frame = cap.read()
                    if not ok or frame is None:
                        raise RuntimeError("Video stream interrupted")
                stamp = time.time()
                decoded_count += 1
                fps_elapsed = time.monotonic() - fps_started
                if fps_elapsed >= 1:
                    decoded_fps = round(decoded_count / fps_elapsed, 2)
                    decoded_count, fps_started = 0, time.monotonic()
                # Drain live input; limit encoding / delivery rather than slow live decoding.
                if stamp-last_output >= 1 / preview_fps:
                    h, w = frame.shape[:2]
                    if max(h, w) > 960:
                        frame = cv2.resize(frame, (int(w*960/max(h,w)), int(h*960/max(h,w))))
                    ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
                    if ok:
                        offer(slot, ("frame", stamp, jpeg.tobytes(), decoded_fps))
                        last_output = max(last_output + 1 / preview_fps, stamp - 1 / preview_fps)
                if kind == "demo":
                    stop.wait(max(0, interval-(time.monotonic()-started)))
        except Exception:
            # Never expose URLs, source paths, credentials, or decoder exceptions to browser.
            offer(slot, ("error", time.time(), "视频源无法打开或断流；请检查后端配置与网络"))
        finally:
            if cap is not None:
                cap.release()
        stop.wait(2)


class CaptureWorker:
    def __init__(self, source, fps):
        ctx = mp.get_context("spawn")
        self.slot = ctx.Queue(maxsize=1)
        self.stop_event = ctx.Event()
        self.process = ctx.Process(target=capture_loop, args=(source, self.slot, self.stop_event, fps), daemon=True)
        self.process.start()

    def close(self):
        self.stop_event.set()
        self.process.join(timeout=.3)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=1)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(timeout=1)
        self.slot.close()
        self.slot.cancel_join_thread()
