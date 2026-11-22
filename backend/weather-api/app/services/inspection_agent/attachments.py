"""Inspection-owned private files and SQL associations, independent of agents."""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps
from sqlalchemy import func

from app.agent.media.processing import read_image, video_info
from app.agent.media.types import MediaLimits, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
from app.core.paths import BACKEND_ROOT
from app.llm.errors import AgentError
from app.models.models import User
from app.models.inspection import InspectionAttachment as Attachment, InspectionTurnAttachment as Link
from .memory.conversations import ConversationRepository, error

DOCUMENT_EXTENSIONS = {'.pdf', '.txt', '.md', '.json', '.csv', '.docx', '.xlsx'}
UPLOAD_SLOTS = threading.BoundedSemaphore(2)


def normalize_ids(values):
    if not isinstance(values, (list, tuple)) or len(values) > 3 or any(
            not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{32}', value) for value in values):
        raise ValueError('attachmentIds must contain at most three server attachment IDs')
    return sorted(set(values))


def query_tokens(question):
    question = question[:500].casefold()
    tokens = set(re.findall(r'\w{2,}', question))
    for word in re.findall(r'[\u4e00-\u9fff]+', question):
        tokens.update(word[index:index + 2] for index in range(len(word) - 1))
    return tokens


class AttachmentManager:
    max_file_bytes = 20 * 1024 * 1024
    max_video_bytes = 100 * 1024 * 1024
    max_user_bytes = 200 * 1024 * 1024

    def __init__(self, root=None):
        self.root = Path(root or os.getenv('INSPECTION_ATTACHMENT_ROOT') or
                         BACKEND_ROOT / 'data/inspection-agent/attachments').resolve()
        self.limits = MediaLimits(max_image_pixels=24_000_000, max_video_seconds=180)

    def path(self, user_id, ident):
        if type(user_id) is not int or user_id <= 0 or not re.fullmatch(r'[a-f0-9]{32}', ident):
            raise error(404, 'attachment_not_found', '附件不存在或不可访问。')
        directory = self.root / str(user_id)
        path = directory / (ident + '.bin')
        if directory.is_symlink() or path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise error(404, 'attachment_not_found', '附件不存在或不可访问。')
        return path

    def owned(self, db, user_id, ident, *, available=True):
        row = db.query(Attachment).filter(Attachment.id == ident, Attachment.user_id == user_id).first()
        if row is None:
            raise error(404, 'attachment_not_found', '附件不存在或不可访问。')
        if row.conversation_id:
            ConversationRepository(db, user_id).owned(row.conversation_id)
        if available and (row.is_deleted or row.expires_at and row.expires_at <= datetime.utcnow()):
            raise error(410, 'attachment_unavailable', '附件已删除或过期，请重新上传。')
        return row

    def resolve(self, db, user_id, ident):
        row = self.owned(db, user_id, ident)
        path = self.path(user_id, ident)
        if (not path.is_file() or path.stat().st_size != row.size
                or self.digest(path) != row.sha256):
            raise error(410, 'attachment_unavailable', '附件内容不可用或校验失败。')
        return row, path

    @staticmethod
    def digest(path):
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for part in iter(lambda: stream.read(1024 * 1024), b''): digest.update(part)
        return digest.hexdigest()

    @staticmethod
    def metadata(row):
        unavailable = row.is_deleted or bool(row.expires_at and row.expires_at <= datetime.utcnow())
        return {'id': row.id, 'name': row.name, 'kind': row.kind, 'size': row.size, 'source': 'upload',
                'mime': row.mime, 'metadata': row.metadata_json, 'available': not unavailable,
                'previewUrl': '/api/v1/agent/inspection/attachments/' + row.id + '/content'}

    def _quota(self, db, user_id, lock=True):
        if lock: db.query(User).filter(User.id == user_id).with_for_update().one()
        # Sweep only this owner's uncommitted expired files, retaining tombstones.
        for row in db.query(Attachment).filter(Attachment.user_id == user_id,
                Attachment.is_deleted.is_(False), Attachment.expires_at <= datetime.utcnow()).limit(100):
            self.path(user_id, row.id).unlink(missing_ok=True)
            row.is_deleted, row.chunks = True, []
        db.flush()
        size, count = db.query(func.coalesce(func.sum(Attachment.size), 0), func.count(Attachment.id)).filter(
            Attachment.user_id == user_id, Attachment.is_deleted.is_(False)).one()
        if count >= 100:
            raise error(413, 'attachment_quota', '附件数量达到上限，请先删除不再需要的附件。')
        return size

    def validate(self, path, suffix):
        if suffix in IMAGE_EXTENSIONS:
            # Reuse Traffic's bounded trusted decoder, not its business storage.
            read_image(path, self.limits, verify_only=True)
            with Image.open(path) as image:
                expected = {'.jpg': 'JPEG', '.jpeg': 'JPEG', '.png': 'PNG', '.webp': 'WEBP'}[suffix]
                if image.format != expected or getattr(image, 'n_frames', 1) != 1:
                    raise ValueError('image format mismatch')
                image.load()
                normalized = ImageOps.exif_transpose(image)
                if expected == 'JPEG': normalized = normalized.convert('RGB')
                normalized.info.clear()
                clean = path.with_suffix('.clean')
                try:
                    normalized.save(clean, format=expected)
                    if clean.stat().st_size > self.max_file_bytes: raise ValueError('canonical image limit')
                    dimensions = {'width': normalized.width, 'height': normalized.height, 'normalized': True}
                    clean.replace(path)
                finally:
                    normalized.close(); clean.unlink(missing_ok=True)
                return 'image', Image.MIME[expected], dimensions, []
        if suffix in VIDEO_EXTENSIONS:
            with path.open('rb') as stream: header = stream.read(16)
            if not (header[4:8] == b'ftyp' or suffix == '.webm' and header[:4] == b'\x1aE\xdf\xa3'):
                raise ValueError('video signature')
            return 'video', 'video/webm' if suffix == '.webm' else 'video/mp4', video_info(path, self.limits, 10), []
        result = subprocess.run([sys.executable, '-m',
            'app.services.inspection_agent.attachment_parser', str(path), suffix],
            cwd=BACKEND_ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15, check=False)
        if result.returncode or len(result.stdout) > 2 * 1024 * 1024:
            raise ValueError('document rejected')
        parsed = json.loads(result.stdout)
        mime = {'.pdf': 'application/pdf', '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', '.json': 'application/json',
                '.csv': 'text/csv', '.md': 'text/plain', '.txt': 'text/plain'}[suffix]
        return 'text', mime, parsed['metadata'], parsed['chunks']

    async def upload(self, db, user_id, filename, upload, conversation_id=None):
        from starlette.concurrency import run_in_threadpool
        if not UPLOAD_SLOTS.acquire(blocking=False):
            raise error(429, 'attachment_busy', '附件解析繁忙，请稍后重试。')
        name = re.sub(r'[\x00-\x1f\x7f]', '', Path((filename or '').replace('\\', '/')).name)[:120]
        suffix = Path(name).suffix.lower()
        ident, success = uuid4().hex, False
        path = self.path(user_id, ident)
        try:
            if suffix not in IMAGE_EXTENSIONS | VIDEO_EXTENSIONS | DOCUMENT_EXTENSIONS:
                raise error(422, 'attachment_format', '不支持此文件格式。')
            if conversation_id: ConversationRepository(db, user_id).owned(conversation_id)
            used = self._quota(db, user_id, lock=False)
            db.rollback()  # Never hold a user/SQL lock across streaming awaits.
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            limit = self.max_video_bytes if suffix in VIDEO_EXTENSIONS else self.max_file_bytes
            size = 0
            with path.open('xb') as stream:
                os.chmod(path, 0o600)
                async for part in upload:
                    if not part: continue
                    size += len(part)
                    if size > limit or used + size > self.max_user_bytes:
                        raise error(413, 'attachment_quota', '附件超过大小或用户存储配额。')
                    stream.write(part)
            if not size: raise ValueError('empty upload')
            kind, mime, metadata, chunks = await run_in_threadpool(self.validate, path, suffix)
            size = path.stat().st_size
            used = self._quota(db, user_id)  # Atomic cross-worker quota check before publication.
            if used + size > self.max_user_bytes:
                raise error(413, 'attachment_quota', '附件超过用户存储配额。')
            row = Attachment(id=ident, user_id=user_id, conversation_id=conversation_id, name=name,
                kind=kind, mime=mime, size=size, sha256=self.digest(path), metadata_json=metadata,
                chunks=chunks, expires_at=datetime.utcnow() + timedelta(hours=24), is_deleted=False)
            db.add(row); db.commit()
            success = True
            return self.metadata(row)
        except (ValueError, OSError, subprocess.TimeoutExpired, AgentError):
            raise error(422, 'attachment_invalid', '附件格式、内容或解析资源限制校验未通过。') from None
        finally:
            if not success:
                db.rollback(); path.unlink(missing_ok=True)
            UPLOAD_SLOTS.release()

    def bind(self, db, user_id, conversation_id, turn_id, identifiers):
        for ident in normalize_ids(identifiers):
            db.query(Attachment).filter(Attachment.id == ident, Attachment.user_id == user_id).with_for_update().populate_existing().first()
            row, _ = self.resolve(db, user_id, ident)
            if row.conversation_id and row.conversation_id != conversation_id:
                raise error(403, 'attachment_scope', '附件不属于当前会话，请重新上传。')
            row.conversation_id, row.expires_at = conversation_id, None
            db.add(Link(turn_id=turn_id, attachment_id=ident))

    def for_turn(self, db, user_id, turn_id):
        from app.models.inspection import InspectionPerceptionResult as Result
        rows = db.query(Attachment).join(Link, Link.attachment_id == Attachment.id).filter(
            Link.turn_id == turn_id, Attachment.user_id == user_id).order_by(Attachment.id).all()
        # Derive the original reference from durable, owner-scoped result records.
        # This also supports results created before inline previews were introduced.
        originals = {result.overlay_attachment_id: original for result, original in db.query(Result, Attachment)
            .join(Attachment, Attachment.id == Result.attachment_id)
            .filter(Result.turn_id == turn_id, Result.user_id == user_id, Attachment.user_id == user_id).all()}
        items = []
        for row in rows:
            item = self.metadata(row)
            if row.id in originals:
                item['metadata'] = {**item['metadata'], 'sourceAttachment': self.metadata(originals[row.id])}
            items.append(item)
        return items

    def context_data(self, db, user_id, conversation_id, identifiers, question):
        # Local lexical retrieval stays scoped to the explicitly attached files.
        entries, candidates = [], []
        tokens = query_tokens(question)
        for ident in normalize_ids(identifiers):
            row, _ = self.resolve(db, user_id, ident)
            if row.conversation_id != conversation_id:
                raise error(403, 'attachment_scope', '附件不属于当前会话。')
            entries.append(self.metadata(row))
            for index, chunk in enumerate(row.chunks):
                folded = chunk.casefold()
                score = sum(token in folded for token in tokens)
                candidates.append((score, ident, index, chunk))
        ranked = sorted(candidates, key=lambda item: (-item[0], item[1], item[2]))
        # Give each explicitly selected document a fragment before filling the
        # remaining budget, so comparison requests cannot hide another file.
        selected, represented = [], set()
        for item in ranked:
            if item[1] not in represented:
                selected.append(item); represented.add(item[1])
        for item in ranked:
            if len(selected) >= 3: break
            if item not in selected: selected.append(item)
        selected = selected[:3]
        return entries, [{'attachment_id': ident, 'chunk_index': index, 'text': chunk[:1200]}
                         for _, ident, index, chunk in selected]

    def delete(self, db, user_id, ident):
        row = self.owned(db, user_id, ident, available=False)
        if row.conversation_id:
            conversation = ConversationRepository(db, user_id).owned(row.conversation_id, lock=True)
            if conversation.active_request_id:
                raise error(409, 'conversation_busy', '会话正在处理，请完成后删除附件。')
        row.is_deleted, row.chunks = True, []
        db.commit()  # Durable tombstone precedes content cleanup.
        self.path(user_id, ident).unlink(missing_ok=True)

    def retire_conversation(self, db, user_id, conversation_id):
        rows = db.query(Attachment).filter(Attachment.user_id == user_id,
            Attachment.conversation_id == conversation_id, Attachment.is_deleted.is_(False)).all()
        identifiers = [row.id for row in rows]
        for row in rows: row.is_deleted, row.chunks = True, []
        db.commit()
        for ident in identifiers: self.path(user_id, ident).unlink(missing_ok=True)


def get_attachment_manager():
    return AttachmentManager()
