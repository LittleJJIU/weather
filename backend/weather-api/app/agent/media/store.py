"""Private attachment ownership, retention, event resolution, and public facade."""
import json
import math
import re
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool

from app.core.evidence_tracking import EVENT_ROOTS, target_guidance
from app.core.paths import BACKEND_ROOT
from ..schemas import Attachment
from ..review.context import project_rules
from ..review.draft import build_review_draft
from .prepare import prepare_media
from .processing import media_error, read_image, read_text, video_info
from .types import IMAGE_EXTENSIONS, TEXT_EXTENSIONS, VIDEO_EXTENSIONS, MediaLimits


class MediaStore:
    def __init__(self, root=None, *, limits=None, session_factory=None, event_roots=None):
        self.root = Path(root or BACKEND_ROOT / "data" / "traffic-agent" / "attachments").resolve()
        self.limits = limits or MediaLimits()
        self.session_factory = session_factory
        self.event_roots = event_roots or dict(EVENT_ROOTS)
        self.lock = threading.Lock()
        self.uploading = set()

    def capabilities(self):
        return {"maxFiles": self.limits.max_files, "maxFileBytes": self.limits.max_file_bytes,
                "maxVideoSeconds": self.limits.max_video_seconds, "retentionHours": self.limits.ttl_seconds // 3600,
                "accept": ",".join(sorted(VIDEO_EXTENSIONS | IMAGE_EXTENSIONS | TEXT_EXTENSIONS))}

    def _user_root(self, user_id):
        if not re.fullmatch(r"[0-9]+", str(user_id)):
            raise media_error(status=403)
        directory = (self.root / str(user_id)).resolve()
        if not directory.is_relative_to(self.root):
            raise media_error(status=403)
        return directory

    def _cleanup(self, directory):
        # Also sweep other owners' expired files; never traverse outside this
        # private root, and never touch an in-progress upload from another user.
        now = time.time()
        for owner in self.root.glob("[0-9]*"):
            if not owner.is_dir() or owner.is_symlink() or not owner.resolve().is_relative_to(self.root):
                continue
            for path in owner.iterdir():
                if (not path.is_symlink() and re.fullmatch(r"[a-f0-9]{32}\.(json|bin|part)", path.name)
                        and now - path.stat().st_mtime > self.limits.ttl_seconds):
                    path.unlink(missing_ok=True)
        return sum(p.stat().st_size for p in directory.glob("*.bin") if not p.is_symlink())

    def _prepare_upload(self, directory):
        with self.lock:
            directory.mkdir(parents=True, exist_ok=True)
            used = self._cleanup(directory)
            if len(list(directory.glob("*.bin"))) >= self.limits.max_user_files:
                raise media_error("attachment_quota", "暂存附件数量已达上限，请等待过期清理后再上传。", 413)
            return used

    async def save_upload(self, user_id, name, stream):
        name = Path(name.replace("\\", "/")).name
        name = re.sub(r"[\x00-\x1f\x7f]", "", name)[:120]
        suffix = Path(name).suffix.lower()
        kind = ("video" if suffix in VIDEO_EXTENSIONS else "image" if suffix in IMAGE_EXTENSIONS
                else "text" if suffix in TEXT_EXTENSIONS else None)
        if not kind:
            raise media_error(message="支持 MP4/MOV/WEBM 视频、JPG/PNG/WEBP 图片和 TXT/MD/CSV/JSON 文本。")
        with self.lock:
            if user_id in self.uploading or len(self.uploading) >= 2:
                raise media_error("busy", "附件正在上传，请稍后重试。", 429)
            self.uploading.add(user_id)
        ident = uuid.uuid4().hex
        directory = self._user_root(user_id)
        partial = directory / (ident + ".part")
        target = directory / (ident + ".bin")
        manifest = directory / (ident + ".json")
        success = False
        try:
            used = await run_in_threadpool(self._prepare_upload, directory)
            size = 0
            with partial.open("xb") as output:
                async for chunk in stream:
                    size += len(chunk)
                    if size > self.limits.max_file_bytes:
                        raise media_error("attachment_too_large", "单个附件最多 200 MB。", 413)
                    if used + size > self.limits.max_user_bytes:
                        raise media_error("attachment_quota", "附件暂存空间已满，请等待过期清理后再上传。", 413)
                    await run_in_threadpool(output.write, chunk)
            if not size:
                raise media_error(message="不能上传空文件。")
            await run_in_threadpool(self._validate, partial, kind)
            attachment = Attachment(id=ident, name=name, kind=kind, size=size)
            partial.replace(target)
            manifest.write_text(json.dumps({**attachment.dict(), "createdAt": time.time()}), encoding="utf-8")
            success = True
            return attachment
        finally:
            try:
                if not success:
                    for path in (partial, target, manifest):
                        path.unlink(missing_ok=True)
            finally:
                with self.lock:
                    self.uploading.discard(user_id)

    def _validate(self, path, kind):
        if kind == "video":
            with path.open("rb") as source:
                header = source.read(16)
            if not (header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}
                    or header.startswith(b"\x1a\x45\xdf\xa3")):
                raise media_error(message="视频内容与格式不符，请上传实际的视频文件。")
            video_info(path, self.limits, 10)
        elif kind == "image":
            read_image(path, self.limits, verify_only=True)
        else:
            read_text(path, self.limits)

    def _event(self, event_id):
        from app.agent.tools.traffic import _event_kind, _query_session
        from app.models.models import Event
        with (self.session_factory or _query_session)() as db:
            row = db.query(Event).filter(Event.id == event_id).first()
            if row is None:
                raise media_error("attachment_not_found", "事件不存在或已被删除。", 404)
            url = row.video_path or row.snapshot_path or ""
            parsed = urlsplit(url)
            path = None
            if not (parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or "\\" in url):
                for prefix, root in self.event_roots.items():
                    if url.startswith(prefix):
                        root = Path(root).resolve()
                        candidate = (root / url[len(prefix):]).resolve()
                        if candidate.is_relative_to(root):
                            path = candidate
                        break
            if path is None:
                raise media_error("unsafe_evidence", "该事件没有可访问的本地证据文件。", 422)
            if not path.is_file():
                failure = path.with_suffix(".json")
                if failure.is_file() and not failure.is_symlink() and failure.stat().st_size <= 4096:
                    try:
                        if json.loads(failure.read_text(encoding="utf-8")).get("status") == "not_recorded_capacity":
                            raise media_error("evidence_unavailable", "该事件录像因证据录制资源繁忙未保存。", 422)
                    except (ValueError, OSError, AttributeError):
                        pass
                raise media_error("attachment_not_found", "事件视频仍在生成或文件已丢失，请稍后重试。", 404)
            suffix = path.suffix.lower()
            kind = "video" if suffix in VIDEO_EXTENSIONS else "image" if suffix in IMAGE_EXTENSIONS else None
            if kind is None or path.stat().st_size > self.limits.max_file_bytes:
                raise media_error(message="事件证据格式不受支持或超过 200 MB。", status=422)
            attachment = Attachment(id=f"event-{event_id}", name=f"事件{event_id}证据{suffix}",
                                    kind=kind, size=path.stat().st_size, source="event", eventId=event_id)
            context = {"eventId": event_id, "kind": _event_kind(row.title, row.description),
                       "recordedAt": row.timestamp.isoformat() if row.timestamp else None,
                       "status": row.status, "deviceId": row.device_id}
            manifest = {}
            sidecar = path.with_suffix(".json")
            if sidecar.is_file():
                if sidecar.is_symlink() or sidecar.stat().st_size > 4 * 1024 * 1024:
                    raise media_error(message="事件证据清单无效。", status=422)
                try:
                    manifest = json.loads(sidecar.read_text(encoding="utf-8"))
                    if not isinstance(manifest, dict):
                        raise ValueError()
                except (ValueError, OSError):
                    raise media_error(message="事件证据清单无法读取。", status=422) from None
            metadata = row.meta_data if isinstance(row.meta_data, dict) else {}
            box = metadata.get("target_bbox_normalized")
            if (isinstance(box, list) and len(box) == 4 and all(type(value) in (int, float)
                    and math.isfinite(value) and 0 <= value <= 1 for value in box) and box[2] > box[0] and box[3] > box[1]):
                context["targetHint"] = {"bboxNormalized": box, "basis": "detector_hint_not_independent_evidence"}
            snapshot = manifest.get("rule_snapshot") or metadata.get("rule_snapshot")
            source = "event_snapshot"
            if not snapshot and row.device_id:
                from app.core.camera_rules import get_camera_rules
                snapshot = {"rules": get_camera_rules(row.device_id)}
                source = "current_reference"
            context["_rules"] = project_rules(snapshot, row.device_id or "", source=source) if snapshot else None
            context["_manifest"] = manifest
            context["_tracking"] = target_guidance(manifest, metadata,
                event_id=event_id, scene_event=context["kind"] == "拥堵预警")
            if context["_tracking"]["mode"] == "scene":
                context.pop("targetHint", None)
            return attachment, path, context

    def resolve(self, user_id, ident):
        if re.fullmatch(r"event-[1-9][0-9]{0,9}", ident):
            return self._event(int(ident[6:]))
        if not re.fullmatch(r"[a-f0-9]{32}", ident):
            raise media_error("attachment_not_found", "附件不存在或无权访问。", 404)
        directory = self._user_root(user_id)
        manifest, path = directory / (ident + ".json"), directory / (ident + ".bin")
        try:
            if manifest.is_symlink() or path.is_symlink():
                raise ValueError()
            data = json.loads(manifest.read_text(encoding="utf-8"))
            created = float(data.pop("createdAt"))
            attachment = Attachment.parse_obj(data)
            if attachment.id != ident or attachment.source != "upload" or not path.is_file():
                raise ValueError()
        except (OSError, ValueError, TypeError, KeyError):
            raise media_error("attachment_not_found", "附件不存在或无权访问。", 404) from None
        if not math.isfinite(created) or time.time() - created >= self.limits.ttl_seconds:
            raise media_error("attachment_expired", "上传附件已过期，请重新上传后发送。", 410)
        return attachment, path, None

    def review_draft(self, user_id, event_id):
        attachment, _, context = self.resolve(user_id, f"event-{event_id}")
        return build_review_draft(attachment, context, event_id)

    def prepare(self, user_id, identifiers, deadline, *, max_images=6, frames_per_batch=160, frame_stride=None):
        return prepare_media(self, user_id, identifiers, deadline, max_images=max_images,
                             frames_per_batch=frames_per_batch, frame_stride=frame_stride)


media_store = MediaStore()
