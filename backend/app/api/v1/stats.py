from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import func
from app.core.database import get_db
from app.models.models import TrafficStats
from datetime import datetime, timedelta

router = APIRouter()

@router.get("/flow")
async def get_flow_stats(db: Session = Depends(get_db)):
    """
    返回流量趋势数据：
    - 今天各小时的平均车辆数（按整点分组）
    - 最近60分钟的分钟级数据（如果有）
    供前端折线图初始化使用。
    """
    now = datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    # 按小时分组：今天0时 ~ 现在
    hourly_rows = (
        db.query(
            func.date_format(TrafficStats.timestamp, '%H:00').label('hour'),
            func.avg(TrafficStats.vehicle_count).label('avg_count'),
        )
        .filter(TrafficStats.timestamp >= today_start)
        .group_by('hour')
        .order_by('hour')
        .all()
    )

    # 最近60分钟分钟级（供实时趋势）
    since_60 = now - timedelta(minutes=60)
    minute_rows = (
        db.query(
            func.date_format(TrafficStats.timestamp, '%H:%i').label('minute'),
            func.avg(TrafficStats.vehicle_count).label('avg_count'),
        )
        .filter(TrafficStats.timestamp >= since_60)
        .group_by('minute')
        .order_by('minute')
        .all()
    )

    # 今日总流量（取最新一条的 vehicle_count 累计值作为参考）
    latest = (
        db.query(TrafficStats)
        .order_by(TrafficStats.timestamp.desc())
        .first()
    )

    def to_list(rows):
        return [{"time": r[0], "value": round(float(r[1] or 0))} for r in rows]

    return {
        "hourly": to_list(hourly_rows),
        "recent": to_list(minute_rows),
        "today_total": latest.vehicle_count if latest else 0,
        "has_data": len(hourly_rows) > 0 or len(minute_rows) > 0,
    }
