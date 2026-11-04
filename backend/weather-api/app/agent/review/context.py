"""Whitelisted spatial context and a visual reference, never executable data."""
import hashlib
import io
import json
import math

from PIL import Image, ImageDraw, ImageFont

from app.core.camera_rules import normalise_camera_rules
from app.core.evidence_context import THRESHOLD_FIELDS
from app.core.evidence_tracking import normalized_box


def mark_target(image, box):
    """Neutral visual pointer on a derived image; never mutate the source."""
    image = image.copy()
    box = normalized_box(box)
    if not box:
        return image
    width, height = image.size
    x1, y1, x2, y2 = [round(n * (width - 1 if i % 2 == 0 else height - 1)) for i, n in enumerate(box)]
    draw = ImageDraw.Draw(image)
    draw.rectangle((x1, y1, x2, y2), outline="#ffd666", width=2)
    return image


def project_rules(snapshot, device_id, *, source):
    if not isinstance(snapshot, dict):
        return None
    raw = snapshot.get("rules", snapshot)
    if not isinstance(raw, dict):
        return None
    rules = normalise_camera_rules(device_id, raw)
    lanes, boundaries, directions = [], [], []
    lane_ids = {}
    for item in rules["regions"]:
        if item["enabled"]:
            label = f"L{len(lanes) + 1}"
            lane_ids[item["id"]] = label
            lanes.append({"label": label, "polygon": item["points"]})
    for item in rules["lines"]:
        if not item["enabled"]:
            continue
        if item["type"] == "solid_boundary":
            boundaries.append({"label": f"S{len(boundaries) + 1}", "points": item["points"]})
        elif item.get("lane_id") in lane_ids:
            start, end = item["points"][:2]
            dx, dy = end["x"] - start["x"], end["y"] - start["y"]
            horizontal = "右" if dx > .000001 else "左" if dx < -.000001 else ""
            vertical = "下" if dy > .000001 else "上" if dy < -.000001 else ""
            directions.append({"label": f"D{len(directions) + 1}", "lane": lane_ids[item["lane_id"]],
                "start": start, "end": end, "delta": {"x": round(dx, 6), "y": round(dy, 6)},
                "image_direction": horizontal + vertical + "方" if horizontal or vertical else "起终点重合，方向无效",
                "meaning": "合法行驶方向从起点S(start)指向箭头终点E(end)"})
    raw_thresholds = snapshot.get("thresholds", {})
    raw_thresholds = raw_thresholds if isinstance(raw_thresholds, dict) else {}
    thresholds = {key: float(raw_thresholds[key]) for key in THRESHOLD_FIELDS
                  if type(raw_thresholds.get(key)) in (int, float) and math.isfinite(raw_thresholds[key])}
    if len(lanes) > 20 or len(boundaries) > 40:
        from app.llm.errors import AgentError
        raise AgentError("rules_too_large", "该摄像头规则过多，请缩小复核范围。", 422)
    if any(len(lane["polygon"]) > 32 for lane in lanes):
        from app.llm.errors import AgentError
        raise AgentError("rules_too_large", "车道区域顶点过多，请简化区域后再复核。", 422)
    content = {"source": source, "coordinate_system": "normalized_top_left_xy",
               "coordinate_axes": {"x": "向右增大", "y": "向下增大"},
               "traffic_scene": rules["traffic_scene"], "updated_at": str(rules["updated_at"] or "")[:64],
               "lanes": lanes, "solid_boundaries": boundaries, "legal_directions": directions,
               "thresholds": thresholds, "anchor": "vehicle_bbox_bottom_center"}
    # Recompute the binding from data; never trust a client-supplied ID string.
    content["snapshot_id"] = hashlib.sha256(json.dumps(
        {key: value for key, value in snapshot.items() if key != "snapshot_id"}, sort_keys=True).encode()).hexdigest()
    return content


def reference_image(jpeg, context, target_hint=None):
    image = Image.open(io.BytesIO(jpeg)).convert("RGB")
    draw = ImageDraw.Draw(image)
    width, height = image.size
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", max(14, width // 55))
    except OSError:
        font = ImageFont.load_default()
    point = lambda p: (round(p["x"] * (width - 1)), round(p["y"] * (height - 1)))
    for lane in context["lanes"]:
        points = [point(p) for p in lane["polygon"]]
        draw.line(points + points[:1], fill="#40a9ff", width=2)
        draw.text(points[0], lane["label"], fill="#40a9ff", font=font, stroke_width=1, stroke_fill="black")
    for line in context["solid_boundaries"]:
        points = [point(p) for p in line["points"]]
        draw.line(points, fill="#ff735e", width=3)
        draw.text(points[0], line["label"], fill="#ff735e", font=font, stroke_width=1, stroke_fill="black")
    for direction in context["legal_directions"]:
        start, end = point(direction["start"]), point(direction["end"])
        draw.line([start, end], fill="#64ed99", width=3)
        angle = math.atan2(end[1] - start[1], end[0] - start[0])
        head = min(max(14, width // 50), math.dist(start, end) * .4)
        tails = [(end[0] - head * math.cos(angle + offset), end[1] - head * math.sin(angle + offset)) for offset in (-.5, .5)]
        draw.polygon([end, *tails], fill="#64ed99")
        draw.ellipse((start[0]-3, start[1]-3, start[0]+3, start[1]+3), fill="#64ed99")
        label = direction.get("label", direction["lane"])
        draw.text((start[0]+6, start[1]+3), label + " S", fill="#64ed99", font=font, stroke_width=1, stroke_fill="black")
        draw.text((end[0]+6, end[1]-18), label + " E", fill="#64ed99", font=font, stroke_width=1, stroke_fill="black")
    if target_hint:
        box = target_hint["bboxNormalized"]
        draw.rectangle((box[0] * width, box[1] * height, box[2] * width, box[3] * height), outline="#ffd666", width=2)
    draw.text((8, height - 25), "RULE REFERENCE - not independent evidence", fill="white", font=font, stroke_width=1, stroke_fill="black")
    output = io.BytesIO()
    image.save(output, "JPEG", quality=90)
    return output.getvalue()
