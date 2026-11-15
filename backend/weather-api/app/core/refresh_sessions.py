"""Persistent, rotating browser sessions. Redis is deliberately not involved."""
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from app.models.models import RefreshSession, RefreshCredential
from app.core.security import create_access_token

IDLE_DAYS = int(os.getenv('REFRESH_SESSION_IDLE_DAYS', '30'))
MAX_DAYS = int(os.getenv('REFRESH_SESSION_MAX_DAYS', '90'))
GRACE_SECONDS = int(os.getenv('REFRESH_ROTATION_GRACE_SECONDS', '10'))
_cookie_setting = os.getenv('AUTH_COOKIE_SECURE', 'true').lower()
if _cookie_setting not in ('true', 'false'):
    raise RuntimeError('AUTH_COOKIE_SECURE must be true or false')
COOKIE_SECURE = _cookie_setting == 'true'
COOKIE_NAME = 'weather_refresh'
COOKIE_PATH = '/api/v1/auth'
ALLOWED_ORIGINS = [v.strip().rstrip('/') for v in os.getenv(
    'AUTH_ALLOWED_ORIGINS', 'http://localhost:5173,http://127.0.0.1:5173').split(',') if v.strip()]
if min(IDLE_DAYS, MAX_DAYS) <= 0 or not 0 <= GRACE_SECONDS <= 30:
    raise RuntimeError('Invalid refresh session lifetime or rotation grace (0..30 seconds)')
if not ALLOWED_ORIGINS or any(
        urlsplit(v).scheme not in ('http', 'https') or not urlsplit(v).netloc
        or '*' in v or urlsplit(v).path or urlsplit(v).query or urlsplit(v).fragment
        or urlsplit(v).username for v in ALLOWED_ORIGINS):
    raise RuntimeError('AUTH_ALLOWED_ORIGINS must contain explicit HTTP(S) origins')


def now():
    return datetime.utcnow()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def protect_browser_request(request: Request, *, login=False):
    origin = request.headers.get('origin')
    # CLI password login remains supported. Browsers send Origin on form POSTs.
    if login and not origin and not request.headers.get('sec-fetch-site'):
        return
    if origin not in ALLOWED_ORIGINS or request.headers.get('sec-fetch-site') == 'cross-site':
        raise HTTPException(403, 'Untrusted authentication origin')
    if not login and request.headers.get('x-weather-csrf') != '1':
        raise HTTPException(403, 'Missing CSRF header')


def cookie(response: Response, raw: str, session: RefreshSession):
    response.set_cookie(COOKIE_NAME, raw, max_age=max(1, int((session.expires_at - now()).total_seconds())),
                        path=COOKIE_PATH, secure=COOKIE_SECURE, httponly=True, samesite='strict')
    response.headers['Cache-Control'] = 'no-store'


def clear_cookie(response):
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH, secure=COOKIE_SECURE, httponly=True, samesite='strict')
    response.headers['Cache-Control'] = 'no-store'


def find_session(db, raw):
    if not raw or len(raw) > 200 or '.' not in raw:
        return None, None
    sid = raw.split('.', 1)[0]
    session = db.query(RefreshSession).filter_by(id=sid).with_for_update().first()
    credential = db.query(RefreshCredential).filter_by(token_hash=digest(raw), session_id=sid).first() if session else None
    return session, credential


def revoke_cookie_session(db, raw):
    session, credential = find_session(db, raw)
    if credential:
        session.revoked_at = now()


def access(user, session):
    return {'access_token': create_access_token({'username': user.username, 'role': user.role,
            'sid': session.id, 'jti': secrets.token_hex(16)}), 'token_type': 'bearer'}


def new_credential(db, session):
    raw = session.id + '.' + secrets.token_urlsafe(48)
    db.add(RefreshCredential(token_hash=digest(raw), session_id=session.id))
    return raw


def start(db, user, request, response):
    revoke_cookie_session(db, request.cookies.get(COOKIE_NAME))
    timestamp = now()
    session = RefreshSession(id=secrets.token_hex(24), user_id=user.id, created_at=timestamp,
                             expires_at=timestamp + timedelta(days=min(IDLE_DAYS, MAX_DAYS)),
                             absolute_expires_at=timestamp + timedelta(days=MAX_DAYS))
    db.add(session)
    raw = new_credential(db, session)
    db.commit()
    cookie(response, raw, session)
    return access(user, session)


def rotate(db, request, response):
    from app.models.models import User
    session, credential = find_session(db, request.cookies.get(COOKIE_NAME))
    timestamp = now()
    if not credential or session.revoked_at or timestamp >= min(session.expires_at, session.absolute_expires_at):
        raise HTTPException(401, 'Refresh session expired or revoked')
    user = db.query(User).filter_by(id=session.user_id).first()
    if not user or not user.is_active:
        session.revoked_at = timestamp
        db.commit()
        raise HTTPException(401, 'Account unavailable')
    if credential.consumed_at:
        if (timestamp - credential.consumed_at).total_seconds() <= GRACE_SECONDS:
            # A racing request must use the browser's newly installed cookie.
            # Never return a successor to the holder of a consumed credential.
            raise HTTPException(409, 'Refresh already in progress')
        session.revoked_at = timestamp
        db.commit()
        raise HTTPException(401, 'Refresh credential replay; session revoked')
    credential.consumed_at = timestamp
    session.expires_at = min(timestamp + timedelta(days=IDLE_DAYS), session.absolute_expires_at)
    raw = new_credential(db, session)
    db.commit()
    cookie(response, raw, session)
    return access(user, session)


def business_access_token(token):
    """Keep a previously authorized long-running request's Spring bearer valid.

    Never an HTTP refresh endpoint: the browser must still refresh before its
    request is authenticated. Only a signed sid-bound credential can be renewed
    here, after rechecking the persistent session and current database account.
    This does not rotate the browser cookie or extend the refresh session.
    """
    import math
    from jose import jwt, JWTError
    from app.core.security import SECRET_KEY, ALGORITHM
    from app.core.database import SessionLocal
    from app.models.models import User
    try:
        claims = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options={'verify_exp': False})
    except JWTError:
        return token  # Spring remains authoritative for legacy/invalid bearers.
    expiry = claims.get('exp')
    if (not claims.get('sid') or type(expiry) not in (int, float)
            or not math.isfinite(expiry) or expiry > now().replace(tzinfo=timezone.utc).timestamp()):
        return token
    with SessionLocal() as db:
        session = db.query(RefreshSession).filter_by(id=claims['sid']).first()
        user = db.query(User).filter_by(id=session.user_id).first() if session else None
        if (not session or session.revoked_at or now() >= min(session.expires_at, session.absolute_expires_at)
                or not user or not user.is_active or user.username != claims.get('username')):
            raise HTTPException(401, 'Business request session expired or revoked')
        return access(user, session)['access_token']
