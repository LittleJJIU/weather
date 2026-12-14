"""Authenticated event reconstruction jobs and whitelisted video artifacts."""
from pathlib import Path
import re

from fastapi import APIRouter, Depends, File, HTTPException, Path as PathParameter, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.v1.auth import get_current_user
from app.core.database import get_db
from app.services.event_simulation import service
from app.services.event_simulation import uploads
from app.services.event_simulation.contracts import RECONSTRUCTION_ROLES, CreateJob, EventSource, JobResponse, JobHistoryPage, JobStatus
from app.services.event_simulation.source import event_source
from app.services.event_simulation.playback import load_playback
from app.services.event_simulation.storage import ARTIFACTS, job_folder

router = APIRouter(prefix="/event-simulations", tags=["Event Simulation"])


def allowed_user(user=Depends(get_current_user)):
    if user.role not in RECONSTRUCTION_ROLES:
        raise HTTPException(403, detail="当前账号没有使用事件仿真的权限。")
    return user


def video_response(path: Path, request: Request):
    if not path.is_file():
        raise HTTPException(404, detail="视频文件不存在。")
    total = path.stat().st_size
    headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Accept-Ranges": "bytes"
    }
    value = request.headers.get("range")
    if not value:
        return FileResponse(path, media_type="video/mp4", headers=headers)
    match = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", value)
    if not match or not any(match.groups()):
        raise HTTPException(416, headers={"Content-Range": f"bytes */{total}"})
    left, right = match.groups()
    start = int(left) if left else max(0, total - int(right))
    end = min(total - 1, int(right)) if left and right else total - 1
    if start > end or start >= total:
        raise HTTPException(416, headers={"Content-Range": f"bytes */{total}"})

    def chunks():
        with path.open("rb") as stream:
            stream.seek(start)
            remaining = end - start + 1
            while remaining:
                block = stream.read(min(256 * 1024, remaining))
                if not block:
                    break
                remaining -= len(block)
                yield block

    headers.update({
        "Content-Range": f"bytes {start}-{end}/{total}",
        "Content-Length": str(end - start + 1)
    })
    return StreamingResponse(chunks(), status_code=206, media_type="video/mp4", headers=headers)


@router.get("/source/{event_id}", response_model=EventSource)
def source(response: Response,
           event_id: int = PathParameter(..., ge=1, le=2147483647),
           user=Depends(allowed_user),
           db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return event_source(service.find_event(db, event_id))[0]


@router.get("/source/{event_id}/video")
def source_video(request: Request,
                 event_id: int = PathParameter(..., ge=1, le=2147483647),
                 user=Depends(allowed_user),
                 db: Session = Depends(get_db)):
    public, private = event_source(service.find_event(db, event_id))
    if not public.ready:
        raise HTTPException(409, detail=public.message)
    return video_response(Path(private["video"]), request)


@router.post("/jobs", response_model=JobResponse)
def create(body: CreateJob,
           response: Response,
           user=Depends(allowed_user),
           db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return service.response(service.create_job(db, body.event_id, user.id, body.retry))


@router.get("/jobs", response_model=JobHistoryPage)
def history(response: Response,
            offset: int = Query(0, ge=0, le=100000),
            limit: int = Query(10, ge=1, le=50),
            status: JobStatus = Query(None),
            event_id: int = Query(None, ge=1, le=2147483647),
            user=Depends(allowed_user),
            db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return service.list_jobs(db, user.id, offset=offset, limit=limit,
                             status=status, event_id=event_id)


@router.post('/uploads', response_model=JobResponse)
async def upload(response: Response, file: UploadFile = File(...), user=Depends(allowed_user), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'private, no-store'
    identity = None
    try:
        with uploads.reserve_slot():
            identity, name = await uploads.receive(file)
            public, private = await run_in_threadpool(uploads.prepared_source, identity, name)
            job = await run_in_threadpool(service.submit_source, db, public, private, user.id, False, identity)
            return service.response(job)
    finally:
        await file.close()
        if identity:
            await run_in_threadpool(uploads.discard_if_unreferenced, db, identity)


@router.get('/jobs/{job_id}/source', response_model=EventSource)
def job_source(job_id: str, response: Response, user=Depends(allowed_user), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'private, no-store'
    job = service.owned_job(db, job_id, user.id)
    return uploads.source_for_job(db, job)[0]


@router.get('/jobs/{job_id}/source/video')
def uploaded_video(job_id: str, request: Request, user=Depends(allowed_user), db: Session = Depends(get_db)):
    job = service.owned_job(db, job_id, user.id)
    public, private = uploads.source_for_job(db, job)
    if not public.ready:
        raise HTTPException(409, detail=public.message)
    return video_response(Path(private['video']), request)


@router.post('/jobs/{job_id}/retry', response_model=JobResponse)
def retry(job_id: str, user=Depends(allowed_user), db: Session = Depends(get_db)):
    job = service.owned_job(db, job_id, user.id)
    if job.source_kind == 'event':
        return service.response(service.create_job(db, job.event_id, user.id, retry=True))
    return service.response(uploads.retry_upload(db, job))


@router.get("/jobs/{job_id}", response_model=JobResponse)
def status(job_id: str,
           response: Response,
           user=Depends(allowed_user),
           db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return service.response(service.owned_job(db, job_id, user.id))


@router.post("/jobs/{job_id}/cancel", response_model=JobResponse)
def cancel(job_id: str, user=Depends(allowed_user), db: Session = Depends(get_db)):
    return service.response(service.cancel_job(db, service.owned_job(db, job_id, user.id)))


@router.delete("/jobs/{job_id}", status_code=204)
def delete(job_id: str, user=Depends(allowed_user), db: Session = Depends(get_db)):
    service.delete_job(db, job_id, user.id)
    return Response(status_code=204)


@router.get("/jobs/{job_id}/video/{view}")
def video(job_id: str,
          view: str,
          request: Request,
          user=Depends(allowed_user),
          db: Session = Depends(get_db)):
    job = service.owned_job(db, job_id, user.id)
    if view not in ARTIFACTS or job.status != "completed" or view not in (job.result or {}).get(
            "artifacts", {}):
        raise HTTPException(404, detail="该重建视角尚不可用。")
    return video_response(job_folder(job_id) / "presentation" / ARTIFACTS[view], request)


@router.get("/jobs/{job_id}/playback")
def playback(job_id: str,
             response: Response,
             user=Depends(allowed_user),
             db: Session = Depends(get_db)):
    job = service.owned_job(db, job_id, user.id)
    if job.status != "completed":
        raise HTTPException(409, detail="三维重建完成后可查看交互场景。")
    try:
        data = load_playback(job_folder(job_id), job_id=job.id, event_id=job.event_id,
                             target_ids=((job.result or {}).get("target") or {}).get("vehicle_ids", []))
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        raise HTTPException(404, detail="该任务的交互轨迹不可用，仍可查看已导出的视频。") from None
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return data
