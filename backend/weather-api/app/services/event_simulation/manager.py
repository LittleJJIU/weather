"""A persistent single-consumer queue with owned, cancellable native workers."""
from datetime import datetime
import logging
import os
import signal
import subprocess
import sys
import threading
import time

from app.core.database import SessionLocal
from app.core.paths import BACKEND_ROOT, PROJECT_ROOT
from app.models.event_simulation import EventSimulationJob
from .service import TERMINAL
from .source import file_hash
from .storage import ARTIFACTS, atomic_json, job_folder, process_lock, read_json

log = logging.getLogger("uvicorn.error.event_simulation")


def terminate_owned(process):
    """Terminate only a child launched by this manager, including its FFmpeg children."""
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,
                           timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            os.killpg(process.pid, signal.SIGTERM)
    except (OSError, subprocess.SubprocessError):
        process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def sync_progress(job):
    path = job_folder(job.id) / "progress.json"
    if not path.is_file():
        return
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError("Invalid worker output document")
    if value.get("job_id") != job.id or value.get("fingerprint") != job.fingerprint:
        raise ValueError("Worker output identity mismatch")
    status = value.get("status")
    if status not in TERMINAL | {"running"}:
        raise ValueError("Invalid worker state")
    if status == "completed":
        result = value.get("result") or {}
        if not isinstance(result, dict) or not isinstance(result.get("artifacts"), dict):
            raise ValueError("Invalid worker artifact manifest")
        for name, filename in ARTIFACTS.items():
            artifact = job_folder(job.id) / "presentation" / filename
            expected = result.get("artifacts", {}).get(name, {})
            if (not artifact.is_file() or artifact.stat().st_size != expected.get("bytes")
                    or file_hash(artifact) != expected.get("sha256")):
                raise ValueError("Completed worker artifact is missing or changed")
        job.result = result
    job.status = status
    job.stage = str(value.get("stage", status))[:32]
    job.progress = max(0, min(100, int(value.get("progress", 0))))
    job.message = str(value.get("message", ""))[:300]
    job.updated_at = datetime.now()


class EventSimulationManager:

    def __init__(self, session_factory=SessionLocal):
        self.sessions = session_factory
        self.stopping = threading.Event()
        self.thread = None
        self.child = None

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stopping.clear()
        self.thread = threading.Thread(target=self._loop,
                                       name="event-reconstruction-queue",
                                       daemon=True)
        self.thread.start()

    def close(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=15)

    def _recover(self):
        """A surviving worker keeps the execution lock; never start competing native work."""
        with process_lock("execution") as available:
            with self.sessions() as db:
                jobs = db.query(EventSimulationJob).filter(
                    EventSimulationJob.status == "running").all()
                for job in jobs:
                    try:
                        sync_progress(job)
                        if not available and job.status in TERMINAL:
                            job.status, job.stage = "running", "finalizing"
                            job.message = "正在完成重建进程收尾"
                    except (ValueError, OSError, TypeError):
                        if available:
                            job.status, job.stage = "failed", "invalid_artifacts"
                            job.message = "任务资料或输出文件不可用，请重新重建。"
                    if available and job.status not in TERMINAL:
                        atomic_json(job_folder(job.id) / "cancel.json", {"job_id": job.id})
                        job.status, job.stage = "failed", "interrupted"
                        job.message = "后台服务曾中断，任务可重新提交。"
                db.commit()
            return available

    def _loop(self):
        while not self.stopping.is_set():
            try:
                with process_lock("dispatcher") as available:
                    if available:
                        while not self.stopping.is_set():
                            if self._recover():
                                with self.sessions() as db:
                                    job = db.query(EventSimulationJob).filter(
                                        EventSimulationJob.status == "queued").order_by(
                                            EventSimulationJob.created_at).with_for_update().first()
                                    if job:
                                        job.status, job.stage = "running", "initializing"
                                        job.message = "正在启动事件重建"
                                        job_id = job.id
                                        db.commit()
                                    else:
                                        job_id = None
                                if job_id:
                                    self._execute(job_id)
                            self.stopping.wait(.5)
            except Exception:
                log.exception(
                    "Event reconstruction queue failed; retrying without changing camera services")
            self.stopping.wait(2)

    def _execute(self, job_id):
        folder = job_folder(job_id)
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["PYTHONPATH"] = os.pathsep.join(
            [str(BACKEND_ROOT), str(PROJECT_ROOT / "metadrive-main")])
        command = [
            sys.executable, "-X", "utf8", "-B", "-u", "-m", "app.services.event_simulation.worker",
            "--job-id", job_id
        ]
        started = time.monotonic()
        deadline = max(300, min(3600, int(os.getenv("EVENT_SIMULATION_TIMEOUT_SECONDS", "1800"))))
        try:
            with (folder / "worker.log").open("wb") as output:
                self.child = subprocess.Popen(command,
                                              cwd=str(BACKEND_ROOT),
                                              env=environment,
                                              stdin=subprocess.DEVNULL,
                                              stdout=output,
                                              stderr=subprocess.STDOUT,
                                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW",
                                                                    0),
                                              start_new_session=os.name != "nt")
                while True:
                    with self.sessions() as db:
                        job = db.query(EventSimulationJob).filter(
                            EventSimulationJob.id == job_id).one()
                        sync_progress(job)
                        elapsed = time.monotonic() - started
                        cancelled = job.cancel_requested or self.stopping.is_set()
                        timed_out = elapsed > deadline or (job.stage == "initializing"
                                                           and elapsed > 180)
                        if cancelled or timed_out:
                            atomic_json(folder / "cancel.json", {"job_id": job.id})
                            terminate_owned(self.child)
                            job.status = "cancelled" if cancelled else "failed"
                            job.stage = "cancelled" if cancelled else "timeout"
                            job.message = "任务已取消" if cancelled else "事件重建超时，可重试较短录像。"
                        exited = self.child.poll() is not None
                        if not exited and job.status in TERMINAL:
                            job.status, job.stage = "running", "finalizing"
                            job.message = "正在完成重建进程收尾"
                        if exited and job.status not in TERMINAL:
                            job.status, job.stage, job.message = "failed", "failed", "重建进程提前结束，可重试或查看后台日志。"
                        db.commit()
                        if exited:
                            break
                    self.stopping.wait(.5)
        finally:
            if self.child is not None:
                terminate_owned(self.child)
                self.child = None


manager = EventSimulationManager()
