import math

class SimpleTracker:
    """
    轻量级多目标跟踪器。
    - 使用 IoU + 中心距离联合匹配
    - 速度仅做平滑，不在匹配前施加预测（避免漂移）
    - 丢失的轨迹保留原位置（不做速度外推），超过 max_lost 帧后删除
    """
    def __init__(self, max_lost=5):
        self.next_id = 1
        self.tracks = {}  # id -> {bbox, center, velocity, lost, class, score, ...}
        self.max_lost = max_lost

    def reset(self):
        """Drop all active tracks, for example when AI is switched off."""
        self.next_id = 1
        self.tracks.clear()

    def update(self, detections):
        # ── 1. 解析检测结果 ──────────────────────────────────────────────────
        parsed = []
        for d in detections:
            if isinstance(d, dict):
                box = d["box"]
                parsed.append({
                    "bbox": box,
                    "center": ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2),
                    "score": d.get("score", 0.0),
                    "label": d.get("label", "unknown"),
                    "bbox_3d": d.get("bbox_3d"),
                    "class_id": d.get("class_id"),
                    "alpha": d.get("alpha"),
                    "segmentation": d.get("segmentation"),
                })
            else:
                box = d[0:4]
                parsed.append({
                    "bbox": box,
                    "center": ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2),
                    "score": d[4] if len(d) > 4 else 0.0,
                    "label": d[5] if len(d) > 5 else "unknown",
                    "bbox_3d": None, "class_id": None, "alpha": None,
                    "segmentation": None,
                })

        # ── 2. 标记所有旧轨迹为 "本帧未匹配" ──────────────────────────────────
        for tid in self.tracks:
            self.tracks[tid]["_matched"] = False

        # ── 3. 匹配：IoU 优先，中心距离兜底 ───────────────────────────────────
        matches = []  # (track_id, det_idx)

        if len(parsed) > 0 and len(self.tracks) > 0:
            # 3a. 计算所有候选配对的距离
            candidates = []
            for tid, t in self.tracks.items():
                tx, ty = t["center"]
                for didx, det in enumerate(parsed):
                    dx, dy = det["center"]
                    dist = math.hypot(tx - dx, ty - dy)
                    if dist < 150:  # 最大匹配距离（像素）
                        # 也计算 IoU
                        iou = self._iou(t["bbox"], det["bbox"])
                        # 优先 IoU（越大越好），距离辅助（越小越好）
                        score = iou * 1000 - dist
                        candidates.append((score, tid, didx))

            candidates.sort(key=lambda x: x[0], reverse=True)

            used_tids = set()
            used_dids = set()
            for score, tid, didx in candidates:
                if tid not in used_tids and didx not in used_dids:
                    matches.append((tid, didx))
                    used_tids.add(tid)
                    used_dids.add(didx)

        # ── 4. 更新已匹配的轨迹 ──────────────────────────────────────────────
        detected_objects = []

        for tid, didx in matches:
            det = parsed[didx]
            t = self.tracks[tid]
            bbox = det["bbox"]
            new_cx, new_cy = det["center"]

            old_cx, old_cy = t["center"]

            # 速度平滑（EMA，仅用于统计/显示，不用于预测）
            inst_vx = new_cx - old_cx
            inst_vy = new_cy - old_cy
            alpha = 0.6
            vx = inst_vx * alpha + t["velocity"][0] * (1 - alpha)
            vy = inst_vy * alpha + t["velocity"][1] * (1 - alpha)

            t["bbox"] = bbox
            t["center"] = (new_cx, new_cy)
            t["velocity"] = (vx, vy)
            t["lost"] = 0
            t["class"] = det["label"]
            t["score"] = det["score"]
            t["class_id"] = det["class_id"]
            t["segmentation"] = det["segmentation"]
            t["_matched"] = True
            if det["bbox_3d"] is not None:
                t["bbox_3d"] = det["bbox_3d"]
                t["class_id"] = det["class_id"]
                t["alpha"] = det["alpha"]

            out = {
                "track_id": tid,
                "bbox": bbox,
                "class": det["label"],
                "conf": det["score"],
            }
            if det["class_id"] is not None:
                out["class_id"] = det["class_id"]
            if det["segmentation"] is not None:
                out["segmentation"] = det["segmentation"]
            if det["bbox_3d"] is not None:
                out["bbox_3d"] = det["bbox_3d"]
                out["class_id"] = det["class_id"]
                out["alpha"] = det["alpha"]
                b3d = det["bbox_3d"]
                out["depth"] = b3d.get("z") if isinstance(b3d, dict) else None
            detected_objects.append(out)

        # ── 5. 为新检测创建轨迹 ──────────────────────────────────────────────
        used_dids = {didx for _, didx in matches}
        for didx, det in enumerate(parsed):
            if didx in used_dids:
                continue
            tid = self.next_id
            self.next_id += 1
            self.tracks[tid] = {
                "bbox": det["bbox"],
                "center": det["center"],
                "velocity": (0.0, 0.0),
                "lost": 0,
                "class": det["label"],
                "score": det["score"],
                "class_id": det["class_id"],
                "segmentation": det["segmentation"],
                "_matched": True,
            }
            if det["bbox_3d"] is not None:
                self.tracks[tid]["bbox_3d"] = det["bbox_3d"]
                self.tracks[tid]["class_id"] = det["class_id"]
                self.tracks[tid]["alpha"] = det["alpha"]

            out = {
                "track_id": tid,
                "bbox": det["bbox"],
                "class": det["label"],
                "conf": det["score"],
            }
            if det["class_id"] is not None:
                out["class_id"] = det["class_id"]
            if det["segmentation"] is not None:
                out["segmentation"] = det["segmentation"]
            if det["bbox_3d"] is not None:
                out["bbox_3d"] = det["bbox_3d"]
                out["class_id"] = det["class_id"]
                out["alpha"] = det["alpha"]
                b3d = det["bbox_3d"]
                out["depth"] = b3d.get("z") if isinstance(b3d, dict) else None
            detected_objects.append(out)

        # ── 6. 处理未匹配的轨迹（保持原位，不漂移）──────────────────────────
        to_delete = []
        for tid, t in self.tracks.items():
            if t["_matched"]:
                continue
            t["lost"] += 1
            if t["lost"] > self.max_lost:
                to_delete.append(tid)
            else:
                # 返回原位（不做速度外推）
                out = {
                    "track_id": tid,
                    "bbox": [int(x) for x in t["bbox"]],
                    "class": t.get("class", "unknown"),
                    "conf": t.get("score", 0.0),
                }
                if t.get("class_id") is not None:
                    out["class_id"] = t["class_id"]
                if t.get("segmentation") is not None:
                    out["segmentation"] = t["segmentation"]
                if "bbox_3d" in t:
                    out["bbox_3d"] = t["bbox_3d"]
                    out["class_id"] = t.get("class_id")
                    out["alpha"] = t.get("alpha")
                    b3d = t["bbox_3d"]
                    out["depth"] = b3d.get("z") if isinstance(b3d, dict) else None
                detected_objects.append(out)

        for tid in to_delete:
            del self.tracks[tid]

        # 清理内部标记
        for tid in self.tracks:
            self.tracks[tid].pop("_matched", None)

        return detected_objects

    @staticmethod
    def _iou(boxA, boxB):
        """计算两个边界框的 IoU"""
        xA = max(boxA[0], boxB[0])
        yA = max(boxA[1], boxB[1])
        xB = min(boxA[2], boxB[2])
        yB = min(boxA[3], boxB[3])
        interW = max(0, xB - xA)
        interH = max(0, yB - yA)
        interArea = interW * interH
        if interArea == 0:
            return 0.0
        areaA = (boxA[2] - boxA[0]) * (boxA[3] - boxA[1])
        areaB = (boxB[2] - boxB[0]) * (boxB[3] - boxB[1])
        return interArea / (areaA + areaB - interArea)
