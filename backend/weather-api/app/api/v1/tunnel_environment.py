"""Authenticated environment reads; administrative configuration and ingestion."""
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session
from app.api.v1.auth import require_admin
from app.api.v1.tunnel import allowed_user
from app.core.database import get_db
from app.services.tunnel import environment as service
from app.services.tunnel.environment_schemas import ReadingBatch, SectionInput, SensorInput

router = APIRouter(prefix='/tunnel/environment', tags=['tunnel-environment'], dependencies=[Depends(allowed_user)])


def commit(db, operation, *args):
    try:
        result = operation(db, *args)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


@router.get('/snapshot')
def snapshot(response: Response, user=Depends(allowed_user), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'private, no-store'
    return service.snapshot(db, user.role == 'admin')


@router.post('/sections', dependencies=[Depends(require_admin)], status_code=201)
def create_section(value: SectionInput, db: Session = Depends(get_db)):
    return commit(db, service.save_section, value)


@router.put('/sections/{identity}', dependencies=[Depends(require_admin)])
def update_section(identity: str, value: SectionInput, db: Session = Depends(get_db)):
    return commit(db, service.save_section, value, identity)


@router.delete('/sections/{identity}', dependencies=[Depends(require_admin)], status_code=204)
def delete_section(identity: str, db: Session = Depends(get_db)):
    commit(db, service.delete_section, identity)


@router.post('/sensors', dependencies=[Depends(require_admin)], status_code=201)
def create_sensor(value: SensorInput, db: Session = Depends(get_db)):
    return commit(db, service.save_sensor, value)


@router.put('/sensors/{identity}', dependencies=[Depends(require_admin)])
def update_sensor(identity: str, value: SensorInput, db: Session = Depends(get_db)):
    return commit(db, service.save_sensor, value, identity)


@router.delete('/sensors/{identity}', dependencies=[Depends(require_admin)], status_code=204)
def delete_sensor(identity: str, db: Session = Depends(get_db)):
    commit(db, service.delete_sensor, identity)


async def bounded_batch(request: Request):
    if request.headers.get('content-type', '').split(';')[0].lower() != 'application/json':
        raise HTTPException(415, '仅支持 JSON 读数')
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > 65536:
            raise HTTPException(413, '上报内容过大')
        payload.extend(chunk)
    try:
        return ReadingBatch.parse_raw(payload)
    except ValidationError as exc:
        raise HTTPException(422, detail=exc.errors()) from exc


@router.post('/readings', dependencies=[Depends(require_admin)])
def readings(value: ReadingBatch = Depends(bounded_batch), db: Session = Depends(get_db)):
    return commit(db, service.ingest, value)


@router.get('/sensors/{identity}/history')
def history(identity: str, response: Response, hours: int = Query(1, ge=1, le=24), db: Session = Depends(get_db)):
    end = datetime.utcnow()
    response.headers['Cache-Control'] = 'private, no-store'
    return service.history(db, identity, end - timedelta(hours=hours), end)
