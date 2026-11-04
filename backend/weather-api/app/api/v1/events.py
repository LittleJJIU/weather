from fastapi import APIRouter, Depends, HTTPException, Query
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import and_, desc, or_
from app.core.database import get_db
from app.core.event_types import (
    CONGESTION_WARNING,
    EVENT_TITLE_ALIASES,
    ILLEGAL_LANE_CHANGE,
    ILLEGAL_PARKING,
    TRAFFIC_STATE_EVENT_TITLES,
    VIOLATION_EVENT_TITLES,
    VIOLATION_TITLES,
)
from app.models.models import Event as EventModel
from app.models.schemas import EventCreate, EventResponse
from datetime import datetime
from pydantic import BaseModel
from fastapi.responses import JSONResponse
from app.api.v1.auth import get_current_user
from app.core.evidence_tracking import resolve_evidence_path, read_manifest, target_guidance

router = APIRouter()

class BulkIdsRequest(BaseModel):
    ids: List[int]


@router.get("/{event_id}/tracking")
def event_target_tracking(event_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    """Authenticated, fixed event lookup; no client-supplied file paths."""
    event = db.query(EventModel).filter(EventModel.id == event_id).first()
    if event is None:
        raise HTTPException(404, detail="事件不存在。")
    try:
        path = resolve_evidence_path(event.video_path or "")
        manifest = read_manifest(path)
        if not manifest:
            raise HTTPException(404, detail="该录像暂无定位资料。")
        scene = event.title == TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING]
        data = target_guidance(manifest, event.meta_data, event_id=event_id, scene_event=scene)
        return JSONResponse(data, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    except (ValueError, OSError, TypeError):
        raise HTTPException(422, detail="录像定位资料无效或不可读取。") from None


def _is_legacy_parking_event(event) -> bool:
    """Recognize parking events written with the old lane-change title bug."""
    return (
        event.title == VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE]
        and (event.description or "").startswith("车辆长时间停滞")
    )


def _event_response(event) -> EventResponse:
    """Expose legacy misclassified rows correctly without mutating user data."""
    response = EventResponse.from_orm(event)
    if _is_legacy_parking_event(event):
        response.title = VIOLATION_EVENT_TITLES[ILLEGAL_PARKING]
        response.meta_data = dict(response.meta_data or {})
        response.meta_data.setdefault("event_code", ILLEGAL_PARKING)
    return response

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
        "items": [_event_response(e) for e in items],
        "total": total,
        "page": page,
        "page_size": page_size,
    }

@router.get("/stats")
async def get_event_stats(db: Session = Depends(get_db)):
    today = datetime.now().date()

    # The violation distribution contains exactly four canonical violations.
    # Title aliases keep existing rows readable after the event-name cleanup.
    legacy_parking = and_(
        EventModel.title == VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE],
        EventModel.description.isnot(None),
        EventModel.description.like("车辆长时间停滞%"),
    )
    violation_counts = {}
    for vtype in VIOLATION_TITLES:
        aliases = EVENT_TITLE_ALIASES.get(vtype, (vtype,))
        title_match = or_(*(
            EventModel.title.like(f"%{title}%") for title in aliases
        ))
        if vtype == VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE]:
            title_match = and_(title_match, ~legacy_parking)
        elif vtype == VIOLATION_EVENT_TITLES[ILLEGAL_PARKING]:
            title_match = or_(title_match, legacy_parking)
        count = db.query(EventModel).filter(title_match).count()
        violation_counts[vtype] = count

    congestion_title = TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING]
    traffic_state_counts = {
        congestion_title: db.query(EventModel).filter(
            EventModel.title.like(f"%{congestion_title}%")
        ).count()
    }

    return {
        "total_events": db.query(EventModel).count(),
        "danger_count": db.query(EventModel).filter(EventModel.type == "danger").count(),
        "warning_count": db.query(EventModel).filter(EventModel.type == "warning").count(),
        "today_count": db.query(EventModel).filter(EventModel.timestamp >= today).count(),
        "pending_count": db.query(EventModel).filter(EventModel.status == "pending").count(),
        "violation_counts": violation_counts,
        "traffic_state_counts": traffic_state_counts,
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
        video_path=event.video_path,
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
    return _event_response(ev)

@router.patch("/{event_id}/ignore", response_model=EventResponse)
async def ignore_event(event_id: int, db: Session = Depends(get_db)):
    ev = db.query(EventModel).filter(EventModel.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found")
    ev.status = "ignored"
    db.commit()
    db.refresh(ev)
    return _event_response(ev)

@router.patch("/{event_id}/reset", response_model=EventResponse)
async def reset_event(event_id: int, db: Session = Depends(get_db)):
    ev = db.query(EventModel).filter(EventModel.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found")
    ev.status = "pending"
    db.commit()
    db.refresh(ev)
    return _event_response(ev)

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
