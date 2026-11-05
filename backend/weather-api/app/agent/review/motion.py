"""Bounded target geometry tied to the exact frames supplied for review."""
import math

from app.core.camera_rules import point_in_polygon
from app.core.evidence_tracking import normalized_box


def target_position(entry):
    """Do not turn a missing, clipped or trigger-only hint into a trajectory."""
    if not isinstance(entry, dict) or entry.get("state") not in {"observed", "tracked"}:
        return None
    box = normalized_box(entry.get("bbox"))
    if not box or min(box) <= .001 or max(box) >= .999:
        return None
    return ((box[0] + box[2]) / 2, box[3])


def position_caption(entry):
    box = normalized_box(entry.get("bbox")) if isinstance(entry, dict) else None
    if not box:
        return "未提供黄色框定位（不等于车辆不可见）"
    point = target_position(entry)
    if point is None:
        return "黄色框仅作定位，单帧提示或画面边缘裁切，不纳入轨迹测量"
    return f"黄色框底边中心=({point[0]:.6f},{point[1]:.6f})，定位来源={entry['state']}"


def motion_context(frames, target_frames, number, image_size, rules=None):
    """Summarize recorded boxes, never manufacture visual findings or a verdict.

    Segments stop at unlocalized/clipped frames (including unsampled gaps),
    non-monotonic time, and lane membership changes. Only sent frames become
    points. Comparisons use pixel aspect ratio, before the caption is added.
    """
    rules = rules or {}
    lanes = rules.get("lanes", [])
    spans, current, previous = [], [], None
    localized, clipped = 0, 0
    for frame in frames:
        entry = target_frames.get(frame.sourceFrameIndex, {})
        box = normalized_box(entry.get("bbox"))
        localized += bool(box)
        point = target_position(entry)
        if box and point is None:
            clipped += 1
        if point is None:
            if current:
                spans.append(current)
            current, previous = [], None
            continue
        membership = tuple(lane["label"] for lane in lanes if point_in_polygon(point, lane["polygon"]))
        if previous is not None:
            contiguous = (frame.sourceFrameIndex > previous.sourceFrameIndex
                          and frame.timestampSeconds > previous.timestampSeconds
                          and frame.sourceFrameIndex - previous.sourceFrameIndex <= 30
                          and all(target_position(target_frames.get(index)) is not None
                                  for index in range(previous.sourceFrameIndex + 1, frame.sourceFrameIndex)))
            if not contiguous or membership != current[-1][1]["lanes"]:
                spans.append(current)
                current = []
        record = {"frame": f"附件{number}-帧{frame.index:04d}", "seconds": frame.timestampSeconds,
                  "bottom_center": [round(value, 6) for value in point],
                  "state": entry["state"], "lanes": membership}
        current.append((point, record))
        previous = frame
    if current:
        spans.append(current)
    selected = sorted(sorted(enumerate(spans), key=lambda pair: -len(pair[1]))[:4])
    summaries = []
    width, height = image_size
    for _, span in selected:
        indices = sorted({round(index * (len(span) - 1) / 4) for index in range(5)})
        summary = {"point_count": len(span), "points": [span[index][1] for index in indices]}
        if len(span) >= 2:
            dx, dy = (span[-1][0][axis] - span[0][0][axis] for axis in (0, 1))
            summary["net_displacement"] = {"x": round(dx, 6), "y": round(dy, 6)}
            comparisons = []
            for direction in rules.get("legal_directions", []):
                if direction["lane"] not in span[0][1]["lanes"]:
                    continue
                ax = direction["end"]["x"] - direction["start"]["x"]
                ay = direction["end"]["y"] - direction["start"]["y"]
                norm = math.hypot(dx * width, dy * height) * math.hypot(ax * width, ay * height)
                if not norm:
                    continue
                cosine = max(-1., min(1., ((dx * width) * (ax * width) + (dy * height) * (ay * height)) / norm))
                comparisons.append({"rule": direction["label"], "lane": direction["lane"],
                                    "net_angle_degrees": round(math.degrees(math.acos(cosine)), 2)})
            summary["configured_direction_comparisons"] = comparisons
        summaries.append(summary)
    return {"basis": "recorded_detector_tracking_not_independent_visual_evidence",
            "coordinate_system": "normalized_top_left_xy", "anchor": "bbox_bottom_center",
            "sampled_frames": len(frames), "localized_frames": localized,
            "unlocalized_frames": len(frames) - localized, "excluded_measurement_frames": clipped,
            "segments": summaries, "omitted_segments": len(spans) - len(summaries)}


def motion_note(context):
    """A short user-visible account of the same geometry given to the model."""
    segments = [s for s in context["segments"] if len(s["points"]) >= 2]
    text = "轨迹辅助数据来自原检测跟踪，非独立证据；缺框或裁切处不连线。"
    if segments:
        span = max(segments, key=lambda segment: segment["point_count"])
        start, end = span["points"][0], span["points"][-1]
        text += f"最长测量段{start['seconds']:.3f}～{end['seconds']:.3f}秒，底边中心{start['bottom_center']}→{end['bottom_center']}。"
        for comparison in span.get("configured_direction_comparisons", [])[:4]:
            text += f"与配置{comparison['rule']}净位移夹角{comparison['net_angle_degrees']:.2f}度。"
    else:
        text += "没有可测量的连续目标轨迹。"
    return text
