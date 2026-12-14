"""Check proposed reads and returned observations against the active task."""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from app.llm.errors import AgentError


CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)(?!\d)")
DATE = re.compile(r"(?<!\d)(20\d\d)[年/-](\d{1,2})[月/-](\d{1,2})(?!\d)")
ZONE = ZoneInfo("Asia/Shanghai")


def conflict(reason):
    raise AgentError("task_scope_conflict", reason + " 请按已确认条件修正参数，条件有变时先更新任务，无法确定时向用户澄清。", 422)


def _instant(value):
    if not isinstance(value, str):
        conflict("缺少明确的历史查询起止时间。")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        conflict("起止时间格式无效。")
    return stamp.astimezone(ZONE) if stamp.tzinfo else stamp.replace(tzinfo=ZONE)


def _interval(window):
    return _instant(window.get("start")), _instant(window.get("end"))


def _check_time(window, anchors, quotes):
    if anchors:
        if _interval(window) not in {_interval(item["value"]) for item in anchors}:
            conflict("查询时段与保留的历史时段不同。")
    elif quotes:
        # Only compare explicit dates and unambiguous 24-hour endpoints.
        # Resolving relative phrases remains a semantic planning decision.
        text = " ".join(quotes)
        dates = DATE.findall(text)
        clocks = CLOCK.findall(text)
        if dates or len(clocks) == 2:
            start, end = _interval(window)
            if dates and (start.year, start.month, start.day) != tuple(map(int, dates[0])):
                conflict("查询日期与用户指定的日期不同。")
            if len(dates) == 2 and (end.year, end.month, end.day) != tuple(map(int, dates[1])):
                conflict("结束日期与用户指定的日期不同。")
            if len(clocks) == 2 and not re.search("下午|晚上|傍晚|中午", text):
                if [(t.hour, t.minute) for t in (start, end)] != [tuple(map(int, c)) for c in clocks]:
                    conflict("起止时刻与用户指定的时刻不同。")


def _key(value):
    return value.strip()


def _devices(requested, anchors, quotes, resolve):
    if not (anchors or quotes):
        return
    if not requested:
        conflict("已指定设备，不能扩大到全部设备。")
    devices = [d for anchor in anchors for d in anchor["value"]]
    known = {_key(d["id"]) for d in devices}
    for identifier in requested:
        if not isinstance(identifier, str):
            conflict("设备编号无效。")
        if known and _key(identifier) in known:
            continue
        if not known and any(_key(identifier) == _key(q) for q in quotes):
            continue
        if resolve:
            expected = known or {_key(resolve(q)) for q in quotes}
            if _key(resolve(identifier)) in expected:
                continue
        elif any(_key(identifier) == _key(d.get("name", "")) for d in devices):
            continue
        conflict("设备与当前任务不一致。")


def validate_read(state, anchors, name, args, resolve=None):
    if not isinstance(args, dict):
        return
    if name not in {"get_traffic_situation", "diagnose_traffic_pipeline", "get_traffic_summary",
                    "get_traffic_events", "list_traffic_reconstructions"}:
        return
    fields = {key: [item["quote"] for item in values] for key, values in state.get("fields", {}).items()}
    if name == "get_traffic_situation":
        primary = args.get("primary") or {}
        comparison = args.get("comparison")
        if comparison is not None and "comparison" in state.get("cleared", []):
            conflict("已经取消对照，请只查询主时段。")
        if not isinstance(primary, dict):
            return
        requested = [primary.get("deviceId")]
        if isinstance(comparison, dict):
            saved = anchors.get("comparison", [])
            if saved:
                candidates = [item["value"] for item in saved if _interval(item["value"]) == _interval(comparison)]
                if not candidates:
                    conflict("对照时段与保留的对照组不同。")
                _devices([comparison.get("deviceId")], [{"value": [v["device"] for v in candidates]}], [], resolve)
            elif fields.get("comparison"):
                _check_time(comparison, [], fields["comparison"])
    elif name == "diagnose_traffic_pipeline":
        primary = args
        requested = args.get("devices", [])
        if not isinstance(requested, list) or len(requested) > 4:
            return
        targets = {item["value"] for item in anchors.get("target", [])}
        if targets and str(args.get("target_class", "")).lower() not in targets:
            conflict("检测类别与保留的目标不同。")
    else:
        primary = {}
        requested = [args["device_id"]] if args.get("device_id") else []
        if name in {"get_traffic_events", "list_traffic_reconstructions"}:
            bound_id = state.get("event", {}).get("id")
            event_ids = {item["value"] for item in anchors.get("events", [])}
            if bound_id:
                event_ids = {bound_id}
            if not event_ids:
                event_ids = {int(n) for text in fields.get("events", [])
                             for n in re.findall(r"(?<!\d)[1-9]\d{0,9}(?!\d)", text)}
            if event_ids and (type(args.get("event_id")) is not int or args["event_id"] not in event_ids):
                conflict("查询事件编号与当前任务不同。")
    device_anchors = anchors.get("devices", [])
    time_anchors = anchors.get("time", [])
    if len(time_anchors) > 1 and len(device_anchors) > 1:
        # Keep each prior device paired with its own absolute interval.
        matched = {item["receipt_id"] for item in time_anchors
                   if item.get("receipt_id") and _interval(item["value"]) == _interval(primary)}
        if matched:
            paired = [item for item in device_anchors if item.get("receipt_id") in matched]
            if paired:
                device_anchors = paired
    _devices(requested, device_anchors, fields.get("devices", []), resolve)
    _check_time(primary, anchors.get("time", []), fields.get("time", []))


def validate_observation(name, args, result, resolve=None):
    """Never let an unexpected result become an authenticated task anchor."""
    def matches(identifier, device):
        if identifier == device.get("id"):
            return True
        return resolve(identifier) == device["id"] if resolve else identifier == device.get("name")

    if name == "get_traffic_situation":
        for key in ("primary", "comparison"):
            query, observed = args.get(key), result.get(key)
            if not query and not observed and key == "comparison":
                continue
            if (not query or not observed or not matches(query.get("deviceId"), observed["device"])
                    or _interval(query) != _interval(observed)):
                conflict("态势结果与实际提交的设备或起止时间不同。")
    elif name == "diagnose_traffic_pipeline":
        devices = args.get("devices")
        cameras = result["cameras"]
        if devices and (not all(any(matches(d, c) for c in cameras) for d in devices)
                        or not all(any(matches(d, c) for d in devices) for c in cameras)):
            conflict("诊断返回的设备与请求不同。")
        if (args.get("target_class") or "").lower() != (result.get("target_class") or "").lower():
            conflict("排障返回的目标类别与请求不同。")
        if bool(args.get("start")) != result["historical"] or (result["historical"] and _interval(args) != _interval(result)):
            conflict("排障返回的时间范围与请求不同。")
    elif name == "list_traffic_reconstructions":
        status = args.get("status", "completed")
        for item in result["items"]:
            if args.get("event_id") and item["event_id"] != args["event_id"]:
                conflict("重建记录与查询的事件编号不同。")
            if status != "all" and item["status"] != status:
                conflict("重建记录与查询的状态不同。")
    elif name == "get_traffic_events":
        if args.get("event_id") and any(item["id"] != int(args["event_id"]) for item in result["items"]):
            conflict("查询返回了其他事件。")
        if args.get("device_id") and any(item["device_id"] != args["device_id"] for item in result["items"]):
            conflict("告警列表包含其他设备。")
