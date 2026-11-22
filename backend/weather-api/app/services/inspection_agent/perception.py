"""Authorized attachment capability passed by the server, never by the model."""
import os
from uuid import uuid4

from app.models.inspection import (InspectionTurn as Turn, InspectionAttachment as Attachment,
    InspectionTurnAttachment as Link, InspectionPerceptionResult as Result)
from .attachments import AttachmentManager
from .memory.conversations import error, ConversationRepository
from .segmentation_client import SegmentationClient, SegmentationError
from .request_control import check_request, RequestLimitError


class AttachmentAccess:
    def __init__(self, sessions, user_id, conversation_id, turn_id, attachment_ids):
        self.sessions, self.user_id = sessions, user_id
        self.conversation_id, self.turn_id = conversation_id, turn_id
        self.attachment_ids = frozenset(attachment_ids)
        self.manager = AttachmentManager()

    def _turn(self, db):
        check_request()
        ConversationRepository(db, self.user_id).owned(self.conversation_id)
        turn = db.query(Turn).filter(Turn.id == self.turn_id, Turn.conversation_id == self.conversation_id).first()
        if turn is None or turn.status != 'processing':
            raise SegmentationError('segmentation_scope_invalid', '该消息已结束或附件作用域无效。')

    def image(self, ident):
        if ident not in self.attachment_ids:
            raise SegmentationError('segmentation_forbidden', '只能分析当前消息中已授权的图片附件。')
        with self.sessions() as db:
            self._turn(db)
            row, path = self.manager.resolve(db, self.user_id, ident)
            link = db.query(Link).filter(Link.turn_id == self.turn_id, Link.attachment_id == ident).first()
            if not link or row.conversation_id != self.conversation_id or row.kind != 'image':
                raise SegmentationError('segmentation_forbidden', '附件不是当前消息已授权的图片。')
            return path, (row.metadata_json['width'], row.metadata_json['height'])

    def save(self, ident, metrics, overlay):
        result_id, overlay_id = uuid4().hex, uuid4().hex
        path = self.manager.path(self.user_id, overlay_id)
        committed = False
        try:
            with self.sessions() as db:
                self._turn(db)
                self.manager.resolve(db, self.user_id, ident)
                used = self.manager._quota(db, self.user_id)
                if used + len(overlay) > self.manager.max_user_bytes:
                    raise SegmentationError('attachment_quota', '结果图超过存储配额。')
                with path.open('xb') as stream:
                    os.chmod(path, 0o600); stream.write(overlay)
                row = Attachment(id=overlay_id, user_id=self.user_id, conversation_id=self.conversation_id,
                    name='segmentation-' + result_id + '.png', kind='image', mime='image/png', size=len(overlay),
                    sha256=self.manager.digest(path), metadata_json={'width': metrics['image_width'],
                        'height': metrics['image_height'], 'resultId': result_id, 'derived': True}, chunks=[],
                    expires_at=None, is_deleted=False)
                db.add(row); db.flush()
                db.add(Link(turn_id=self.turn_id, attachment_id=overlay_id))
                db.add(Result(id=result_id, user_id=self.user_id, attachment_id=ident, turn_id=self.turn_id,
                              overlay_attachment_id=overlay_id, metrics=metrics))
                check_request()
                db.commit(); committed = True
            return {'success': True, 'result_id': result_id, 'attachment_id': ident,
                    'overlay_attachment_id': overlay_id, 'metrics': metrics,
                    'result_url': '/api/v1/agent/inspection/perception-results/' + result_id}
        finally:
            if not committed: path.unlink(missing_ok=True)


def segment_crack_image(context, args):
    access = getattr(context, 'attachment_access', None)
    if access is None or access.user_id != context.user.id:
        raise SegmentationError('segmentation_forbidden', '没有当前用户授权的图片附件。')
    try:
        path, size = access.image(args['attachment_id'])
        metrics, overlay = SegmentationClient().segment(path, size)
        return access.save(args['attachment_id'], metrics, overlay)
    except SegmentationError:
        raise
    except RequestLimitError:
        raise
    except Exception:
        raise SegmentationError('segmentation_invalid_response', '分割失败，未取得可信检测结果。') from None
