"""Database-backed event reconstruction lifecycle and ownership boundaries."""
from datetime import datetime
import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.event_simulation import EventSimulationJob
from app.models.models import Event
from app.reconstruction import ALGORITHM_VERSION
from .contracts import JobResponse
from .source import event_source, input_fingerprint
from .storage import ARTIFACTS, atomic_json, job_folder, process_lock

TERMINAL = {"completed", "failed", "cancelled", "needs_evidence"}


def find_event(db: Session, event_id: int):
    event = db.query(Event).filter(Event.id == event_id).first()
    if event is None:
        raise HTTPException(404, detail="事件不存在。")
    return event


def owned_job(db: Session, job_id: str, user_id: int):
    try:
        job_folder(job_id)
    except ValueError:
        raise HTTPException(404, detail="重建任务不存在。") from None
    job = db.query(EventSimulationJob).filter(EventSimulationJob.id == job_id,
                                              EventSimulationJob.owner_id == user_id).first()
    if job is None:
        raise HTTPException(404, detail="重建任务不存在。")
    if job.status == "completed":
        artifacts = (job.result or {}).get("artifacts", {})
        if any(not (job_folder(job.id) / "presentation" / filename).is_file() or (
                job_folder(job.id) / "presentation" /
                filename).stat().st_size != artifacts.get(name, {}).get("bytes")
               for name, filename in ARTIFACTS.items()):
            job.status, job.stage, job.message = "failed", "missing_artifacts", "重建视频已缺失，请重新重建。"
            db.commit()
    return job


def response(job):
    result = job.result or {}
    views = {}
    if job.status == "completed":
        views = {
            name: f"/api/v1/event-simulations/jobs/{job.id}/video/{name}"
            for name in ARTIFACTS if name in result.get("artifacts", {})
        }
    return JobResponse(id=job.id,
                       event_id=job.event_id,
                       algorithm_version=job.algorithm_version,
                       status=job.status,
                       stage=job.stage,
                       progress=job.progress,
                       message=job.message,
                       cancel_requested=job.cancel_requested,
                       created_at=job.created_at,
                       updated_at=job.updated_at,
                       views=views,
                       target=result.get("target"),
                       warnings=result.get("warnings", []))


def create_job(db: Session, event_id: int, owner_id: int, retry: bool = False):
    public, private = event_source(find_event(db, event_id))
    if not public.ready:
        raise HTTPException(409, detail=public.message)
    try:
        fingerprint, inputs = input_fingerprint(private)
    except (OSError, ValueError, TypeError):
        raise HTTPException(503, detail="无法读取重建输入或本地模型配置。") from None
    with process_lock("submission") as available:
        if not available:
            raise HTTPException(409, detail="正在提交其他任务，请稍后重试。")
        # MySQL REPEATABLE READ may have started a snapshot during event lookup.
        # Start a fresh transaction under the cross-process submission lock.
        db.rollback()
        existing = db.query(EventSimulationJob).filter(
            EventSimulationJob.owner_id == owner_id, EventSimulationJob.event_id == event_id,
            EventSimulationJob.fingerprint == fingerprint).order_by(
                EventSimulationJob.created_at.desc()).first()
        if existing:
            existing = owned_job(db, existing.id, owner_id)
        if existing and (existing.status not in TERMINAL or not retry
                         or existing.status == "completed"):
            return existing
        if db.query(EventSimulationJob).filter(EventSimulationJob.status.in_(["queued", "running"
                                                                              ])).count() >= 10:
            raise HTTPException(429, detail="重建队列已满，请稍后再试。")
        if db.query(EventSimulationJob).filter(EventSimulationJob.owner_id == owner_id,
                                               EventSimulationJob.status.in_(["queued", "running"
                                                                              ])).count() >= 3:
            raise HTTPException(429, detail="当前账号已有3个待处理任务，请等待完成。")
        job = EventSimulationJob(id=uuid.uuid4().hex,
                                 owner_id=owner_id,
                                 event_id=event_id,
                                 fingerprint=fingerprint,
                                 algorithm_version=ALGORITHM_VERSION,
                                 status="queued",
                                 stage="queued",
                                 progress=0,
                                 message="等待后台重建",
                                 cancel_requested=False,
                                 created_at=datetime.now(),
                                 updated_at=datetime.now())
        folder = job_folder(job.id)
        folder.mkdir(parents=True, exist_ok=False)
        atomic_json(folder / "input.json", {**inputs, "job_id": job.id, "fingerprint": fingerprint})
        db.add(job)
        db.commit()
        db.refresh(job)
        return job


def cancel_job(db: Session, job):
    if job.status in TERMINAL:
        return job
    job.cancel_requested = True
    job.updated_at = datetime.now()
    atomic_json(job_folder(job.id) / "cancel.json", {"job_id": job.id})
    if job.status == "queued":
        job.status, job.stage, job.message = "cancelled", "cancelled", "任务已取消"
    else:
        job.message = "正在终止重建进程"
    db.commit()
    db.refresh(job)
    return job
