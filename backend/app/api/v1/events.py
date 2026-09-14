from fastapi import APIRouter, Depends, HTTPException, Query
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import desc
from app.core.database import get_db
from app.models.models import Event as EventModel
from app.models.schemas import EventCreate, EventResponse
from datetime import datetime
from pydantic import BaseModel

router = APIRouter()

class BulkIdsRequest(BaseModel):
    ids: List[int]

@router.get("/")
async def get_events(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    type: Optional[str] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
):
    query = db.query(EventModel)

    if type:
        query = query.filter(EventModel.type == type)
    if status:
        if status == "pending":
            query = query.filter((EventModel.status == "pending") | (EventModel.status == None))
        else:
            query = query.filter(EventModel.status == status)
    if search:
        like = f"%{search}%"
        query = query.filter(
            (EventModel.title.like(like)) | (EventModel.description.like(like))
        )

    total = query.count()
    items = (
        query.order_by(desc(EventModel.timestamp))
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    return {
        "items": [EventResponse.from_orm(e) for e in items],
        "total": total,
        "page": page,
        "page_size": page_size,
    }

@router.get("/stats")
async def get_event_stats(db: Session = Depends(get_db)):
    today = datetime.now().date()

    # 按 title 统计违规数量（key 与前端 Analysis.vue 一致）
    VIOLATION_TYPES = ["超速行驶", "违规变道", "逆行", "违规停车", "拥堵预警"]
    violation_counts = {}
    for vtype in VIOLATION_TYPES:
        count = db.query(EventModel).filter(
            EventModel.title.like(f"%{vtype}%")
        ).count()
        violation_counts[vtype] = count

    return {
        "total_events": db.query(EventModel).count(),
        "danger_count": db.query(EventModel).filter(EventModel.type == "danger").count(),
        "warning_count": db.query(EventModel).filter(EventModel.type == "warning").count(),
        "today_count": db.query(EventModel).filter(EventModel.timestamp >= today).count(),
        "pending_count": db.query(EventModel).filter(EventModel.status == "pending").count(),
        "violation_counts": violation_counts,
    }

@router.post("/", response_model=bool)
async def create_event(event: EventCreate, db: Session = Depends(get_db)):
    db_event = EventModel(
        type=event.type,
        title=event.title,
        description=event.description,
        device_id=event.device_id,
        timestamp=event.timestamp or datetime.now(),
        snapshot_path=event.snapshot_path,
        meta_data=event.meta_data,
        status="pending",
    )
    db.add(db_event)
    db.commit()
    return True

@router.patch("/{event_id}/confirm", response_model=EventResponse)
async def confirm_event(event_id: int, db: Session = Depends(get_db)):
    ev = db.query(EventModel).filter(EventModel.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found")
    ev.status = "confirmed"
    db.commit()
    db.refresh(ev)
    return ev

@router.patch("/{event_id}/ignore", response_model=EventResponse)
async def ignore_event(event_id: int, db: Session = Depends(get_db)):
    ev = db.query(EventModel).filter(EventModel.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found")
    ev.status = "ignored"
    db.commit()
    db.refresh(ev)
    return ev

@router.patch("/{event_id}/reset", response_model=EventResponse)
async def reset_event(event_id: int, db: Session = Depends(get_db)):
    ev = db.query(EventModel).filter(EventModel.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found")
    ev.status = "pending"
    db.commit()
    db.refresh(ev)
    return ev

@router.post("/bulk/confirm")
async def bulk_confirm(body: BulkIdsRequest, db: Session = Depends(get_db)):
    db.query(EventModel).filter(EventModel.id.in_(body.ids)).update(
        {"status": "confirmed"}, synchronize_session=False
    )
    db.commit()
    return {"updated": len(body.ids)}

@router.post("/bulk/ignore")
async def bulk_ignore(body: BulkIdsRequest, db: Session = Depends(get_db)):
    db.query(EventModel).filter(EventModel.id.in_(body.ids)).update(
        {"status": "ignored"}, synchronize_session=False
    )
    db.commit()
    return {"updated": len(body.ids)}

@router.post("/bulk/delete")
async def bulk_delete(body: BulkIdsRequest, db: Session = Depends(get_db)):
    db.query(EventModel).filter(EventModel.id.in_(body.ids)).delete(
        synchronize_session=False
    )
    db.commit()
    return {"deleted": len(body.ids)}

@router.delete("/{event_id}")
async def delete_event(event_id: int, db: Session = Depends(get_db)):
    ev = db.query(EventModel).filter(EventModel.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found")
    db.delete(ev)
    db.commit()
    return {"status": "success"}
