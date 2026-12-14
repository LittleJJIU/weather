"""Fixed projections/queries; no media paths, IPs, plates or event free text."""
import json
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Literal, Optional, Union

from pydantic import Field, constr
from sqlalchemy import and_, create_engine, func, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased, sessionmaker

from app.core.database import engine
from app.llm.errors import AgentError
from app.core.event_types import EVENT_TITLE_ALIASES, ILLEGAL_LANE_CHANGE, ILLEGAL_PARKING, TRAFFIC_STATE_EVENT_TITLES, VIOLATION_EVENT_TITLES
from app.models.event_simulation import EventSimulationJob
from app.services.event_simulation.contracts import JobStatus
from app.models.models import Device, Event, SimulationRecord, TrafficStats
from app.agent.navigation import PAGE_DESCRIPTION, PAGE_TOOL, PageArgs, page_guide
from app.agent.registry import Tool, ToolOutput, ToolRegistry
from app.agent.schemas import StrictModel
from app.agent.workflows.situation import SITUATION_TOOL, analyze_situation
from app.agent.workflows.situation_contracts import SituationRequest
from app.agent.workflows.diagnostic_contracts import DiagnosticRequest
from app.agent.workflows.cameras import select_cameras
from app.agent.workflows.diagnostics import DIAGNOSTIC_TOOL, diagnose_pipeline


class DeviceArgs(StrictModel):
    limit: int = Field(20, ge=1, le=50)


class EventArgs(StrictModel):
    event_id: Optional[int] = Field(None, ge=1, le=2147483647)
    hours: int = Field(24, ge=1, le=168)
    limit: int = Field(10, ge=1, le=30)
    device_id: Optional[constr(strict=True, min_length=1, max_length=50)] = None
    severity: Optional[Literal["danger", "warning", "info"]] = None


class SummaryArgs(StrictModel):
    minutes: int = Field(60, ge=1, le=1440)
    device_id: Optional[constr(strict=True, min_length=1, max_length=50)] = None


class SimulationArgs(StrictModel):
    limit: int = Field(5, ge=1, le=20)


class ReconstructionArgs(StrictModel):
    event_id: Optional[int] = Field(None, ge=1, le=2147483647)
    status: Union[JobStatus, Literal["all"]] = "completed"
    limit: int = Field(10, ge=1, le=30)
    offset: int = Field(0, ge=0, le=100000)
    direct_answer: bool = Field(True, description="只查清单或状态时直接展示。需结合其他数据分析时设为 false。")


def _event_kind(title, description):
    # Preserve the existing API's legacy-parking correction without passing
    # arbitrary titles/descriptions (which can contain plates) to the model.
    if title == VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE] and (description or '').startswith('车辆长时间停滞'):
        return VIOLATION_EVENT_TITLES[ILLEGAL_PARKING]
    for canonical in (*VIOLATION_EVENT_TITLES.values(), *TRAFFIC_STATE_EVENT_TITLES.values()):
        if any(alias in (title or '') for alias in EVENT_TITLE_ALIASES.get(canonical, (canonical,))):
            return canonical
    return '其他交通事件'


def _reconstructions(db, owner_id, args):
    """One latest matching reconstruction per alert, including archived events."""
    job = EventSimulationJob
    newer = aliased(job)

    # Filter before deduplicating. A later failed retry does not erase a completed run.
    def eligible(row):
        conditions = [row.owner_id == owner_id, row.source_kind == "event", row.event_id.isnot(None)]
        if args.event_id is not None:
            conditions.append(row.event_id == args.event_id)
        if args.status != "all":
            conditions.append(row.status == args.status)
        return conditions

    later = db.query(newer.id).filter(
        *eligible(newer), newer.event_id == job.event_id,
        or_(newer.created_at > job.created_at,
            and_(newer.created_at == job.created_at, newer.id > job.id)),
    ).correlate(job).exists()
    query = db.query(job.event_id).filter(*eligible(job))
    total = query.distinct().count()
    rows = query.filter(~later).outerjoin(Event, Event.id == job.event_id).with_entities(
        job.event_id, job.status, job.created_at, Event.timestamp, Event.title, Event.description
    ).order_by(job.created_at.desc(), job.id.desc()).offset(args.offset).limit(args.limit).all()
    return {"event_id": args.event_id, "status": args.status, "total": total,
            "offset": args.offset, "limit": args.limit, "returned": len(rows),
            "items": [{"event_id": row.event_id, "status": row.status,
                       "kind": _event_kind(row.title, row.description) if row.title else "告警",
                       "event_time": row.timestamp.isoformat() if row.timestamp else None,
                       "created_at": row.created_at.isoformat()} for row in rows]}


@lru_cache(maxsize=1)
def _query_sessions():
    # A small independent pool and driver timeouts prevent slow agent queries
    # from exhausting the video/business connection pool. No connection at import.
    query_engine = create_engine(engine.url, pool_pre_ping=True, pool_size=2,
                                 max_overflow=0, pool_timeout=2,
                                 connect_args={"connect_timeout": 3, "read_timeout": 5, "write_timeout": 5})
    return sessionmaker(bind=query_engine, autoflush=False)


def _query_session():
    return _query_sessions()()


def build_traffic_registry(session_factory=None, stream_manager=None, ws_manager=None):
    session_factory = session_factory or _query_session
    def resolve_device(label):
        try:
            with session_factory() as db:
                cameras, _ = select_cameras(db, [label])
                return cameras[0].id
        except SQLAlchemyError:
            raise AgentError("tool_unavailable", "设备资料暂时无法核对。", 503) from None

    registry = ToolRegistry(resolve_device=resolve_device)

    def devices(args, context):
        with session_factory() as db:
            rows = db.query(Device.id, Device.name, Device.type, Device.status,
                            Device.location, Device.ai_enabled).order_by(Device.id).limit(args.limit).all()
            return {"items": [dict(zip(("id", "name", "type", "status", "location", "ai_enabled"), r))
                              for r in rows], "limit": args.limit, "returned": len(rows)}

    def events(args, context):
        since = datetime.now() - timedelta(hours=args.hours)
        with session_factory() as db:
            query = db.query(Event.id, Event.device_id, Event.type, Event.status, Event.timestamp,
                             Event.title, Event.description)
            if args.event_id is not None:
                query = query.filter(Event.id == args.event_id)
                if "hours" not in args.__fields_set__:
                    since = None
            if since:
                query = query.filter(Event.timestamp >= since)
            if args.device_id:
                query = query.filter(Event.device_id == args.device_id)
            if args.severity:
                query = query.filter(Event.type == args.severity)
            rows = query.order_by(Event.timestamp.desc(), Event.id.desc()).limit(args.limit).all()
            return {"since": since.isoformat() if since else None, "event_id": args.event_id, "items": [
                {"id": r.id, "device_id": r.device_id, "severity": r.type, "kind": _event_kind(r.title, r.description),
                 "status": r.status, "timestamp": r.timestamp.isoformat()} for r in rows],
                "returned": len(rows), "limit": args.limit,
                "note": "按时间倒序的有限记录；未返回事件描述、车牌、图片或视频。"}

    def summary(args, context):
        since = datetime.now() - timedelta(minutes=args.minutes)
        with session_factory() as db:
            query = db.query(func.count(TrafficStats.id), func.avg(TrafficStats.vehicle_count),
                             func.avg(TrafficStats.avg_speed), func.avg(TrafficStats.congestion_level),
                             func.max(TrafficStats.timestamp)).filter(TrafficStats.timestamp >= since)
            if args.device_id:
                query = query.filter(TrafficStats.device_id == args.device_id)
            count, vehicles, speed, congestion, latest = query.one()
            return {"since": since.isoformat(), "sample_count": count,
                    "average_vehicle_count_per_sample": round(float(vehicles), 2) if vehicles is not None else None,
                    "average_speed": round(float(speed), 2) if speed is not None else None,
                    "average_congestion_level": round(float(congestion), 3) if congestion is not None else None,
                    "latest_sample_at": latest.isoformat() if latest else None,
                    "note": "采样值均值，不代表累计过车量；速度单位以采集源为准。"}

    def simulations(args, context):
        with session_factory() as db:
            rows = db.query(SimulationRecord.id, SimulationRecord.density, SimulationRecord.duration,
                            SimulationRecord.status, SimulationRecord.created_at).order_by(
                                SimulationRecord.created_at.desc()).limit(args.limit).all()
            return {"items": [{"id": r.id, "density": r.density, "duration_seconds": r.duration,
                               "status": r.status, "created_at": r.created_at.isoformat()} for r in rows],
                    "returned": len(rows), "limit": args.limit}

    def reconstructions(args, context):
        with session_factory() as db:
            return _reconstructions(db, context.user_id, args)

    registry.register(Tool(
        "list_traffic_reconstructions",
        "查询当前账号哪些告警完成了3D仿真、事件重建状态及事件编号，按事件去重。默认已完成，"
        "问某事件进度用 all 查最近一次。支持分页。不含手动上传。无需先查事件列表。",
        ReconstructionArgs, "traffic.reconstructions.read", reconstructions,
    ))

    def situation(args, context):
        with session_factory() as db:
            return json.loads(analyze_situation(db, args).json())

    def diagnostic(args, context):
        from app.core.streamer import stream_manager as active_streams
        from app.core.ws import manager as active_websockets
        with session_factory() as db:
            result = diagnose_pipeline(db, args, stream_manager or active_streams, ws_manager or active_websockets,
                                       allow_visual=context.allow_diagnostic_visual, browser_frames=context.browser_frames)
            return ToolOutput(json.loads(result.report.json(exclude_none=True)), result.jpeg)

    for name, description, schema, handler in [
        ("list_traffic_devices", "查询交通设备名称、状态与位置的有限列表，不含连接配置。", DeviceArgs, devices),
        ("get_traffic_events", "按 event_id 查单个事件，或查询近1至168小时的有限事件列表。指定编号且未传 hours 时不限时间。", EventArgs, events),
        ("get_traffic_summary", "查询近1至1440分钟流量采样均值、速度与拥堵程度。", SummaryArgs, summary),
        (SITUATION_TOOL, "查询指定摄像头和绝对起止时间的拥堵态势，可选另一个摄像头或时段做比较。每段不超过7天，时间精确到分钟。", SituationRequest, situation),
        (DIAGNOSTIC_TOOL, "诊断摄像头取流、AI 检测和跟踪、预览叠加及 WebSocket、规则、告警和统计入库。devices 用名称或编号，不指定返回有界总览。target_class 用模型类别名，如 person；include_timeline 查看状态变化；仅历史问题提供 start/end。visual 默认 none，需核对检测输入用 matched，需看当前原始预览用 preview，必须指定一台摄像头。", DiagnosticRequest, diagnostic),
        (PAGE_TOOL, PAGE_DESCRIPTION, PageArgs, page_guide),
        ("list_traffic_simulations", "仅查仿真工厂中独立的场景生成历史，不能用于查询告警、事件录像或3D重建。", SimulationArgs, simulations),
    ]:
        registry.register(Tool(name, description, schema, "traffic.read", handler))
    return registry
