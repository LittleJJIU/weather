"""Single-consumer, latest-frame Traffic scheduling with adaptive admission."""
import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Optional

from app.core.scheduling_settings import SchedulingSettings, get_scheduling_settings

log = logging.getLogger("uvicorn.error.camera_scheduler")


def allocate_rates(profiles, budget):
    """Share scarce baseline proportionally; weighted water-fill remaining FPS."""
    minimum = sum(p.min_fps for p in profiles.values())
    if minimum > budget:
        return {key: budget * p.min_fps / minimum for key, p in profiles.items()}
    rates = {key: p.min_fps for key, p in profiles.items()}
    remaining = max(0., budget - minimum)
    targets = {key: p.target_fps if p.target_fps is not None else 30. for key, p in profiles.items()}
    available = {key for key in profiles if targets[key] > rates[key]}
    while available and remaining > 1e-8:
        weights = sum(profiles[key].weight for key in available)
        spent = 0.
        for key in available:
            increment = min(targets[key] - rates[key],
                            remaining * profiles[key].weight / weights)
            rates[key] += increment
            spent += increment
        remaining -= spent
        available = {key for key in available if targets[key] - rates[key] > 1e-8}
    return rates


class CapacityEstimator:
    """Measure service cost, never confuse idle throughput with machine capacity."""
    def __init__(self):
        self.budget = 30.0  # One in-flight request bounds load even during warmup.
        self.service_seconds = None
        self.samples = 0
        self.last_increase = 0.

    def observe(self, seconds, now, *, success=True, warmup=False, stale=False):
        if not success:
            self.budget = max(.25, self.budget * .7)
            return
        if warmup:
            return
        seconds = max(.001, seconds)
        self.service_seconds = (seconds if self.service_seconds is None else
                                self.service_seconds * .8 + seconds * .2)
        self.samples += 1
        candidate = min(120., max(.25, 1. / self.service_seconds))
        if stale:
            candidate = min(candidate, self.budget * .8)
        if self.samples == 3 or candidate < self.budget:
            self.budget = candidate
            self.last_increase = now
        elif self.samples > 3 and now - self.last_increase >= .5:
            self.budget = min(candidate, self.budget * 1.5)
            self.last_increase = now


@dataclass(frozen=True)
class CameraFrame:
    frame_id: int
    generation: int
    captured_at: float
    submitted_at: float
    jpeg: bytes


@dataclass
class CameraResult:
    frame: CameraFrame
    status: str
    detections: list = field(default_factory=list)
    service_counts: Optional[dict] = None

    def __getitem__(self, index):
        # Retain the previous worker tuple interface for external callers.
        return (self.frame.frame_id, self.detections)[index]


@dataclass
class _Camera:
    handler: Callable
    close: Optional[Callable] = None
    pending: Optional[CameraFrame] = None
    result: Optional[CameraResult] = None
    generation: int = 0
    last_seen: float = -math.inf
    last_started: float = -math.inf
    next_due: float = 0.
    completed: deque = field(default_factory=lambda: deque(maxlen=1200))
    previews: deque = field(default_factory=lambda: deque(maxlen=1200))
    replaced: int = 0
    dropped: int = 0
    errors: int = 0
    successes: int = 0
    latency_ms: float = 0.
    last_success: Optional[float] = None
    outcome: str = "waiting"
    enabled: bool = True
    source_fps: float = 30.


class CameraScheduler:
    """One worker per inference upstream, one pending slot per camera."""
    def __init__(self, settings_provider=get_scheduling_settings, clock=time.monotonic):
        self.settings_provider = settings_provider
        self.clock = clock
        self.condition = threading.Condition(threading.RLock())
        self.cameras = {}
        self.estimator = CapacityEstimator()
        self.running = False
        self.thread = None
        self._thread_exiting = False
        self.inflight = None
        self.retry_at = 0.
        self.failures = 0
        self.next_dispatch = 0.
        self.last_log = 0.
        self.resources = None

    def start(self):
        with self.condition:
            while self._thread_exiting:
                self.condition.wait()
            if self.running:
                return
            self.running = True
            if self.thread and self.thread.is_alive():
                self.condition.notify_all()
                return
            self.thread = threading.Thread(target=self._run, name="camera-scheduler", daemon=True)
            self.thread.start()

    def stop(self, timeout=2):
        with self.condition:
            self.running = False
            self.condition.notify_all()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=timeout)

    def register(self, camera_id, handler, close=None):
        with self.condition:
            old = self.cameras.pop(camera_id, None)
            if old is not None:
                old.generation += 1
                old.pending = old.result = None
                if self.inflight is not old:
                    self._close(old)
            camera = _Camera(handler=handler, close=close)
            self.cameras[camera_id] = camera
            return camera

    def unregister(self, camera_id, camera):
        with self.condition:
            if self.cameras.get(camera_id) is not camera:
                return
            self.cameras.pop(camera_id)
            camera.pending = camera.result = None
            camera.generation += 1
            if self.inflight is not camera:
                self._close(camera)
            self.condition.notify_all()

    @staticmethod
    def _close(camera):
        if camera.close:
            try:
                camera.close()
            except Exception:
                log.warning("camera transport cleanup failed")

    def reset(self, camera, enabled=True):
        with self.condition:
            camera.generation += 1
            camera.pending = camera.result = None
            camera.enabled = enabled
            camera.last_seen = -math.inf
            camera.outcome = "waiting" if enabled else "disabled"
            self.condition.notify_all()

    def submit(self, camera_id, camera, frame_id, jpeg, captured_at=None):
        with self.condition:
            if self.cameras.get(camera_id) is not camera or not self.running:
                return False
            now = self.clock()
            if camera.pending is not None:
                camera.replaced += 1
            camera.pending = CameraFrame(frame_id, camera.generation,
                                         time.time() if captured_at is None else captured_at, now, jpeg)
            camera.last_seen = now
            camera.enabled = True
            self.condition.notify_all()
            return True

    def take_result(self, camera):
        with self.condition:
            result, camera.result = camera.result, None
            if result and self.clock() - result.frame.submitted_at > self.settings_provider().max_frame_age_seconds:
                camera.dropped += 1
                camera.outcome = "stale"
                return CameraResult(result.frame, "stale")
            return result

    def _allocation(self, now, settings):
        profiles = {}
        for key, camera in self.cameras.items():
            if camera.enabled and now - camera.last_seen <= 2.:
                profile = settings.cameras.get(key, settings)
                maximum = min(profile.target_fps, camera.source_fps) if profile.target_fps is not None else camera.source_fps
                profiles[key] = profile.copy(update={"min_fps": min(profile.min_fps, maximum), "target_fps": maximum})
        budget = self.estimator.budget if settings.automatic else settings.total_fps_limit
        if settings.total_fps_limit is not None:
            budget = min(budget, settings.total_fps_limit)
        return profiles, allocate_rates(profiles, budget), budget

    def _pick(self, now, settings):
        profiles, rates, budget = self._allocation(now, settings)
        if now < max(self.next_dispatch, self.retry_at):
            return None
        candidates, borrow = [], []
        for key, rate in rates.items():
            camera = self.cameras[key]
            next_due = camera.last_started + 1 / max(rate, .001)
            if camera.pending is None:
                continue
            if now - camera.pending.submitted_at > settings.max_frame_age_seconds:
                camera.pending = None
                camera.dropped += 1
                camera.outcome = "stale"
                continue
            # Baseline debt takes precedence over extra weighted capacity.
            overdue = (now - camera.last_started) * profiles[key].min_fps
            candidate = (overdue >= 1., overdue if overdue >= 1 else now - next_due, key, rate)
            if now >= next_due:
                candidates.append(candidate)
            elif now >= camera.last_started + 1 / profiles[key].target_fps:
                # Use capacity left idle by a slow source. The global budget
                # and explicit per-camera/source limits still apply.
                borrow.append(candidate)
        candidates = candidates or borrow
        if not candidates:
            return None
        _, _, key, rate = max(candidates)
        camera = self.cameras[key]
        frame, camera.pending = camera.pending, None
        camera.last_started = now
        camera.next_due = now + 1 / max(rate, .001)
        # In automatic mode the serial request itself provides backpressure.
        # Pacing to a smoothed estimate would idle the model between requests,
        # particularly when OS timers round short waits up. Only explicit total
        # limits need global pacing; estimates still determine fair shares.
        self.next_dispatch = (now + 1 / max(budget, .001)
                              if settings.total_fps_limit is not None or not settings.automatic else now)
        self.inflight = camera
        camera.outcome = "running"
        return key, camera, frame

    def _run(self):
        try:
            while True:
                with self.condition:
                    if not self.running:
                        self._thread_exiting = True
                        break
                    settings = self.settings_provider()
                    selected = self._pick(self.clock(), settings)
                    if selected is None:
                        profiles, rates, _ = self._allocation(self.clock(), settings)
                        now = self.clock()
                        due = [max(self.next_dispatch, self.retry_at,
                                   self.cameras[key].last_started + 1 / profiles[key].target_fps)
                               for key, rate in rates.items() if self.cameras[key].pending is not None]
                        # Sleep only until the next due job; submit wakes this immediately.
                        self.condition.wait(max(.001, min(.5, min(due) - now)) if due else .5)
                        continue
                key, camera, frame = selected
                started = self.clock()
                try:
                    payload = camera.handler(frame.jpeg)
                    valid = isinstance(payload, dict) and isinstance(payload.get("detections"), list)
                    if not valid:
                        payload = {}
                    status = payload.get("status", "ok") if valid else "error"
                    if status not in ("ok", "error", "timeout", "unavailable", "disabled"):
                        status = "error"
                    if valid and status == "ok" and (payload.get("error") or payload.get("model") in {"Error", "Timeout", "Unavailable"}):
                        status = "error"
                except Exception:
                    payload, status = {}, "error"
                ended = self.clock()
                stale = ended - frame.submitted_at > settings.max_frame_age_seconds
                success = status == "ok"
                with self.condition:
                    self.inflight = None
                    self.estimator.observe(ended - started, ended, success=success,
                                           warmup=payload.get("warmup", False), stale=stale)
                    if success:
                        self.failures, self.retry_at = 0, 0.
                    else:
                        self.failures += 1
                        self.retry_at = ended + min(10., .5 * 2 ** min(self.failures - 1, 5))
                    if payload.get("resources") is not None:
                        self.resources = payload["resources"]
                    if self.cameras.get(key) is camera and camera.generation == frame.generation and camera.enabled:
                        camera.latency_ms = (ended - frame.submitted_at) * 1000
                        camera.outcome = "stale" if stale and success else status
                        if success and not stale:
                            camera.completed.append(ended)
                            camera.last_success = time.time()
                            camera.successes += 1
                        elif success:
                            camera.dropped += 1
                        else:
                            camera.errors += 1
                        camera.result = CameraResult(frame, camera.outcome,
                                                     payload.get("detections", []) if success and not stale else [],
                                                     payload.get("service_counts") if success and not stale else None)
                    elif self.cameras.get(key) is not camera:
                        self._close(camera)
                    if ended - self.last_log >= 30:
                        self.last_log = ended
                        log.info("cameras=%s effective_budget=%.2f samples=%s failures=%s",
                                 len(self.cameras), self.estimator.budget, self.estimator.samples, self.failures)
                    self.condition.notify_all()
        finally:
            with self.condition:
                for camera in self.cameras.values():
                    self._close(camera)
                self.running = False
                self.thread = None
                self._thread_exiting = False
                self.condition.notify_all()

    def snapshot(self, camera_id=None):
        with self.condition:
            now = self.clock()
            settings = self.settings_provider()
            profiles, rates, budget = self._allocation(now, settings)
            rows = []
            for key, camera in self.cameras.items():
                if camera_id is not None and key != camera_id:
                    continue
                recent = [stamp for stamp in camera.completed if now - stamp <= 10]
                preview_recent = [stamp for stamp in camera.previews if now - stamp <= 10]
                rate = rates.get(key, 0.)
                profile = settings.cameras.get(key, settings)
                rows.append({"camera_id": key, "active": key in rates, "target_fps": round(rate, 2),
                             "actual_fps": round(len(recent) / 10, 2), "min_fps": profile.min_fps,
                             "preview_fps": round(len(preview_recent) / 10, 2), "source_fps": camera.source_fps,
                             "max_fps": profile.target_fps, "weight": profile.weight,
                             "degraded": key in rates and rate + .01 < profile.min_fps,
                             "status": camera.outcome if camera.enabled else "disabled",
                             "latency_ms": round(camera.latency_ms, 1), "last_success_at": camera.last_success,
                             "successes": camera.successes, "errors": camera.errors,
                             "replaced_frames": camera.replaced, "expired_frames": camera.dropped})
            return {"automatic": settings.automatic, "estimated_total_fps": round(self.estimator.budget, 2),
                    "effective_total_fps": round(budget, 2), "active_cameras": len(profiles),
                    "allocated_total_fps": round(sum(rates.values()), 2),
                    "capacity_ready": self.estimator.samples >= 3, "inflight": int(self.inflight is not None),
                    "retry_after_seconds": round(max(0., self.retry_at - now), 1),
                    "resources": self.resources, "cameras": rows}


class InferenceWorker:
    """Camera handle; cameras sharing a scheduler do not create extra threads."""
    def __init__(self, perception_system, model_type="2d", video_path="", device_id="default", scheduler=None,
                 tracking_low_confidence=None):
        self.perception = perception_system
        # Standalone/3D handles retain the previous source-limited cadence.
        # Traffic 2D cameras receive StreamManager's shared automatic scheduler.
        self.scheduler = scheduler or CameraScheduler(lambda: SchedulingSettings(
            automatic=False, total_fps_limit=120, min_fps=30, target_fps=30))
        self.owns_scheduler = scheduler is None
        self.device_id = device_id
        self._running = False
        self.camera = None
        tracking_options = ({"tracking_low_confidence": tracking_low_confidence}
                            if tracking_low_confidence is not None and model_type != "3d" else {})
        self.handler = lambda jpeg: self.perception.process_single_frame(
            jpeg, run_inference=True, model_type=model_type, video_path=video_path, device_id=device_id,
            **tracking_options)

    def start(self):
        self.camera = self.scheduler.register(self.device_id, self.handler, getattr(self.perception, "close", None))
        self._running = True
        self.scheduler.start()

    @property
    def running(self):
        return self._running

    @running.setter
    def running(self, value):
        if not value and self._running:
            self.scheduler.unregister(self.device_id, self.camera)
            if self.owns_scheduler:
                self.scheduler.stop()
        self._running = value

    @property
    def busy(self):
        return self.camera is not None and self.scheduler.inflight is self.camera

    def process_frame(self, frame_id, frame_bytes, captured_at=None):
        return self.scheduler.submit(self.device_id, self.camera, frame_id, frame_bytes, captured_at)

    def reset_stream(self, enabled=True):
        self.scheduler.reset(self.camera, enabled)

    def get_result(self):
        return self.scheduler.take_result(self.camera)

    def set_source_fps(self, fps):
        with self.scheduler.condition:
            self.camera.source_fps = max(.1, float(fps))

    def note_preview(self):
        with self.scheduler.condition:
            self.camera.previews.append(self.scheduler.clock())

    def join(self, timeout=None):
        if self.owns_scheduler and self.scheduler.thread:
            self.scheduler.thread.join(timeout)
