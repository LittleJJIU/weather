"""Associate event target observations with independent offline tracking IDs."""
import math
from statistics import median


def box_iou(first, second):
    overlap = max(0.,
                  min(first[2], second[2]) - max(first[0], second[0])) * max(
                      0.,
                      min(first[3], second[3]) - max(first[1], second[1]))
    area = (first[2] - first[0]) * (first[3] - first[1])
    area += (second[2] - second[0]) * (second[3] - second[1])
    return overlap / max(area - overlap, 1e-9)


def match_target(guidance, tracks, vehicles, frame_size):
    result = {
        "status": "unavailable",
        "vehicle_ids": [],
        "source_track_id": None,
        "note": "缺少可靠的目标定位，保留全景重建结果。"
    }
    if guidance.get("mode") == "scene":
        return {**result, "status": "scene", "note": "该事件按全景展示，不指定单车目标。"}
    boxes = {
        row["frameIndex"]: row["bbox"]
        for row in guidance.get("frames", [])
        if row.get("state") in {"observed", "tracked"} and row.get("bbox")
    }
    if len(boxes) < 3:
        return result
    width, height = frame_size
    candidates = []
    for track in tracks:
        overlaps, indices = [], []
        for sample in track["samples"]:
            index = sample["frame_index"]
            if index not in boxes:
                continue
            raw = sample.get("detector_bbox_xyxy", sample.get("tracker_bbox_xyxy"))
            if not raw or len(raw) != 4 or not all(math.isfinite(value) for value in raw):
                continue
            box = [value / (width if i % 2 == 0 else height) for i, value in enumerate(raw)]
            overlaps.append(box_iou(box, boxes[index]))
            indices.append(index)
        supported = [value for value in overlaps if value >= .25]
        if len(supported) < 3 or len(supported) / max(1, len(overlaps)) < .5:
            continue
        score = median(overlaps)
        if score >= .35:
            candidates.append({
                "track_id": str(track["track_id"]),
                "score": score,
                "matched_frames": len(supported),
                "frame_indices": indices
            })
    candidates.sort(key=lambda row: (-row["score"], row["track_id"]))
    if not candidates:
        return result
    if len(candidates) > 1 and candidates[0]["score"] - candidates[1]["score"] < .12:
        return {**result, "status": "ambiguous", "note": "多个重建目标与事件定位相近，暂不自动高亮。"}
    winner = candidates[0]
    matched = [
        str(vehicle["track_id"]) for vehicle in vehicles if winner["track_id"] in
        {str(value)
         for value in vehicle.get("source_track_ids", [vehicle["track_id"]])} and any(
             vehicle["states"][i] is not None for i in winner["frame_indices"])
    ]
    if len(matched) != 1:
        return {
            **result, "status": "not_reconstructed",
            "source_track_id": winner["track_id"],
            "note": "已关联二维目标，但未获得唯一可用的三维轨迹，保留全景结果。"
        }
    return {
        "status": "matched",
        "vehicle_ids": matched,
        "source_track_id": winner["track_id"],
        "matched_frames": winner["matched_frames"],
        "median_box_iou": winner["score"],
        "note": "金色轮廓与EVENT标签表示事件目标，目标关联不等于确认违规。"
    }
