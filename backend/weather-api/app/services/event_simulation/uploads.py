"""Private, bounded manual video inputs for the existing reconstruction queue."""
from datetime import datetime
from contextlib import contextmanager
import logging
import subprocess
import threading
from uuid import uuid4

from fastapi import HTTPException

from app.models.event_simulation import EventSimulationJob
from .contracts import EventSource
from .source import MAX_VIDEO_BYTES, event_source
from .storage import remove_job_files, upload_video_path

log = logging.getLogger('uvicorn.error.event_simulation')
_slots = threading.BoundedSemaphore(2)


@contextmanager
def reserve_slot():
    if not _slots.acquire(blocking=False):
        raise HTTPException(429, detail='已有视频正在上传或校验，请稍后再试。')
    try:
        yield
    finally:
        _slots.release()


def display_name(filename):
    name = (filename or '').replace('\\', '/').rsplit('/', 1)[-1]
    name = ''.join(char for char in name if char.isprintable()).strip()
    if not name.lower().endswith('.mp4'):
        raise HTTPException(415, detail='请选择 MP4 视频。')
    return name[:156] + '.mp4' if len(name) > 160 else name


async def receive(file):
    name = display_name(file.filename)
    identity = uuid4().hex
    path = upload_video_path(identity)
    path.parent.mkdir(parents=True, exist_ok=False)
    size = 0
    try:
        with path.open('xb') as stream:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_VIDEO_BYTES:
                    raise HTTPException(413, detail='视频不能超过128 MiB。')
                stream.write(chunk)
        if not size:
            raise HTTPException(422, detail='视频文件为空。')
        return identity, name
    except BaseException:
        remove_job_files(identity)
        raise


def prepared_source(identity, name):
    # The existing decoder verifies the whole short clip and rejects external
    # protocols, broken timing and unsupported media before a job is queued.
    from app.reconstruction.media import probe_video
    path = upload_video_path(identity)
    try:
        info = probe_video(path, max_seconds=30.001)
        if info['duration_seconds'] > 30.001 or info['frame_count'] < 2:
            raise ValueError('Unsupported video duration')
    except (ValueError, OSError, subprocess.SubprocessError):
        raise HTTPException(422, detail='请选择30秒以内、可完整解码的 MP4 视频；不支持损坏录像或可变帧率。') from None
    public = EventSource(event_id=None, source_kind='upload', source_name=name,
                         title=name, event_type='upload', event_status='uploaded',
                         device_id=None, timestamp=datetime.now(), ready=True,
                         message='上传视频已就绪。')
    private = {'event_id': None, 'source_kind': 'upload', 'source_name': name,
               'title': name, 'video': str(path), 'source_target_id': None,
               'guidance': {'available': False, 'mode': 'unavailable', 'frames': []},
               'rule_snapshot': None,
               'source_info': {key: info[key] for key in ('width', 'height', 'fps', 'duration_seconds', 'frame_count')}}
    return public, private


def source_for_job(db, job):
    if job.source_kind == 'event':
        from .service import find_event
        return event_source(find_event(db, job.event_id))
    path = upload_video_path(job.id)
    ready = path.is_file() and 0 < path.stat().st_size <= MAX_VIDEO_BYTES
    public = EventSource(event_id=None, source_kind='upload', source_name=job.source_name,
                         title=job.source_name or '上传视频', event_type='upload',
                         event_status='uploaded', device_id=None, timestamp=job.created_at,
                         ready=ready, message='上传视频已就绪。' if ready else '上传视频已被移除。',
                         video_url=f'/api/v1/event-simulations/jobs/{job.id}/source/video' if ready else None)
    return public, {'video': str(path)} if ready else None


def retry_upload(db, job):
    from .service import submit_source
    path = upload_video_path(job.id)
    if not path.is_file():
        raise HTTPException(409, detail='上传视频已不可用，请重新上传。')
    # Each attempt owns its input, so deleting an older attempt cannot break it.
    import shutil
    identity = uuid4().hex
    target = upload_video_path(identity)
    target.parent.mkdir(parents=True, exist_ok=False)
    try:
        shutil.copyfile(path, target)
        public, private = prepared_source(identity, job.source_name or '上传视频.mp4')
        return submit_source(db, public, private, job.owner_id, retry=True, prepared_id=identity)
    finally:
        discard_if_unreferenced(db, identity)


def discard_if_unreferenced(db, identity):
    # A failed COMMIT can be ambiguous: retain private files if DB state cannot
    # be checked, rather than deleting an input that an active worker may own.
    try:
        db.rollback()
        referenced = db.query(EventSimulationJob.id).filter_by(id=identity).first()
    except Exception:
        log.warning('Unable to confirm reconstruction upload cleanup (%s)', identity)
        return
    if not referenced:
        remove_job_files(identity)
