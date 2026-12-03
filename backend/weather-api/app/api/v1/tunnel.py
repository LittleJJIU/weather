"""Authenticated in-memory tunnel frame enhancement and detection."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from app.api.v1.auth import get_current_user
from app.services.tunnel.service import (
    MAX_FRAME_BYTES, DetectorUnavailable, InvalidFrame, ModelUnavailable,
    ProcessingBusy, service,
)


def allowed_user(user=Depends(get_current_user)):
    if user.role not in {'admin', 'user'}:
        raise HTTPException(403, detail='当前账号无权使用隧道防护')
    return user


router = APIRouter(prefix='/tunnel', tags=['tunnel'], dependencies=[Depends(allowed_user)])


@router.get('/status')
def status(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return service.status()


@router.post('/frame')
async def frame(request: Request, response: Response,
                variant: Literal['easy', 'medium', 'difficult'] = 'easy',
                frame_id: int = Query(0, ge=0, le=9007199254740991),
                timestamp: float = Query(0, ge=0, le=86400), detect: bool = False,
                confidence: float | None = Query(None, gt=0, lt=1), enhance: bool = True):
    if request.headers.get('content-type', '').split(';')[0].lower() not in {'image/jpeg', 'image/png'}:
        raise HTTPException(415, detail='仅支持图像帧')
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > MAX_FRAME_BYTES:
            raise HTTPException(413, detail='图像大小超出限制')
        payload.extend(chunk)
    try:
        result = await run_in_threadpool(service.process, bytes(payload), variant, frame_id, timestamp, detect, confidence, enhance)
    except InvalidFrame as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except ProcessingBusy as exc:
        raise HTTPException(429, detail=str(exc), headers={'Retry-After': '1'}) from exc
    except DetectorUnavailable as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except ModelUnavailable as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    response.headers['Cache-Control'] = 'private, no-store'
    return result
