"""Explicit confirmed alarm writes. Never registered as an LLM tool.

Java's existing endpoint has no idempotency key. A durable processing journal
therefore fences all retries; uncertain outcomes require manual reconciliation.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timedelta
from uuid import uuid4
from urllib.parse import urlsplit

import requests
from sqlalchemy.exc import IntegrityError

from app.core.refresh_sessions import business_access_token
from app.models.inspection import InspectionPerceptionResult as Result, InspectionAlarmWrite as Write
from .attachments import AttachmentManager
from .memory.conversations import error


def require_writer(user):
    configured = os.getenv('INSPECTION_ALARM_WRITE_ALLOWED_ROLES', 'admin')
    roles = {role.strip() for role in configured.split(',')} & {'admin', 'user'}
    if user.role not in roles: raise error(403, 'alarm_write_forbidden', '当前用户没有保存告警的权限。')


def owned_result(db, user_id, ident):
    result = db.query(Result).filter(Result.id == ident, Result.user_id == user_id).first()
    if result is None: raise error(404, 'perception_result_not_found', '结果不存在或不可访问。')
    manager = AttachmentManager()
    manager.resolve(db, user_id, result.attachment_id)
    manager.resolve(db, user_id, result.overlay_attachment_id)
    return result


def prepare_write(db, user, result_id, request_id):
    require_writer(user)
    result = owned_result(db, user.id, result_id)
    if not result.metrics['detected']:
        raise error(422, 'alarm_no_crack', '无裂缝结果不能保存为裂缝告警。')
    fingerprint = hashlib.sha256(json.dumps({'result_id': result_id}, sort_keys=True).encode()).hexdigest()
    row = db.query(Write).filter(Write.user_id == user.id, Write.client_request_id == request_id).with_for_update().first()
    if row and row.fingerprint != fingerprint:
        raise error(409, 'request_id_conflict', '同一保存请求 ID 不能用于不同结果。')
    if row is None:
        row = db.query(Write).filter(Write.result_id == result_id, Write.user_id == user.id).with_for_update().first()
    if row and row.status != 'prepared':
        if row.status == 'completed': return {'status': 'completed', 'response': row.response}
        raise error(409, 'alarm_write_uncertain', '保存请求已发出或结果未知，禁止自动重试，请人工核对。')
    token = secrets.token_urlsafe(32)
    if row is None:
        row = Write(id=uuid4().hex, user_id=user.id, client_request_id=request_id, result_id=result_id,
                    fingerprint=fingerprint, status='prepared')
        db.add(row)
    row.confirmation_hash = hashlib.sha256(token.encode()).hexdigest()
    row.expires_at = datetime.utcnow() + timedelta(minutes=5)
    try: db.commit()
    except IntegrityError:
        db.rollback()
        raise error(409, 'alarm_write_conflict', '保存请求已存在，请读取原请求状态。') from None
    return {'status': 'confirmation_required', 'confirmationToken': token, 'expiresAt': row.expires_at,
            'clientRequestId': row.client_request_id,
            'metrics': result.metrics, 'message': '确认把该 SegMAN 结果写入告警库？此操作会创建真实告警。'}


def consume_grant(db, user, grant, body):
    """Atomically authorize one Spring dispatch of the exact confirmed overlay."""
    require_writer(user)
    result = owned_result(db, user.id, body.resultId)
    overlay = AttachmentManager().owned(db, user.id, result.overlay_attachment_id)
    metrics = result.metrics
    if (body.sha256 != overlay.sha256 or body.type != metrics['type']
            or body.min_width != metrics['min_width_px'] or body.max_width != metrics['max_width_px']):
        raise error(403, 'alarm_grant_invalid', '告警写入凭据无效。')
    consumed = db.query(Write).filter(
        Write.user_id == user.id, Write.result_id == result.id,
        Write.client_request_id == body.clientRequestId, Write.status == 'processing',
        Write.expires_at > datetime.utcnow(),
        Write.confirmation_hash == hashlib.sha256(grant.encode()).hexdigest()
    ).update({Write.status: 'consumed'}, synchronize_session=False)
    if not consumed:
        db.rollback()
        raise error(403, 'alarm_grant_invalid', '告警写入凭据无效。')
    db.commit()
    return {'consumed': True}


def confirm_write(db, user, token, result_id, request_id, confirmation_token):
    require_writer(user)
    result = owned_result(db, user.id, result_id)
    row = db.query(Write).filter(Write.user_id == user.id, Write.client_request_id == request_id).first()
    if row is None or row.result_id != result_id:
        raise error(409, 'alarm_confirmation_required', '请先生成该结果的保存确认。')
    if row.status == 'completed': return row.response
    if row.status != 'prepared':
        raise error(409, 'alarm_write_uncertain', '结果未知或正在处理，禁止自动重复写入，请人工核对。')
    if row.expires_at < datetime.utcnow() or not hmac.compare_digest(row.confirmation_hash,
            hashlib.sha256(confirmation_token.encode()).hexdigest()):
        raise error(403, 'alarm_confirmation_invalid', '确认无效或过期，请重新确认。')
    bearer = business_access_token(token)
    manager = AttachmentManager()
    overlay, path = manager.resolve(db, user.id, result.overlay_attachment_id)
    metrics = dict(result.metrics)
    base = os.getenv('INSPECTION_ALARM_BASE_URL', 'http://127.0.0.1:8081').strip().rstrip('/')
    try:
        url = urlsplit(base)
        if (url.scheme not in {'http', 'https'} or not url.hostname or url.port == 0 or url.path
                or url.username or url.password or url.query or url.fragment): raise ValueError()
    except ValueError:
        raise error(503, 'alarm_config_error', '告警服务配置无效。') from None
    # Replace the browser confirmation with a grant the client never receives.
    grant = secrets.token_urlsafe(32)
    write_id = row.id
    claimed = db.query(Write).filter(Write.id == row.id, Write.status == 'prepared',
        Write.confirmation_hash == row.confirmation_hash, Write.expires_at > datetime.utcnow()
    ).update({Write.status: 'processing', Write.confirmation_hash: hashlib.sha256(grant.encode()).hexdigest()},
             synchronize_session=False)
    db.commit()  # At most one outbound Java call, even across workers/crashes.
    if not claimed: raise error(409, 'alarm_write_uncertain', '保存请求已被处理，请核对原结果。')
    response_data = None
    try:
        with requests.Session() as session, path.open('rb') as stream:
            session.trust_env = False
            response = session.post(base + '/api/agent/alarms/image',
                headers={'Authorization': 'Bearer ' + bearer, 'X-Alarm-Grant': grant},
                files={'file': ('segmentation.png', stream, 'image/png')},
                data={'resultId': result_id, 'clientRequestId': request_id,
                      'type': metrics['type'], 'min_width': metrics['min_width_px'], 'max_width': metrics['max_width_px']},
                timeout=(3, 15), allow_redirects=False)
            if response.status_code == 200 and re.fullmatch(r'文件已保存: [A-Za-z0-9_.-]{1,100}', response.text.strip()):
                response_data = {'status': 'completed', 'resultId': result_id, 'message': '已确认保存告警。'}
    except (requests.RequestException, OSError):
        pass
    if db.query(Write.status).filter(Write.id == write_id).scalar() != 'consumed':
        response_data = None
    db.query(Write).filter(Write.id == write_id).update(
        {Write.status: 'completed' if response_data else 'uncertain', Write.response: response_data}, synchronize_session=False)
    db.commit()
    if response_data is None:
        raise error(502, 'alarm_write_uncertain', '告警保存结果尚未确认，请人工核对；不会自动重试写入。')
    return response_data
