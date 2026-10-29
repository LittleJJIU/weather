import base64
import os
import queue
import threading
import time
from pathlib import Path

import requests

from .capture import CaptureWorker, TcpJpegHubWorker, create_demo


class _TcpSlot:
    def __init__(self, hub, index):
        self._hub = hub
        self._index = index

    @property
    def slot(self):
        return self._hub.slots[self._index]

    @property
    def process(self):
        return self._hub.process

    def close(self):
        return None


def data_image(jpeg):
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")


class RobotVideoManager:
    """One frame per camera, one global in-flight inference, no pending inference queue."""
    def __init__(self):
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.sources, self.states, self.workers, self.subscribers = {}, {}, {}, {}
        self.tcp_hubs = {}
        self.tcp_idle_timers = {}
        self.ai_clients = {}
        self.ai_camera = None
        self.ai_epoch = 0
        self.results = {}
        self.model = {"status": "not_loaded", "message": "AI 尚未开启"}
        self.metadata_error = "摄像头配置尚未同步"
        self.preview_fps = min(20., max(1., float(os.getenv("ROBOT_PREVIEW_FPS", "10"))))
        self.infer_fps = min(10., max(.1, float(os.getenv("ROBOT_INFERENCE_FPS", "2"))))
        self.stale_seconds = max(2., float(os.getenv("ROBOT_FRAME_TIMEOUT", "5")))
        self.demo_path = os.getenv("ROBOT_DEMO_VIDEO") or str(Path(__file__).resolve().parents[4] / ".runtime/robot/demo.mp4")
        self.threads = []

    def start(self):
        if self.threads:
            return
        self.stop_event.clear()
        for target in (self._metadata_loop, self._collect_loop, self._inference_loop):
            t = threading.Thread(target=target, daemon=True, name=f"robot-video-{target.__name__}")
            self.threads.append(t)
            t.start()

    def close(self):
        self.stop_event.set()
        with self.lock:
            for worker in self.workers.values():
                worker.close()
            self.workers.clear()
            for timer in self.tcp_idle_timers.values():
                timer.cancel()
            self.tcp_idle_timers.clear()
            for hub in self.tcp_hubs.values():
                hub["worker"].close()
            self.tcp_hubs.clear()
            self.subscribers.clear()
            self.ai_clients.clear()
            self.ai_camera = None
            self.ai_epoch += 1
        for t in self.threads:
            t.join(timeout=1)
        self.threads.clear()

    def _http(self):
        http = requests.Session()
        http.trust_env = False
        return http

    def _metadata_loop(self):
        token = os.getenv("ROBOT_VIDEO_SERVICE_TOKEN", "")
        url = os.getenv("ROBOT_METADATA_URL", "http://127.0.0.1:8081/api/robots/video-sources")
        with self._http() as http:
            while not self.stop_event.is_set():
                try:
                    if len(token) < 32:
                        raise RuntimeError("请配置 >=32 字符的 ROBOT_VIDEO_SERVICE_TOKEN")
                    response = http.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=3)
                    response.raise_for_status()
                    payload = response.json()
                    if payload.get("code") != 200:
                        raise RuntimeError("巡检元数据未就绪；请检查 migration 和服务身份配置")
                    sources = {c["id"]: c for c in payload["data"]}
                    with self.lock:
                        old_sources = self.sources
                        changed_endpoints = set()
                        for cid in set(old_sources) | set(sources):
                            if old_sources.get(cid) != sources.get(cid):
                                for camera in (old_sources.get(cid), sources.get(cid)):
                                    if camera and camera.get("sourceType") == "tcp-jpeg":
                                        changed_endpoints.add(self._tcp_endpoint(camera))
                                worker = self.workers.pop(cid, None)
                                if worker:
                                    worker.close()
                                self.states.pop(cid, None)
                                self.results.pop(cid, None)
                        self.sources = sources
                        self.metadata_error = ""
                        for endpoint in changed_endpoints:
                            self._sync_tcp_hub(endpoint, restart=True)
                        for cid in self.subscribers:
                            if self.subscribers[cid]:
                                self._ensure_worker(cid)
                except Exception as exc:
                    with self.lock:
                        # Fail closed when metadata access disappears. No stale config kept active.
                        self.metadata_error = str(exc) if isinstance(exc, RuntimeError) else "巡检元数据服务不可达；检查 Spring Boot、migration 和服务凭据"
                        for worker in self.workers.values():
                            worker.close()
                        self.workers.clear()
                        for timer in self.tcp_idle_timers.values():
                            timer.cancel()
                        self.tcp_idle_timers.clear()
                        for hub in self.tcp_hubs.values():
                            hub["worker"].close()
                        self.tcp_hubs.clear()
                        self.sources.clear()
                        self.states.clear()
                        self.results.clear()
                self.stop_event.wait(5)

    def _state(self, cid):
        return self.states.setdefault(cid, {"status": "offline", "reason": "尚未订阅视频", "lastFrameAt": None,
                                            "frame": None, "frameId": None, "count": 0, "inputFps": 0., "windowAt": time.monotonic(), "windowCount": 0})

    def _tcp_endpoint(self, camera):
        cfg = camera.get("sourceConfig") or {}
        return (str(cfg.get("host") or "127.0.0.1"), int(cfg.get("port") or 5611))

    def _tcp_group(self, endpoint):
        members, crops = [], []
        for cid, src in self.sources.items():
            if not src.get("enabled") or src.get("sourceType") != "tcp-jpeg":
                continue
            if self._tcp_endpoint(src) != endpoint:
                continue
            members.append(cid)
            crops.append(str((src.get("sourceConfig") or {}).get("crop") or "full").lower())
        return members, crops

    def _cancel_tcp_idle(self, endpoint):
        timer = self.tcp_idle_timers.pop(endpoint, None)
        if timer:
            timer.cancel()

    def _teardown_tcp_hub(self, endpoint):
        self._cancel_tcp_idle(endpoint)
        existing = self.tcp_hubs.pop(endpoint, None)
        if not existing:
            return
        existing["worker"].close()
        for cid in existing["members"]:
            self.workers.pop(cid, None)

    def _sync_tcp_hub(self, endpoint, restart=False):
        members, crops = self._tcp_group(endpoint)
        existing = self.tcp_hubs.get(endpoint)
        self._cancel_tcp_idle(endpoint)
        if not members:
            self._teardown_tcp_hub(endpoint)
            return
        if (
            existing and not restart
            and existing["members"] == members
            and existing["crops"] == crops
            and existing["worker"].process.is_alive()
        ):
            return
        if existing:
            existing["worker"].close()
            for cid in existing["members"]:
                self.workers.pop(cid, None)
            self.tcp_hubs.pop(endpoint, None)
        hub = TcpJpegHubWorker(endpoint[0], endpoint[1], self.preview_fps, crops)
        self.tcp_hubs[endpoint] = {"worker": hub, "members": members, "crops": crops}
        for i, cid in enumerate(members):
            self.workers[cid] = _TcpSlot(hub, i)
            self._state(cid).update(status="connecting", reason="正在连接视频源")

    def _release_worker(self, cid):
        src = self.sources.get(cid, {})
        if src.get("sourceType") == "tcp-jpeg":
            return
        worker = self.workers.pop(cid, None)
        if worker:
            worker.close()

    def _ensure_worker(self, cid):
        c = self.sources.get(cid)
        if not c or not c["enabled"]:
            return
        s = self._state(cid)
        if c["sourceType"] == "udp-bridge":
            if s["frame"] is None:
                s.update(status="connecting", reason="等待认证的边缘视频桥接；待真机联调")
            return
        if c["sourceType"] == "tcp-jpeg":
            self._sync_tcp_hub(self._tcp_endpoint(c))
            return
        if cid not in self.workers:
            config = dict(c, demoPath=self.demo_path)
            try:
                if c["sourceType"] == "demo" and not c.get("sourceConfig", {}).get("path") and not Path(self.demo_path).exists() and os.getenv("ROBOT_GENERATE_DEMO", "true").lower() == "true":
                    create_demo(self.demo_path)
                self.workers[cid] = CaptureWorker(config, self.preview_fps)
                s.update(status="connecting", reason="正在连接视频源")
            except Exception:
                s.update(status="error", reason="视频 worker 启动失败；检查文件和解码器")

    def subscribe(self, cid, client, ai=False):
        with self.lock:
            c = self.sources.get(cid)
            if c is None:
                raise ValueError(self.metadata_error or "摄像头不存在")
            self.subscribers.setdefault(cid, set()).add(client)
            self._ensure_worker(cid)
            self.set_ai(cid, client, ai)

    def set_ai(self, cid, client, enabled):
        with self.lock:
            self.ai_clients.pop(client, None)
            if enabled:
                self.ai_clients[client] = cid
            cameras = list(self.ai_clients.values())
            selected = self.ai_camera if self.ai_camera in cameras else (cameras[0] if cameras else None)
            if selected != self.ai_camera:
                self.results.clear()
                self.ai_camera = selected
                self.ai_epoch += 1

    def unsubscribe(self, cid, client):
        with self.lock:
            self.set_ai(cid, client, False)
            clients = self.subscribers.get(cid, set())
            clients.discard(client)
            if not clients:
                self.subscribers.pop(cid, None)
                self._release_worker(cid)
                if self.sources.get(cid, {}).get("sourceType") != "udp-bridge":
                    self.states.pop(cid, None)
                self.results.pop(cid, None)

    def reconnect(self, cid):
        with self.lock:
            src = self.sources.get(cid, {})
            self.states.pop(cid, None)
            self.results.pop(cid, None)
            if src.get("sourceType") == "tcp-jpeg":
                if self.subscribers.get(cid):
                    self._sync_tcp_hub(self._tcp_endpoint(src), restart=True)
                return
            worker = self.workers.pop(cid, None)
            if worker:
                worker.close()
            if self.subscribers.get(cid):
                self._ensure_worker(cid)

    def _accept(self, cid, jpeg, stamp):
        s = self._state(cid)
        s["count"] += 1
        s["windowCount"] += 1
        elapsed = time.monotonic()-s["windowAt"]
        if elapsed >= 1:
            s["inputFps"] = round(s["windowCount"]/elapsed, 2)
            s["windowCount"], s["windowAt"] = 0, time.monotonic()
        s.update(status="online", reason="", lastFrameAt=stamp, frame=jpeg, frameId=f"{int(stamp*1000)}-{s['count']}")

    def push_bridge(self, cid, jpeg):
        with self.lock:
            c = self.sources.get(cid)
            if not c or not c["enabled"] or c["sourceType"] != "udp-bridge":
                raise ValueError("摄像头未启用边缘桥接")
            self._accept(cid, jpeg, time.time())

    def _collect_loop(self):
        while not self.stop_event.wait(.02):
            with self.lock:
                rebuilt = set()
                for cid, worker in list(self.workers.items()):
                    try:
                        item = worker.slot.get_nowait()
                        kind, stamp, data = item[:3]
                        if kind == "frame":
                            self._accept(cid, data, stamp)
                            self._state(cid)["inputFps"] = item[3]
                        else:
                            self._state(cid).update(status="error", reason=data, frame=None)
                            self.results.pop(cid, None)
                    except queue.Empty:
                        pass
                    if not worker.process.is_alive():
                        src = self.sources.get(cid, {})
                        self._state(cid).update(status="error", reason="视频 worker 异常退出，正在重连", frame=None)
                        self.results.pop(cid, None)
                        if src.get("sourceType") == "tcp-jpeg":
                            endpoint = self._tcp_endpoint(src)
                            if endpoint not in rebuilt:
                                rebuilt.add(endpoint)
                                self._sync_tcp_hub(endpoint, restart=True)
                            continue
                        worker.close()
                        self.workers.pop(cid, None)
                        self._ensure_worker(cid)

    def public_camera(self, cid):
        c = self.sources[cid]
        s = self._state(cid)
        status, reason = s["status"], s["reason"]
        fresh = s["lastFrameAt"] is not None and time.time()-s["lastFrameAt"] <= self.stale_seconds
        if not c["enabled"]:
            status, reason = "offline", c.get("unavailableReason") or "摄像头已禁用"
        elif status == "online" and not fresh:
            status, reason = "offline", "视频断流；请重连并检查网络"
        return {k: c.get(k) for k in ("id", "robotId", "name", "position", "sourceType", "enabled")} | {
            "status": status, "unavailableReason": reason, "lastFrameAt": s["lastFrameAt"],
            "inputFps": s["inputFps"] if fresh else 0,
            "displayUrl": "/robot-video/ws", "isDemo": c["sourceType"] == "demo"}

    def cameras(self, robot):
        with self.lock:
            return {"cameras": [self.public_camera(cid) for cid, c in self.sources.items() if c["robotId"] == robot],
                    "error": self.metadata_error}

    def snapshot(self, cid, ai=False):
        with self.lock:
            if cid not in self.sources:
                return {"type": "status", "cameraId": cid, "status": "offline", "unavailableReason": self.metadata_error or "摄像头配置已移除", "model": self.model}
            c = self.public_camera(cid)
            s = self._state(cid)
            message = dict(c, type="frame", cameraId=cid, frameId=s["frameId"], timestamp=s["lastFrameAt"], model=dict(self.model))
            if c["status"] == "online" and s["frame"]:
                message["original"] = data_image(s["frame"])
            result = self.results.get(cid)
            if ai and self.ai_camera != cid:
                message["model"] = {"status": "busy", "message": "另一摄像头正在推理；当前保留原始视频"}
            elif ai and result and time.time()-result["timestamp"] <= self.stale_seconds and c["status"] == "online":
                message["inference"] = dict(result)
            return message

    def _inference_loop(self):
        url = os.getenv("ROBOT_SEGMAN_URL", "http://127.0.0.1:5001").rstrip("/")
        token = os.getenv("SEGMAN_REALTIME_TOKEN", "")
        previous = None
        last_attempt = 0.
        success_times = []
        with self._http() as http:
            while not self.stop_event.wait(.03):
                with self.lock:
                    cid = self.ai_camera
                    epoch = self.ai_epoch
                    s = self.states.get(cid, {})
                    if cid is None or not s.get("frame") or time.time()-s.get("lastFrameAt", 0)>self.stale_seconds:
                        continue
                    frame_id, jpeg, stamp = s["frameId"], s["frame"], s["lastFrameAt"]
                    if previous == (cid, frame_id) or time.monotonic()-last_attempt < 1/self.infer_fps:
                        continue
                last_attempt = time.monotonic()
                previous = (cid, frame_id)
                try:
                    if len(token) < 32:
                        raise RuntimeError("未配置 SEGMAN_REALTIME_TOKEN")
                    response = http.post(url+"/realtime/frame", headers={"Authorization": f"Bearer {token}"},
                        files={"file": ("frame.jpg", jpeg, "image/jpeg")},
                        data={"cameraId": cid, "frameId": frame_id, "timestamp": str(stamp)}, timeout=(2, 15))
                    payload = response.json()
                    if response.status_code != 200:
                        with self.lock:
                            self.model = {"status": payload.get("status", "not_ready"), "message": payload.get("message", "实时推理不可用")}
                        continue
                    with self.lock:
                        # Drop in-flight responses after switching / disconnecting / reconfiguration.
                        if self.ai_camera == cid and self.ai_epoch == epoch and cid in self.sources and self.subscribers.get(cid) and self.states.get(cid) is s:
                            ended = time.monotonic()
                            success_times = [t for c, t in success_times if c == cid and ended-t <= 5]
                            measured_fps = (len(success_times) / (ended-success_times[0])) if success_times else 0.
                            success_times = [(cid, t) for t in success_times] + [(cid, ended)]
                            self.results[cid] = {k: payload[k] for k in ("cameraId", "frameId", "timestamp", "inferenceMs", "mask", "overlay", "crack_pixels")}
                            self.results[cid].update(segmentationFps=round(measured_fps,2), latencyMs=round((time.time()-stamp)*1000,1))
                            self.model = {"status": "ready", "message": "SegMAN-S 实时推理可用"}
                except Exception as exc:
                    with self.lock:
                        self.model = {"status": "configuration_error" if isinstance(exc, RuntimeError) else "algorithm_offline",
                                      "message": "请配置 SEGMAN_REALTIME_TOKEN" if isinstance(exc, RuntimeError) else "算法服务不可达或推理超时；原始视频仍可预览"}


manager = RobotVideoManager()
