from datetime import datetime, timezone
import math
from fastapi import APIRouter, Depends, HTTPException, status, Request, Response
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import jwt, JWTError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.models import schemas
from app.models.models import User
from app.core.database import get_db
from app.core import refresh_sessions as sessions
from app.core.security import (
    verify_password,
    get_password_hash,
    SECRET_KEY,
    ALGORITHM,
)

router = APIRouter()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")


def _get_user(db: Session, username: str):
    return db.query(User).filter(User.username == username).first()


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        expires = payload.get('exp')
        # python-jose compares integer seconds with `now > exp`; reject the
        # boundary second as well so an expired token cannot remain usable.
        if (type(expires) not in (int, float) or not math.isfinite(expires)
                or datetime.now(timezone.utc).timestamp() >= expires):
            raise credentials_exception
        username: str = payload.get("username")
        if username is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    user = _get_user(db, username)
    if user is None or not user.is_active:
        raise credentials_exception
    if payload.get('sid'):
        session = db.query(sessions.RefreshSession).filter_by(id=payload['sid'], user_id=user.id).first()
        if not session or session.revoked_at or sessions.now() >= min(session.expires_at, session.absolute_expires_at):
            raise credentials_exception
    return schemas.UserResponse(id=user.id, username=user.username, role=user.role)


def require_admin(current_user: schemas.UserResponse = Depends(get_current_user)):
    # Use the current database role, never a client field or a stale JWT claim.
    if current_user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要管理员权限")
    return current_user


@router.post("/login", response_model=schemas.Token)
def login_for_access_token(
    request: Request, response: Response,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    sessions.protect_browser_request(request, login=True)
    user = _get_user(db, form_data.username)
    if not user or not user.is_active or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return sessions.start(db, user, request, response)


@router.post("/refresh", response_model=schemas.Token)
def refresh(request: Request, response: Response, db: Session = Depends(get_db)):
    sessions.protect_browser_request(request)
    return sessions.rotate(db, request, response)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    sessions.protect_browser_request(request)
    sessions.revoke_cookie_session(db, request.cookies.get(sessions.COOKIE_NAME))
    db.commit()
    sessions.clear_cookie(response)
    return {"status": "ok"}


@router.get("/me", response_model=schemas.UserResponse)
def read_users_me(current_user: schemas.UserResponse = Depends(get_current_user)):
    return current_user


class PasswordChange(BaseModel):
    old_password: str
    new_password: str


@router.put("/password")
def change_password(
    body: PasswordChange,
    current_user: schemas.UserResponse = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == current_user.id).first()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if not verify_password(body.old_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="当前密码错误")
    if len(body.new_password) < 6:
        raise HTTPException(status_code=400, detail="新密码长度不能少于 6 位")
    user.hashed_password = get_password_hash(body.new_password)
    db.query(sessions.RefreshSession).filter_by(user_id=user.id, revoked_at=None).update({'revoked_at': sessions.now()})
    db.commit()
    return {"status": "ok", "message": "密码修改成功"}
