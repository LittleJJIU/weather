"""Read-only W3 analysis of observed camera stages and persisted records."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from typing import Optional
from unicodedata import normalize

import yaml
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError

from app.core.camera_rules import enabled_shapes, get_camera_rules
from app.core.detection_settings import get_detection_profile
from app.core.traffic_diagnostics import FRAME_FRESH_SECONDS, STATS_INTERVAL_SECONDS
from app.llm.errors import AgentError
from app.models.models import Device, Event, TrafficStats
from app.models.traffic_situation import TrafficCongestionSample
from .diagnostic_contracts import MAX_CAMERAS, CameraDiagnostic, DiagnosticReport, Finding, FrameReference, Transition
from .situation import SHANGHAI


DIAGNOSTIC_TOOL = "diagnose_traffic_pipeline"


@dataclass(frozen=True)
class DiagnosticResult:
    report: DiagnosticReport
    jpeg: Optional[bytes] = None


def _time(value):
    return datetime.fromtimestamp(value, SHANGHAI) if value is not None else None


def _business_time(value):
    return value.replace(tzinfo=SHANGHAI) if value.tzinfo is None else value.astimezone(SHANGHAI)


def _numbered_camera_label(identifier):
    compact = "".join(normalize("NFKC", identifier).split())
    match = re.fullmatch(r"(?:摄像[头机]([0-9]{1,8})号?|([0-9]{1,8})号?摄像[头机])", compact)
    return (match[1] or match[2]) if match else None


def _select_cameras(db, devices):
    query = db.query(Device.id, Device.name, Device.status, Device.model_type, Device.ai_enabled).filter(
        func.lower(Device.type) == "camera"
    )
    if not devices:
        return query.order_by(Device.id).limit(MAX_CAMERAS).all(), query.count()
    selected = {}
    for identifier in devices:
        row = query.filter(Device.id == identifier).first()
        if row is None:
            matches = query.filter(Device.name == identifier).limit(2).all()
            alias = _numbered_camera_label(identifier)
            if not matches and alias:
                matches = query.filter(Device.name == alias).limit(2).all()
            if not matches:
                raise AgentError("camera_not_found", f"未找到摄像头「{identifier}」，请核对名称或编号。", 404)
            if len(matches) > 1:
                raise AgentError("ambiguous_camera", f"有多个摄像头名为「{identifier}」，请指定设备编号。", 422)
            row = matches[0]
        selected[row.id] = row
    return list(selected.values()), len(selected)


def _persisted(db, camera_ids, start, end):
    result = {camera_id: {} for camera_id in camera_ids}
    if not result:
        return result
    for key, stamp, utc in (
        ("event_store", Event.timestamp, False),
        ("traffic_stats", TrafficStats.timestamp, False),
        ("congestion_sample", TrafficCongestionSample.observed_at, True),
    ):
        lower = (start.astimezone(timezone.utc) if utc else start).replace(tzinfo=None)
        upper = (end.astimezone(timezone.utc) if utc else end).replace(tzinfo=None)
        table = stamp.class_
        try:
            rows = db.query(table.device_id, func.count(), func.max(stamp)).filter(
                table.device_id.in_(camera_ids), stamp >= lower, stamp < upper
            ).group_by(table.device_id).all()
        except SQLAlchemyError:
            db.rollback()
            for records in result.values():
                records[key] = {"status": "unavailable"}
            continue
        for records in result.values():
            records[key] = {"status": "ok", "count": 0}
        for camera_id, count, latest in rows:
            result[camera_id][key] = {"status": "ok", "count": count,
                                     "latest_at": latest.replace(tzinfo=timezone.utc if utc else SHANGHAI)}
    return result


def _configuration(camera_id, target, model):
    profile = get_detection_profile(camera_id)
    rules = get_camera_rules(camera_id)
    from app.core.rules import anomaly_config
    info = {
        "lane_regions": len(enabled_shapes(rules, "regions", "lane")),
        "rules_enabled": bool(anomaly_config.get("enabled", True)),
        "rule_pre_roll_seconds": anomaly_config.get("event_clip_pre_seconds", 5.0),
        "inference_class_count": len(profile["inference_classes"]),
        "visible_class_count": len(profile["visible_classes"]),
        "analytics_class_count": len(profile["analytics_classes"]),
        "detector_class_profile_applies": model != "3d",
    }
    if target:
        info["target"] = {
            "configured": target in profile["class_thresholds"],
            "inference": target in profile["inference_classes"],
            "visible": target in profile["visible_classes"],
            "analytics": target in profile["analytics_classes"],
            "threshold": profile["class_thresholds"].get(target) if model != "3d" else None,
        }
        if model == "3d":
            from app.core.perception import CONF_THRESHOLD
            info["detector_threshold"] = CONF_THRESHOLD
    return info


def _projection(scheduler, camera_id):
    if scheduler is None:
        return None
    snapshot = scheduler.snapshot(camera_id=camera_id)
    rows = snapshot["cameras"]
    if not rows:
        return None
    camera = rows[0]
    return {
        **{key: camera[key] for key in (
            "status", "active", "actual_fps", "target_fps", "preview_fps", "source_fps", "min_fps", "degraded",
            "latency_ms", "successes", "errors", "expired_frames", "replaced_frames",
        )},
        "last_success_at": _time(camera["last_success_at"]),
        **{key: snapshot[key] for key in (
            "active_cameras", "capacity_ready", "effective_total_fps", "retry_after_seconds",
        )},
    }


def _fresh(observed_at, now, seconds=FRAME_FRESH_SECONDS):
    return observed_at is not None and 0 <= now - observed_at <= seconds


def _findings(camera, raw, config, scheduler, websocket, persisted, now, *, historical):
    findings = []

    def add(stage, code, severity, message):
        findings.append(Finding(stage=stage, code=code, severity=severity, message=message))

    focus = raw.get("focus")
    stores = {"event_store": "告警", "traffic_stats": "基础交通统计", "congestion_sample": "拥堵采样"}
    for stage, record in persisted.items():
        if record["status"] == "unavailable":
            add(stage, "records_unavailable", "warning", f"暂时无法核对该时段的{stores[stage]}记录。")
        elif historical or focus == "storage" or (focus == "rules" and stage == "event_store"):
            count = record["count"]
            if count:
                latest = record["latest_at"].astimezone(SHANGHAI).strftime("%m-%d %H:%M:%S")
                add(stage, "records_present", "ok",
                    f"查询时段有 {count} 条{stores[stage]}记录，最近一条为北京时间 {latest}。")
            else:
                add(stage, "no_records", "info", f"选定时段没有{stores[stage]}入库记录。")
    if historical:
        add("capture", "historical_scope", "info", "历史排障以选定时段的持久化记录和仍保留的状态变化为依据。")
        return findings

    stages = raw.get("stages", {})
    capture, infer, preview, rules = (stages.get(key, {}) for key in ("capture", "inference", "preview", "rules"))
    capture_status = capture.get("status")
    capture_ok = capture_status == "reading" and _fresh(capture.get("last_ok_at"), now)
    inference_status = infer.get("status")
    inference_ok = inference_status == "ok" and _fresh(infer.get("captured_at"), now)
    target = config.get("target")
    if config.get("unavailable"):
        add("inference", "configuration_unavailable", "warning", "当前检测或规则配置暂时无法读取，运行状态仍可查看。")
    if camera.configured_status != "online":
        add("capture", "configured_inactive", "warning", "设备配置未启用在线取流。")
        if capture_ok:
            add("capture", "configuration_drift", "warning", "设备配置与当前进程的取流状态不一致。")
    elif camera.configured_model != camera.runtime_model and camera.runtime_model is not None:
        add("inference", "configuration_drift", "warning", "当前进程使用的推理模型与设备配置不同。")
    if capture_ok:
        add("capture", "capture_fresh", "ok", "正在接收新画面。")
    elif camera.configured_status == "online" or capture:
        capture_message = {
            "source_missing": "设备缺少视频源配置。",
            "open_failed": "当前进程打开视频源失败。",
            "opening": "当前进程正在打开视频源，尚未证实收到帧。",
            "waiting_source": "正在等待视频源返回有效画面。",
            "reconnecting": "取流中断，当前正在重新连接。",
            "reconnect_failed": "取流中断，重连尝试结束，当前没有新画面。",
            "ended": "视频源已经结束。",
            "rewinding": "文件视频正在回到开头，等待新帧。",
            "failed": "取帧或解码发生错误。",
            "reading": "最近取到的画面已超过新鲜度窗口。",
        }.get(capture_status, "当前服务进程尚无这台摄像头的取流观测。")
        add("capture", capture_status or "no_runtime", "problem", capture_message)

    if not camera.ai_enabled or inference_status == "ai_disabled":
        add("inference", "ai_disabled", "warning", "摄像头的 AI 推理开关处于关闭状态。")
    elif config.get("inference_class_count") == 0:
        add("inference", "no_classes", "warning", "该摄像头没有启用任何推理类别。")
    elif target and config["detector_class_profile_applies"] and not target["configured"]:
        add("inference", "class_not_configured", "warning", "当前类别配置中没有该目标类别。")
    elif target and config["detector_class_profile_applies"] and not target["inference"]:
        add("inference", "class_disabled", "warning", "目标类别已从当前推理配置中关闭。")
    elif capture_ok and not inference_ok:
        if inference_status == "ok":
            code = "inference_stale"
        else:
            # A newer scheduler outcome can be observed before the video worker
            # picks up that result. Use it only while the worker is warming up.
            code = inference_status or "warming"
            if code == "warming" and scheduler and scheduler["status"] in {"error", "timeout", "unavailable", "stale"}:
                code = scheduler["status"]
        add("inference", code, "warning" if code == "warming" else "problem", {
            "unavailable": "推理服务当前不可用。",
            "error": "最近一次推理返回错误。",
            "timeout": "最近一次推理超时。",
            "stale": "最近一次推理结果已过期。",
            "inference_stale": "最近成功推理的原始取帧时间已过期。",
            "warming": "正在等待适用于当前配置的首个有效推理结果。",
            "invalid_frame": "成功返回的推理帧无法解码。",
            "failed": "推理结果接收或跟踪处理失败。",
        }.get(code, "当前没有可用的新鲜推理结果。"))
    elif inference_ok:
        by_class = infer["detector_counts"]
        tracks = infer["tracked_counts"]
        subject = raw.get("target_class")
        detected = by_class.get(subject, 0) if subject else sum(by_class.values())
        tracked = tracks.get(subject, 0) if subject else sum(tracks.values())
        service = infer.get("service_counts")
        returned = (service.get(subject, 0) if subject else sum(service.values())) if service is not None else None
        weak = infer.get("tracking_only_counts", {})
        tracking_only = weak.get(subject, 0) if subject else sum(weak.values())
        if not detected:
            if returned:
                add("inference", "candidate_filtered", "warning", "推理服务返回过候选，应用侧类别或置信度筛选后未保留该范围的目标。")
            else:
                add("inference", "successful_empty", "info", "对应帧推理成功，当前输出中该范围的目标数为零。")
        elif not tracked:
            if tracking_only == detected:
                add("inference", "tracking_only", "warning", "候选只允许维持已有轨迹，同一帧没有保留为当前观测轨迹。")
            else:
                add("inference", "track_filtered", "warning", "推理返回目标，但同一帧没有保留为当前观测轨迹。")
        else:
            add("inference", "tracked", "ok", "对应帧已有检出和当前观测轨迹。")

    if scheduler and scheduler["active"] and scheduler["capacity_ready"] and scheduler["degraded"]:
        add("inference", "capacity_degraded", "warning", "当前调度分配低于这台摄像头的最低推理帧率配置。")
    if target and target["configured"] and not target["visible"]:
        add("preview", "overlay_hidden", "warning", "前端叠加配置隐藏了该类别。")
    if preview.get("status") == "failed":
        add("preview", "overlay_failed", "problem", "预览编码或叠加生成失败。")
    elif capture_ok and _fresh(preview.get("captured_at"), now):
        dispatch = websocket.get("dispatch", {})
        sent = websocket.get("sent", {})
        failed = websocket.get("send_failed", {})
        if not preview.get("handed_off"):
            add("preview", "websocket_handoff_failed", "problem", "预览没有交给 WebSocket 发送队列。")
        elif dispatch.get("subscribers") == 0 and _fresh(dispatch.get("at"), now):
            add("preview", "no_subscribers", "info", "服务端分发该帧时没有实时连接。")
        elif failed.get("at", 0) > sent.get("at", 0) and _fresh(failed.get("at"), now):
            add("preview", "websocket_send_failed", "warning", "至少一个实时连接近期发送失败。")
        elif _fresh(sent.get("captured_at"), now):
            add("preview", "websocket_sent", "ok", "服务端已向至少一个实时连接发送新帧。")
        else:
            add("preview", "websocket_unconfirmed", "info", "已交给发送队列，暂未观察到新帧发送完成。")
        if inference_ok and preview.get("status") == "ready" and preview.get("basis_frame_id") == infer.get("frame_id"):
            subject = raw.get("target_class")
            tracked = infer["tracked_counts"].get(subject, 0) if subject else sum(infer["tracked_counts"].values())
            overlays = preview.get("overlay_counts", {})
            visible = preview.get("visible_counts", {})
            box_count = overlays.get(subject, 0) if subject else sum(overlays.values())
            visible_count = visible.get(subject, 0) if subject else sum(visible.values())
            if tracked and not box_count:
                add("preview", "no_overlay_boxes", "warning", "最近预览帧基于该次跟踪生成，但没有保留对应叠加框。")
            elif box_count and not visible_count:
                add("preview", "all_boxes_hidden", "warning", "该范围的叠加框已生成，未通过浏览器应用的显示类别或阈值配置。")
            elif visible_count:
                add("preview", "overlay_available", "ok", "服务端预览数据包含当前显示配置可绘制的框。")
    elif capture_ok:
        add("preview", "preview_stale", "problem", "视频源正在取帧，当前没有生成带时间戳的新预览。")
    if camera.browser:
        if not camera.browser["enabled"]:
            add("preview", "local_overlay_disabled", "warning", "此浏览器上一次查看该画面时，本地画框开关处于关闭状态。")
        elif camera.browser["same_preview"]:
            subject = raw.get("target_class")
            drawn, expected = camera.browser["counts"], preview.get("visible_counts", {})
            rendered = drawn.get(subject, 0) if subject else sum(drawn.values())
            eligible = expected.get(subject, 0) if subject else sum(expected.values())
            if rendered < eligible:
                add("preview", "local_overlay_difference", "warning", "同一帧中，此浏览器报告绘制的框少于服务端按显示配置预期的数量。")

    if config.get("lane_regions") == 0:
        add("rules", "no_lane", "info", "未配置启用的车道区域，车辆统计和交通规则缺少分析范围。")
    elif config.get("analytics_class_count") == 0:
        add("rules", "no_analytics_classes", "info", "未配置参与交通统计和规则的类别。")
    elif target and target["configured"] and not target["analytics"]:
        add("rules", "class_excluded_from_analytics", "info", "目标类别可参与显示，但当前未纳入道路统计和规则。")
    if config.get("rules_enabled") is False:
        add("rules", "alerts_disabled", "info", "规则总开关关闭了告警生成。")
    if rules.get("status") in {"waiting_pre_roll", "failed"}:
        code = rules["status"]
        add("rules", code, "warning" if code == "waiting_pre_roll" else "problem",
            "正在等待事件录像的前置缓存。" if code == "waiting_pre_roll" else "规则或事件录像准备失败。")
    elif focus == "rules" and rules.get("status") == "evaluated" and _fresh(rules.get("captured_at"), now):
        add("rules", "rules_evaluated", "ok", f"最近有效帧完成规则计算，产生 {rules.get('events', 0)} 条告警。")

    capture_changes = [item["status"] for item in raw.get("transitions", ()) if item["stage"] == "capture"]
    if capture_changes and capture_changes[-1] == "reading" and any(
            change in {"failed", "reconnecting", "waiting_source"} for change in capture_changes[:-1]):
        add("capture", "capture_recovered", "ok", "保留的状态变化中记录了取流中断或等待，随后已恢复取帧。")

    for stage in ("event_store", "traffic_stats", "congestion_sample"):
        observation = stages.get(stage, {})
        if observation.get("status") == "write_failed":
            add(stage, "write_failed", "problem", "该环节最近一次写入数据库失败。")
        elif stage == "congestion_sample" and observation.get("status") in {"no_fresh_observation", "demo_mode"}:
            code = observation["status"]
            add(stage, code, "info", "模拟模式跳过真实拥堵采样。" if code == "demo_mode"
                else "最近一次统计写入时没有满足时效的拥堵观测。")
        elif stage == "traffic_stats" and inference_ok and now - raw["started_at"] > 2 * STATS_INTERVAL_SECONDS:
            last = observation.get("last_ok_at")
            if not _fresh(last, now, 2 * STATS_INTERVAL_SECONDS):
                add(stage, "no_recent_runtime_write", "warning", "当前流已有新鲜推理，尚未观测到近两个周期的交通统计写入。")
    priorities = {
        "capture": ("capture", "preview"), "detection": ("inference", "preview", "capture"),
        "display": ("preview", "inference", "capture"), "rules": ("rules", "event_store", "inference"),
        "storage": ("traffic_stats", "congestion_sample", "event_store", "rules"),
    }.get(focus, ())
    by_severity = {"problem": 0, "warning": 1, "ok": 2, "info": 3}
    return sorted(findings, key=lambda finding: (
        by_severity[finding.severity],
        priorities.index(finding.stage) if finding.stage in priorities else len(priorities),
    ))


def _timed_fields(data, keys):
    return {key: _time(value) if key in keys else value for key, value in data.items()}


def _stage_evidence(data, target):
    result = _timed_fields(data, {"at", "since", "last_ok_at", "captured_at"})
    for key, counts in data.items():
        if key.endswith("_counts") and isinstance(counts, dict):
            top = sorted(counts, key=lambda name: (-counts[name], name))[:6]
            result[key] = {name: counts[name] for name in top}
            if target is not None and target in counts:
                result[key][target] = counts[target]
            result[f"{key}_total"] = sum(counts.values())
    return result


def _browser_evidence(frames, camera, preview, now):
    for frame in frames:
        if (frame.device_id == camera.id and frame.generation == camera.generation
                and _fresh(frame.observed_at, now, 300) and _fresh(frame.captured_at, now, 300)):
            return {
                "view": frame.view, "frame_id": frame.frame_id, "captured_at": _time(frame.captured_at),
                "observed_at": _time(frame.observed_at), "counts": frame.counts, "enabled": frame.enabled,
                "same_preview": (frame.frame_id == preview.get("frame_id")
                                 and frame.captured_at == preview.get("captured_at")),
            }
    return None


def diagnose_pipeline(db, request, stream_manager, ws_manager, *, allow_visual=True, browser_frames=(), now=None):
    fixed_now = now
    now = datetime.now(SHANGHAI) if now is None else _business_time(now)
    historical = request.start is not None
    start = _business_time(request.start) if historical else now - timedelta(minutes=request.recent_minutes)
    end = _business_time(request.end) if historical else now
    if not timedelta(0) < end - start <= timedelta(days=7) or end > now:
        raise AgentError("invalid_diagnostic_window", "排障时段须已发生，最长 7 天。", 422)
    target = request.target_class.lower() if request.target_class else None
    rows, total = _select_cameras(db, request.devices)
    stored = _persisted(db, [row.id for row in rows], start, end) if request.include_records else {}
    cameras = []
    jpeg = visual = None
    visual_status = "not_requested" if request.visual == "none" else "unavailable" if allow_visual else "limit"
    for row in rows:
        runtime = stream_manager.get_diagnostics(row.id)
        raw = runtime.snapshot(
            end.timestamp(), end.timestamp() - start.timestamp() if request.include_timeline or historical else 0,
            visual=request.visual if allow_visual else "none",
        ) if runtime else {}
        if historical and raw.get("started_at", now.timestamp()) > end.timestamp():
            raw = {}
        camera = CameraDiagnostic(
            id=row.id, name=row.name, configured_status=(row.status or "unknown").strip().lower(),
            configured_model=row.model_type or "2d", ai_enabled=row.ai_enabled is not False,
            runtime_model=raw.get("model"), source=raw.get("source"),
            generation=raw.get("generation"), observed_since=_time(raw.get("started_at")),
            timeline_start=_time(raw.get("history_from")), omitted_transitions=raw.get("omitted_transitions", 0),
            timeline=[Transition(**dict(item, at=_time(item["at"]))) for item in raw.get("transitions", ())],
            findings=[], persisted=stored.get(row.id, {}),
        )
        websocket = {}
        if not historical:
            try:
                camera.configuration = _configuration(row.id, target, camera.runtime_model or camera.configured_model)
            except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError):
                camera.configuration = {"unavailable": True}
            camera.stages = {key: _stage_evidence(value, target)
                             for key, value in raw.get("stages", {}).items()}
            if runtime:
                websocket = ws_manager.preview_receipt(row.id, runtime.generation)
                camera.websocket = {key: _timed_fields(value, {"at", "captured_at"})
                                    for key, value in websocket.items()}
                camera.scheduler = _projection(runtime.scheduler, row.id)
            if raw.get("frame") is not None:
                stage = "inference" if request.visual == "matched" else "preview"
                source = raw["stages"].get(stage, {})
                frame = raw["frame"]
                observed_now = (now if fixed_now is not None else datetime.now(SHANGHAI)).timestamp()
                if (source.get("frame_id") == frame.frame_id and source.get("captured_at") == frame.captured_at
                        and (stage != "inference" or source["status"] == "ok") and _fresh(frame.captured_at, observed_now)):
                    visual = FrameReference(device_id=row.id, generation=frame.generation, frame_id=frame.frame_id,
                                            captured_at=_time(frame.captured_at), kind=request.visual)
                    jpeg, visual_status = frame.jpeg, "attached"
        raw["target_class"] = target
        raw["focus"] = request.focus
        observed_now = (now if fixed_now is not None else datetime.now(SHANGHAI)).timestamp()
        if not historical:
            camera.browser = _browser_evidence(browser_frames, camera, raw.get("stages", {}).get("preview", {}),
                                               observed_now)
        camera.findings = _findings(camera, raw, camera.configuration, camera.scheduler, websocket,
                                    camera.persisted, observed_now, historical=historical)
        cameras.append(camera)
    return DiagnosticResult(DiagnosticReport(
        checked_at=now if fixed_now is not None else datetime.now(SHANGHAI),
        start=start, end=end, historical=historical, focus=request.focus, target_class=target,
        camera_count=total, omitted_cameras=max(0, total - len(rows)), cameras=cameras,
        visual_status=visual_status, visual=visual,
    ), jpeg)


def summarize_diagnostic(report):
    if not report.cameras:
        return "排障查询没有找到摄像头。"
    lines = []
    for camera in report.cameras:
        summary = "；".join(finding.message for finding in camera.findings[:3])
        lines.append(f"{camera.name}（{camera.id}）{summary}")
    if report.historical:
        lines.insert(0, f"历史排障范围 {report.start:%m-%d %H:%M} 至 {report.end:%m-%d %H:%M}（北京时间）")
    return "\n".join(lines)
