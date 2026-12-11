"""W2 read-only time windows, source checks, and reproducible comparisons."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import ceil, isfinite
from statistics import fmean
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_

from app.core.event_types import CONGESTION_WARNING
from app.llm.errors import AgentError
from app.models.models import Device, Event
from app.models.traffic_situation import TrafficCongestionSample
from .situation_contracts import (
    SituationAlert, SituationBucket, SituationComparison, SituationDevice, SituationResult, SituationWindowResult,
)


SHANGHAI = ZoneInfo("Asia/Shanghai")
SITUATION_TOOL = "get_traffic_situation"
MAX_WINDOW = timedelta(days=7)
ALERT_LIMIT = 8
MAX_BUCKETS = 24


@dataclass(frozen=True)
class TimeWindow:
    device: SituationDevice
    start: datetime
    end: datetime

    @property
    def minutes(self):
        return (self.end - self.start) // timedelta(minutes=1)


@dataclass(frozen=True)
class Measurement:
    score: float
    profile: str
    policy: Optional[str]


def _cameras(db):
    return db.query(Device.id, Device.name).filter(func.lower(Device.type) == "camera")


def _camera(db, identifier):
    query = _cameras(db)
    exact = query.filter(Device.id == identifier).first()
    if exact:
        return SituationDevice(id=exact.id, name=exact.name)
    matches = query.filter(Device.name == identifier).limit(2).all()
    if not matches:
        raise AgentError("camera_not_found", "未找到该摄像头，请检查设备编号或名称。", 404)
    if len(matches) > 1:
        raise AgentError("ambiguous_camera", "有同名摄像头，请指定设备编号。", 422)
    return SituationDevice(id=matches[0].id, name=matches[0].name)


def _business_time(value):
    return value.replace(tzinfo=SHANGHAI) if value.tzinfo is None else value.astimezone(SHANGHAI)


def _window(db, request, now):
    start, end = _business_time(request.start), _business_time(request.end)
    if (start.second or start.microsecond or end.second or end.microsecond):
        raise AgentError("invalid_situation_window", "态势查询时间请精确到分钟。", 422)
    if not timedelta(minutes=1) <= end - start <= MAX_WINDOW or end > now:
        raise AgentError("invalid_situation_window", "时间范围须已发生，且每段为 1 分钟至 7 天。", 422)
    return TimeWindow(_camera(db, request.deviceId), start, end)


def _utc_naive(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _mean(measurements):
    return round(fmean(m.score for m in measurements), 3) if measurements else None


def _observations(db, window):
    start = _utc_naive(window.start)
    rows = db.query(TrafficCongestionSample).filter(
        TrafficCongestionSample.device_id == window.device.id,
        TrafficCongestionSample.observed_at >= start,
        TrafficCongestionSample.observed_at < _utc_naive(window.end),
    ).order_by(TrafficCongestionSample.observed_at).yield_per(500)
    minutes = {}
    latest = None
    for row in rows:
        if not isfinite(row.score) or not 0 <= row.score <= 10:
            continue
        minute = (row.observed_at - start) // timedelta(minutes=1)
        minutes[minute] = Measurement(row.score, row.profile, row.policy)
        latest = row.observed_at.replace(tzinfo=timezone.utc).astimezone(SHANGHAI)
    return minutes, latest


def _buckets(window, observations):
    width = ceil(window.minutes / MAX_BUCKETS)
    # Round longer bucket widths to readable intervals; minute queries stay exact.
    width = next((value for value in (1, 5, 15, 30, 60, 120, 240, 360, 480, 720) if value >= width), width)
    buckets = []
    for offset in range(0, window.minutes, width):
        duration = min(width, window.minutes - offset)
        points = [observations[minute] for minute in range(offset, offset + duration) if minute in observations]
        buckets.append(SituationBucket(offsetMinutes=offset, durationMinutes=duration,
                                       sampledMinutes=len(points), meanScore=_mean(points)))
    return buckets


def _alerts(db, window):
    # Existing event timestamps are naive local times produced by fromtimestamp.
    # The metric payload identifies detector-generated events, including those
    # recorded before W2. Demo and legacy labels can share the same title/code.
    metrics = Event.meta_data["stats"]["congestion"]
    filters = (
        Event.device_id == window.device.id,
        Event.timestamp >= window.start.astimezone().replace(tzinfo=None),
        Event.timestamp < window.end.astimezone().replace(tzinfo=None),
        Event.meta_data["event_code"].as_string() == CONGESTION_WARNING,
        metrics["confirm_seconds"].as_float() > 0,
        metrics["occupancy"].as_float().between(0.0, 1.0),
        metrics["slow_ratio"].as_float().between(0.0, 1.0),
    )
    count = db.query(func.count(Event.id)).filter(*filters).scalar()
    evidence = or_(Event.video_path != "", Event.snapshot_path != "")
    rows = db.query(Event.id, Event.timestamp, metrics["occupancy"].as_float(), metrics["slow_ratio"].as_float(),
                    evidence).filter(*filters).order_by(Event.timestamp.desc(), Event.id.desc()).limit(ALERT_LIMIT)
    return count, [
        SituationAlert(id=event_id, timestamp=ts.astimezone(SHANGHAI), occupancy=occupancy,
                       slowRatio=slow_ratio, hasEvidence=bool(has_evidence))
        for event_id, ts, occupancy, slow_ratio, has_evidence in rows
    ]


def _read_window(db, window):
    observations, latest = _observations(db, window)
    alert_count, alerts = _alerts(db, window)
    result = SituationWindowResult(
        device=window.device, start=window.start, end=window.end, expectedMinutes=window.minutes,
        sampledMinutes=len(observations), meanScore=_mean(list(observations.values())),
        latestSampleAt=latest, alertCount=alert_count, alerts=alerts, buckets=_buckets(window, observations),
    )
    return result, observations


def _compare(primary, comparison, first, second):
    if primary.expectedMinutes != comparison.expectedMinutes:
        return SituationComparison(matchedMinutes=0)
    same_device = primary.device.id == comparison.device.id
    paired = [
        (first[offset], second[offset])
        for offset in sorted(first.keys() & second.keys())
        if (first[offset].profile == second[offset].profile if same_device
            else first[offset].policy is not None and first[offset].policy == second[offset].policy)
    ]
    if not paired:
        return SituationComparison(matchedMinutes=0)
    first_mean, second_mean = (fmean(m.score for m in series) for series in zip(*paired))
    return SituationComparison(matchedMinutes=len(paired), primaryMean=round(first_mean, 3),
                               comparisonMean=round(second_mean, 3), difference=round(first_mean - second_mean, 3))


def analyze_situation(db, request, *, now=None):
    now = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    primary_window = _window(db, request.primary, now)
    comparison_window = _window(db, request.comparison, now) if request.comparison else None
    primary, first = _read_window(db, primary_window)
    comparison, score_comparison = None, None
    notes = [
        "拥堵评分为摄像头实际采样的 0–10 分画面指标，每分钟取最后一次有效观测。空缺分钟单独显示。",
        "告警数统计已记录的拥堵告警触发次数。缺少采样时，仅凭告警数无法判断整段是否畅通。",
    ]
    if comparison_window:
        comparison, second = _read_window(db, comparison_window)
        score_comparison = _compare(primary, comparison, first, second)
        if primary.expectedMinutes != comparison.expectedMinutes:
            notes.append("两段时长不同，分别展示各自趋势和告警数。评分差值需要等长时段。")
        elif not score_comparison.matchedMinutes:
            notes.append("两段没有同时采到且口径一致的相对分钟，评分差值不可计算。")
        elif score_comparison.matchedMinutes < primary.expectedMinutes:
            notes.append("评分差值只覆盖两段同时有采样且口径一致的相对分钟。")
        if primary.device.id != comparison.device.id:
            notes.append("不同摄像头的视角和车道范围各异，评分反映画面内情况。")
    return SituationResult(queriedAt=now, primary=primary, comparison=comparison,
                           scoreComparison=score_comparison, notes=notes)


def summarize_situation(result):
    if result.comparison:
        text = f"两个时段分别记录 {result.primary.alertCount} 条和 {result.comparison.alertCount} 条拥堵告警。"
        if result.scoreComparison.difference is None:
            return text + "评分样本的对比条件见下方。"
        return text + f"评分比较基于 {result.scoreComparison.matchedMinutes} 个同时有有效采样的相对分钟。"
    return f"{result.primary.device.name} 在指定时段内记录了 {result.primary.alertCount} 条拥堵告警。"
