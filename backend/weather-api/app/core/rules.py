import time
import math
import numpy as np
from typing import List, Dict, Tuple
from sqlalchemy.orm import Session
from app.core.database import SessionLocal
from app.core.camera_rules import (
    containing_lanes,
    enabled_shapes,
    get_camera_rules,
    lane_by_id,
    lane_direction_for_id,
    point_in_polygon,
)
from app.core.event_types import (
    CONGESTION_WARNING,
    ILLEGAL_LANE_CHANGE,
    ILLEGAL_PARKING,
    SPEEDING,
    TRAFFIC_STATE_EVENT_TITLES,
    VIOLATION_EVENT_TITLES,
    WRONG_WAY,
    empty_violation_counts,
)
from app.models.models import Event
from datetime import datetime
from app.core.congestion import CongestionMonitor, DEFAULT_CONGESTION_SETTINGS

# Global anomaly detection configuration (shared across all AnomalyDetector instances)
anomaly_config = {
    "enabled": True,
    "popup_notify": True,
    "detect_speeding": True,
    "detect_wrong_way": False,
    "detect_lane_change": False,
    "detect_parking": True,
    "detect_congestion": True,
    "speed_limit_kmh": 80.0,
    "parking_limit": 30.0,
    **DEFAULT_CONGESTION_SETTINGS,
    "trigger_cooldown": 5.0,
    "event_clip_pre_seconds": 5.0,
    "event_clip_post_seconds": 5.0,
}

class AnomalyDetector:
    """
    Stateful Rule Engine for traffic anomaly detection.
    """
    def __init__(self, device_id: str = "unknown"):
        # Configuration
        self.device_id = device_id
        # Volatile real-time values are camera-scoped.  The daily flow key is
        # intentionally global, but speed/congestion/alert state must not be
        # overwritten by whichever camera happens to publish last.
        self.redis_stats_prefix = f"stats:camera:{device_id}"
        self.lane_vector = (0, -1) # Default: Upward movement is legal (North)

        # ── 2D 像素换算（逆行/拥堵等不需要3D的场景仍然使用）──
        self.pixels_to_kmh = 0.15

        # ── 3D 真实世界阈值（超速/停车/跟车使用，单位：米/km/h）──
        self.speed_limit_kmh   = 80.0    # 限速 80 km/h
        self.parking_limit     = 30.0    # 停车超过 30 秒判定违停
        self.parking_dist_m    = 0.5     # 3D 静止锚点允许的定位抖动（米）
        self.stationary_confirm_seconds = 2.0
        self.parking_gap_reset_seconds = 3.0
        self.congestion_monitor = CongestionMonitor()
        self.congestion_metrics = {"occupancy": 0.0, "slow_ratio": 0.0, "score": 0.0}
        
        # State: { track_id: { 'history': [(t, x, y)], 'class': str, 'first_seen': t,
        #                       'hist_3d': [(t, x_m, z_m)] } }
        self.tracks = {} 
        self.last_cleanup = time.time()
        
        # Debounce: { track_id+event_type: last_trigger_time }
        self.cooldowns = {}
        # A continuously true rule is one incident, regardless of how long it
        # remains true. Values are the most recent timestamps at which the
        # condition was observed true.
        self.active_violations = {}
        self.trigger_cooldown = 5.0
        self.current_vehicle_count = 0
        self.current_stopped_count = 0
        self.current_stopped_ratio = 0.0
        self.analytics_configured = bool(
            enabled_shapes(get_camera_rules(self.device_id), "regions", "lane")
        )
        self.traffic_state = "畅通" if self.analytics_configured else "未配置区域"
        self.recent_flow_crossings = []

        # Violation counters
        self.stats_counters = empty_violation_counts()
        self.traffic_state_counters = {
            TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING]: 0,
        }

    def deactivate(self):
        """Clear transient tracking/stat state when this camera's AI is off."""
        self.tracks.clear()
        self.cooldowns.clear()
        self.active_violations.clear()
        self.congestion_monitor.reset()
        self.congestion_metrics = {"occupancy": 0.0, "slow_ratio": 0.0, "score": 0.0}
        self.current_vehicle_count = 0
        self.current_stopped_count = 0
        self.current_stopped_ratio = 0.0
        self.traffic_state = "畅通" if self.analytics_configured else "未配置区域"
        if not hasattr(self, 'total_flow_accumulator'):
            self.total_flow_accumulator = 0
        self.total_flow_accumulator += len(getattr(self, 'window_seen_ids', set()))
        self.window_seen_ids = set()
        self.window_speeds = []
        self.window_start_time = time.time()
        self.recent_flow_crossings = []

        from app.core.database import redis_client
        if redis_client:
            try:
                redis_client.delete(
                    f"{self.redis_stats_prefix}:speeds:recent",
                    f"{self.redis_stats_prefix}:congestion",
                    f"{self.redis_stats_prefix}:alerts",
                )
                redis_client.zrem("stats:cameras:active", str(self.device_id))
            except Exception as exc:
                print(f"Redis Stats Cleanup Error: {exc}")

    def update(
        self,
        detections: List[Dict],
        timestamp: float,
        frame_size: Tuple[int, int] = (640, 360),
    ) -> List[Event]:
        """
        Process a list of detections for a single frame.
        detections item: { 'track_id': int, 'bbox': [x1, y1, x2, y2], 'class': str }
        """
        from app.core.detection_settings import get_detection_profile
        analytics_classes = {
            name.lower() for name in get_detection_profile(self.device_id)["analytics_classes"]
        }
        detections = [
            detection for detection in detections
            if str(detection.get(
                "class", detection.get("class_name", detection.get("label", ""))
            )).strip().lower() in analytics_classes
        ]
        spatial_rules = get_camera_rules(self.device_id)
        lanes = enabled_shapes(spatial_rules, "regions", "lane")
        was_analytics_configured = self.analytics_configured
        self.analytics_configured = bool(lanes)
        if not self.analytics_configured:
            # Detection rendering remains available, but a camera without an
            # explicitly configured lane ROI must not contribute violations,
            # flow, parking, congestion, or other traffic analytics.
            if was_analytics_configured or self.tracks:
                self.deactivate()
            self.current_vehicle_count = 0
            self.current_stopped_count = 0
            self.current_stopped_ratio = 0.0
            self.traffic_state = "未配置区域"
            return []

        frame_width, frame_height = frame_size
        detections = [
            detection for detection in detections
            if self._detection_in_regions(
                detection, lanes, frame_width, frame_height
            )
        ]

        # The master switch disables event creation, not tracking/statistics.
        rules_enabled = anomaly_config.get("enabled", True)

        # Sync thresholds from global config
        self.speed_limit_kmh = anomaly_config.get("speed_limit_kmh", 80.0)
        self.parking_limit = anomaly_config.get("parking_limit", 30.0)
        self.trigger_cooldown = anomaly_config.get("trigger_cooldown", 5.0)

        triggered_events = []
        current_ids = set()
        lane_transitions = {}
        new_flow_ids = set()
        
        # 1. Update State
        # 1. Update State (First Pass)
        for det in detections:
            tid = det['track_id']
            cls = det['class']
            bbox = det['bbox']
            cx = (bbox[0] + bbox[2]) / 2
            cy = (bbox[1] + bbox[3]) / 2
            frame_width, frame_height = frame_size
            norm_point = (
                cx / max(float(frame_width), 1.0),
                float(bbox[3]) / max(float(frame_height), 1.0),
            )
            
            if tid not in self.tracks:
                self.tracks[tid] = {
                    'history': [],
                    'hist_3d': [],      # [(t, x_m, z_m)] 真实世界坐标历史
                    'class': cls,
                    'first_seen': timestamp,
                    'observations': 0,
                    'anchor_history': [],
                    'parking_stationary_since': None,
                    'parking_reported': False,
                    'is_stationary': False,
                }
            
            self.tracks[tid]['history'].append((timestamp, cx, cy))
            self.tracks[tid]['bbox'] = bbox
            self.tracks[tid]['norm_point'] = norm_point
            self.tracks[tid]['observations'] += 1
            self.tracks[tid]['anchor_history'].append((timestamp, *norm_point))

            # 若有3D信息则同步记录真实世界坐标
            b3d = det.get('bbox_3d')
            if b3d and isinstance(b3d, dict):
                self.tracks[tid]['bbox_3d'] = b3d
                self.tracks[tid]['hist_3d'].append((timestamp, b3d['x'], b3d['z']))
                # 只保留最近5秒
                self.tracks[tid]['hist_3d'] = [
                    p for p in self.tracks[tid]['hist_3d'] if timestamp - p[0] < 5.0
                ]
            
            # Keep history short (last 5 seconds)
            self.tracks[tid]['history'] = [p for p in self.tracks[tid]['history'] if timestamp - p[0] < 5.0]
            self.tracks[tid]['anchor_history'] = [
                p for p in self.tracks[tid]['anchor_history']
                if timestamp - p[0] < 5.0
            ]

            transition = self._update_lane_assignment(tid, spatial_rules)
            if transition is not None:
                lane_transitions[tid] = transition
            if self._update_flow_state(tid, spatial_rules, frame_size, timestamp):
                new_flow_ids.add(tid)
            
            current_ids.add(tid)

        self.current_vehicle_count = len(current_ids)

        # Parking uses a per-track continuous-stationary state. Track age is
        # deliberately not used: any confirmed movement or tracking gap resets
        # the timer, so a vehicle must remain still for the full configured
        # parking duration before it can generate an event.
        for tid in current_ids:
            self._update_stationary_state(
                tid, timestamp, use_3d=bool(self.tracks[tid].get('hist_3d'))
            )
        self.current_stopped_count = sum(
            1 for tid in current_ids if self.tracks[tid].get('is_stationary')
        )
        self.current_stopped_ratio = (
            self.current_stopped_count / len(current_ids) if current_ids else 0.0
        )
        self.congestion_metrics = self.congestion_monitor.update(
            self.tracks, current_ids, lanes, frame_size, timestamp, anomaly_config,
            scene=spatial_rules.get("traffic_scene", "road"),
        )
        self.traffic_state = self.congestion_metrics["traffic_state"]

        # 2. Calculate Scene Stats
        avg_sys_speed = np.mean([self._calculate_speed(tid) * self.pixels_to_kmh for tid in current_ids]) if current_ids else 0
        current_stats = {
            "vehicle_count": len(current_ids),
            "avg_speed": int(avg_sys_speed),
            "stopped_count": self.current_stopped_count,
            "stopped_ratio": round(self.current_stopped_ratio, 3),
            "traffic_state": self.traffic_state,
            "congestion": self.congestion_metrics.copy(),
        }

        # 3. Rule Checks (Second Pass)
        for tid in current_ids:
            # --- Per-Vehicle Checks ---
            
            # A. 超速：优先用3D真实速度，无3D则回退到像素换算
            has_3d = bool(self.tracks[tid].get('hist_3d'))
            if has_3d:
                kmh_speed = self._calculate_speed_3d(tid)
            else:
                px_speed = self._calculate_speed(tid)
                kmh_speed = px_speed * self.pixels_to_kmh
            
            # Get Current BBox
            curr_bbox = self.tracks[tid].get('bbox', [])

            # A. 超速
            if rules_enabled and anomaly_config.get("detect_speeding", True) and kmh_speed > self.speed_limit_kmh:
                speed_src = "3D测速" if has_3d else "像素估算"
                evt = self._trigger(tid, "danger", VIOLATION_EVENT_TITLES[SPEEDING],
                                  f"车速 {int(kmh_speed)} km/h（限速 {int(self.speed_limit_kmh)}，{speed_src}）",
                                  timestamp, bbox=curr_bbox, stats=current_stats,
                                  event_code=SPEEDING)
                if evt:
                    triggered_events.append(evt)
                    self.stats_counters[VIOLATION_EVENT_TITLES[SPEEDING]] += 1

            # B. 逆行
            if rules_enabled and anomaly_config.get("detect_wrong_way", False) and self._check_wrong_way(
                tid, spatial_rules, frame_size
            ):
                evt = self._trigger(
                    tid, "danger", VIOLATION_EVENT_TITLES[WRONG_WAY],
                    "车辆行驶方向与车道方向相反", timestamp,
                    bbox=curr_bbox, stats=current_stats, event_code=WRONG_WAY,
                )
                if evt:
                    triggered_events.append(evt)
                    self.stats_counters[VIOLATION_EVENT_TITLES[WRONG_WAY]] += 1

            # C. 违规变道：稳定切换车道且轨迹穿越已配置实线。
            if (
                rules_enabled
                and anomaly_config.get("detect_lane_change", False)
                and tid in lane_transitions
                and self._crossed_solid_boundary(tid, spatial_rules)
            ):
                previous_lane, current_lane = lane_transitions[tid]
                evt = self._trigger(
                    tid, "warning", VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE],
                    f"车辆从 {previous_lane} 变更至 {current_lane} 并跨越实线",
                    timestamp, bbox=curr_bbox, stats=current_stats,
                    event_code=ILLEGAL_LANE_CHANGE,
                )
                if evt:
                    triggered_events.append(evt)
                    self.stats_counters[
                        VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE]
                    ] += 1

            # D. 违规停车：配置车道后，所有车道均默认为禁停区域。
            if (
                rules_enabled
                and anomaly_config.get("detect_parking", True)
            ):
                if self._parking_event_due(tid, timestamp):
                    evt = self._trigger(tid, "warning", VIOLATION_EVENT_TITLES[ILLEGAL_PARKING],
                                        f"车辆长时间停滞（超过 {self.parking_limit} 秒）",
                                        timestamp, bbox=curr_bbox, stats=current_stats,
                                        event_code=ILLEGAL_PARKING)
                    if evt:
                        self.tracks[tid]['parking_reported'] = True
                        triggered_events.append(evt)
                        self.stats_counters[VIOLATION_EVENT_TITLES[ILLEGAL_PARKING]] += 1

        # 2. Global Checks

        # E. 拥堵
        if (
            rules_enabled
            and anomaly_config.get("detect_congestion", True)
            and self.traffic_state == "拥堵"
        ):
            congestion_title = TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING]
            evt = self._trigger(
                "sys", "warning", congestion_title,
                f"车道画面占用率 {self.congestion_metrics['occupancy']:.0%}，低速车辆占比 "
                f"{self.congestion_metrics['slow_ratio']:.0%}，持续至少 "
                f"{self.congestion_metrics['confirm_seconds']:g} 秒",
                timestamp, stats=current_stats,
                event_code=CONGESTION_WARNING,
            )
            if evt:
                triggered_events.append(evt)
                self.traffic_state_counters[congestion_title] += 1

        self._expire_inactive_violations(timestamp)

        if time.time() - self.last_cleanup > 10:
            # Cleanup must tolerate the same short observation gaps as the
            # tracker. A one-frame miss on the cleanup tick must not erase
            # the ID's parking/direction/flow history.
            self.tracks = {k: v for k, v in self.tracks.items() if k in current_ids or (
                v.get('history') and 0 <= timestamp-v['history'][-1][0] <= self.parking_gap_reset_seconds
            )}
            self.last_cleanup = time.time()
            
        # 5. Update Aggregation Window
        self._update_stats(
            current_ids, detections, timestamp, new_flow_ids=new_flow_ids
        )

        # NOTE: We return events here but DO NOT save them yet. 
        # streamer.py will attach snapshots and then save.
            
        return triggered_events

    def _calculate_speed(self, tid) -> float:
        hist = self.tracks[tid]['history']
        if len(hist) < 2: return 0.0
        
        # Take last 1 second avg
        p1 = hist[0]
        p2 = hist[-1]
        dt = p2[0] - p1[0]
        if dt < 0.1: return 0.0
        
        dist = math.sqrt((p2[1]-p1[1])**2 + (p2[2]-p1[2])**2)
        return dist / dt

    def _calculate_speed_3d(self, tid) -> float:
        """
        用3D真实世界坐标计算速度（km/h）。
        使用 hist_3d: [(t, x_m, z_m)]，x/z 均为相机坐标系下米制距离。
        """
        hist = self.tracks[tid].get('hist_3d', [])
        if len(hist) < 2:
            return 0.0
        p1, p2 = hist[0], hist[-1]
        dt = p2[0] - p1[0]
        if dt < 0.1:
            return 0.0
        # 水平面实际移动距离（米）
        dx = p2[1] - p1[1]
        dz = p2[2] - p1[2]
        dist_m = math.sqrt(dx * dx + dz * dz)
        speed_ms = dist_m / dt          # 米/秒
        return speed_ms * 3.6           # 转 km/h

    def _update_stationary_state(self, tid, now, use_3d=False) -> bool:
        """Update continuous stationary state for one tracked vehicle.

        A stable anchor absorbs normal detector jitter. Crossing the movement
        threshold, changing coordinate source, or losing the track for too
        long starts a new stationary interval.
        """
        track = self.tracks[tid]
        last_seen = track.get('parking_last_seen')
        if (
            last_seen is not None
            and now - last_seen > self.parking_gap_reset_seconds
        ):
            self._reset_parking_state(track)
        track['parking_last_seen'] = now

        if use_3d and track.get('hist_3d'):
            _, px, py = track['hist_3d'][-1]
            source = '3d'
            movement_threshold = self.parking_dist_m
        else:
            bbox = track.get('bbox') or []
            if len(bbox) != 4:
                self._reset_parking_state(track)
                return False
            px = (float(bbox[0]) + float(bbox[2])) / 2.0
            py = float(bbox[3])
            bbox_height = abs(float(bbox[3]) - float(bbox[1]))
            # Scale with the vehicle box while keeping a conservative jitter
            # allowance across near/far perspective positions.
            movement_threshold = max(4.0, min(18.0, bbox_height * 0.08))
            source = '2d'

        anchor = track.get('parking_anchor')
        if anchor is None or anchor[0] != source:
            track['parking_anchor'] = (source, now, px, py)
            track['parking_stationary_since'] = None
            track['parking_reported'] = False
            track['is_stationary'] = False
            return False

        _, anchor_time, anchor_x, anchor_y = anchor
        displacement = math.hypot(px - anchor_x, py - anchor_y)
        if displacement > movement_threshold:
            track['parking_anchor'] = (source, now, px, py)
            track['parking_stationary_since'] = None
            track['parking_reported'] = False
            track['is_stationary'] = False
            return False

        if now - anchor_time < self.stationary_confirm_seconds:
            track['is_stationary'] = False
            return False

        if track.get('parking_stationary_since') is None:
            track['parking_stationary_since'] = anchor_time
        track['is_stationary'] = True
        return True

    @staticmethod
    def _reset_parking_state(track):
        track.pop('parking_anchor', None)
        track['parking_stationary_since'] = None
        track['parking_reported'] = False
        track['is_stationary'] = False

    def _parking_event_due(self, tid, now) -> bool:
        track = self.tracks[tid]
        stationary_since = track.get('parking_stationary_since')
        return bool(
            track.get('is_stationary')
            and stationary_since is not None
            and now - stationary_since >= self.parking_limit
            and not track.get('parking_reported', False)
        )

    @staticmethod
    def _detection_in_regions(detection, regions, frame_width, frame_height) -> bool:
        bbox = detection.get("bbox", detection.get("box"))
        if bbox is None or len(bbox) != 4:
            return False
        # The bottom-center point represents where the vehicle touches the
        # road and is much more stable near adjacent perspective lanes.
        point = (
            ((float(bbox[0]) + float(bbox[2])) / 2.0) / max(float(frame_width), 1.0),
            float(bbox[3]) / max(float(frame_height), 1.0),
        )
        return any(point_in_polygon(point, region["points"]) for region in regions)

    def _select_lane(self, tid, spatial_rules):
        track = self.tracks[tid]
        candidates = containing_lanes(
            spatial_rules, track.get("norm_point", (-1.0, -1.0))
        )
        if not candidates:
            return None
        stable_lane_id = track.get("stable_lane_id")
        for lane in candidates:
            if lane["id"] == stable_lane_id:
                return lane
        if len(candidates) == 1:
            return candidates[0]

        history = track.get("anchor_history", [])
        if len(history) < 2:
            return candidates[0]
        movement = (
            history[-1][1] - history[0][1],
            history[-1][2] - history[0][2],
        )
        movement_mag = math.hypot(*movement)
        if movement_mag < 1e-6:
            return candidates[0]

        def direction_score(lane):
            direction = lane_direction_for_id(spatial_rules, lane["id"])
            if direction is None:
                return -2.0
            direction_mag = math.hypot(*direction)
            if direction_mag < 1e-6:
                return -2.0
            return (
                movement[0] * direction[0] + movement[1] * direction[1]
            ) / (movement_mag * direction_mag)

        return max(candidates, key=direction_score)

    def _update_lane_assignment(self, tid, spatial_rules):
        """Stabilise lane changes so boundary jitter does not create events."""
        track = self.tracks[tid]
        selected = self._select_lane(tid, spatial_rules)
        selected_id = selected["id"] if selected else None
        stable_id = track.get("stable_lane_id")

        if selected_id is None:
            track["lane_candidate_id"] = None
            track["lane_candidate_frames"] = 0
            return None
        if selected_id == stable_id:
            track["lane_candidate_id"] = None
            track["lane_candidate_frames"] = 0
            return None

        if track.get("lane_candidate_id") == selected_id:
            track["lane_candidate_frames"] = track.get("lane_candidate_frames", 0) + 1
        else:
            track["lane_candidate_id"] = selected_id
            track["lane_candidate_frames"] = 1

        if track["lane_candidate_frames"] < 3:
            return None

        track["stable_lane_id"] = selected_id
        track["lane_candidate_id"] = None
        track["lane_candidate_frames"] = 0
        if stable_id is None:
            return None
        previous_lane = lane_by_id(spatial_rules, stable_id)
        current_lane = lane_by_id(spatial_rules, selected_id)
        return (
            previous_lane.get("name", stable_id) if previous_lane else stable_id,
            current_lane.get("name", selected_id) if current_lane else selected_id,
        )

    def _update_flow_state(self, tid, spatial_rules, frame_size, timestamp) -> bool:
        """Count a stable track once when it crosses its lane's hidden gate."""
        track = self.tracks[tid]
        if track.get("flow_counted") or track.get("observations", 0) < 3:
            return False

        lane_id = track.get("stable_lane_id")
        lane = lane_by_id(spatial_rules, lane_id)
        direction = lane_direction_for_id(spatial_rules, lane_id)
        if lane is None or direction is None:
            return False

        width, height = (max(float(value), 1.0) for value in frame_size)
        dx, dy = direction[0] * width, direction[1] * height
        direction_mag = math.hypot(dx, dy)
        if direction_mag < 1e-6:
            return False
        ux, uy = dx / direction_mag, dy / direction_mag

        lane_projections = [
            float(point["x"]) * width * ux + float(point["y"]) * height * uy
            for point in lane["points"]
        ]
        lower, upper = min(lane_projections), max(lane_projections)
        if upper - lower < 2.0:
            return False
        gate = lower + (upper - lower) * 0.55
        margin = max(2.0, (upper - lower) * 0.015)

        def side(point):
            projection = point[0] * width * ux + point[1] * height * uy
            if projection < gate - margin:
                return -1
            if projection > gate + margin:
                return 1
            return 0

        gate_key = f"count_gate_side:{lane_id}"
        previous_side = track.get(gate_key)
        if previous_side is None:
            for item in track.get("anchor_history", []):
                candidate_side = side((item[1], item[2]))
                if candidate_side:
                    previous_side = candidate_side
                    track[gate_key] = candidate_side
                    break

        current_point = track.get("norm_point")
        current_side = side(current_point) if current_point else 0
        if not current_side:
            return False
        if previous_side is None:
            track[gate_key] = current_side
            return False
        if current_side == previous_side:
            track[gate_key] = current_side
            return False

        track[gate_key] = current_side
        track["flow_counted"] = True
        if self._is_duplicate_crossing(timestamp, current_point, (ux, uy)):
            return False
        self.recent_flow_crossings.append((timestamp, current_point, (ux, uy)))
        return True

    def _is_duplicate_crossing(self, timestamp, point, direction) -> bool:
        # Conservative suppression for an ID split at the gate. The short
        # interval avoids merging normally spaced vehicles.
        self.recent_flow_crossings = [
            item for item in self.recent_flow_crossings
            if timestamp - item[0] <= 0.5
        ]
        for seen_at, seen_point, seen_direction in self.recent_flow_crossings:
            distance = math.hypot(
                point[0] - seen_point[0], point[1] - seen_point[1]
            )
            alignment = (
                direction[0] * seen_direction[0]
                + direction[1] * seen_direction[1]
            )
            if timestamp - seen_at <= 0.5 and distance <= 0.02 and alignment >= 0.8:
                return True
        return False

    @staticmethod
    def _segments_intersect(a, b, c, d) -> bool:
        def orientation(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

        o1 = orientation(a, b, c)
        o2 = orientation(a, b, d)
        o3 = orientation(c, d, a)
        o4 = orientation(c, d, b)
        epsilon = 1e-9
        return (
            ((o1 > epsilon and o2 < -epsilon) or (o1 < -epsilon and o2 > epsilon))
            and ((o3 > epsilon and o4 < -epsilon) or (o3 < -epsilon and o4 > epsilon))
        )

    def _crossed_solid_boundary(self, tid, spatial_rules) -> bool:
        history = self.tracks[tid].get("anchor_history", [])[-6:]
        if len(history) < 2:
            return False
        movement_segments = [
            ((start[1], start[2]), (end[1], end[2]))
            for start, end in zip(history, history[1:])
        ]
        for boundary in enabled_shapes(spatial_rules, "lines", "solid_boundary"):
            start, end = boundary["points"][:2]
            boundary_segment = (
                (float(start["x"]), float(start["y"])),
                (float(end["x"]), float(end["y"])),
            )
            if any(
                self._segments_intersect(
                    movement_start, movement_end, *boundary_segment
                )
                for movement_start, movement_end in movement_segments
            ):
                return True
        return False

    def _check_wrong_way(self, tid, spatial_rules=None, frame_size=(640, 360)) -> bool:
        hist = self.tracks[tid]['history']
        if len(hist) < 5: return False # Need stable trajectory
        
        # Vector from start to end
        dx = hist[-1][1] - hist[0][1]
        dy = hist[-1][2] - hist[0][2]
        
        # Dot product with lane vector
        # If dot product is negative (cos > 90deg), it's opposing
        # Normalize
        mag = math.sqrt(dx*dx + dy*dy)
        if mag < 10: return False # Not moving enough
        
        lane_regions = enabled_shapes(spatial_rules or {}, "regions", "lane")
        configured_direction = lane_direction_for_id(
            spatial_rules or {}, self.tracks[tid].get("stable_lane_id")
        )
        if configured_direction is not None:
            width, height = frame_size
            legal_vector = (
                configured_direction[0] * max(float(width), 1.0),
                configured_direction[1] * max(float(height), 1.0),
            )
            legal_mag = math.hypot(*legal_vector)
            if legal_mag < 1e-6:
                return False
            lane_vector = (
                legal_vector[0] / legal_mag,
                legal_vector[1] / legal_mag,
            )
        elif lane_regions:
            # Once lanes are configured, never fall back to one global
            # direction outside an explicitly directed lane.
            return False
        else:
            lane_vector = self.lane_vector

        dot = (dx * lane_vector[0]) + (dy * lane_vector[1])
        return dot < -0.5 * mag # Significant opposing component

    def _trigger(
        self, key, type, title, desc, ts, bbox=None, stats=None,
        event_code=None,
    ) -> Event:
        incident_key = (str(key), str(event_code or title))
        if incident_key in self.active_violations:
            # Refresh while the rule remains continuously true, but never
            # create another DB event or evidence clip for the same incident.
            self.active_violations[incident_key]["last_true"] = ts
            if bbox:
                self.active_violations[incident_key]["bbox"] = list(bbox)
            return None

        # ByteTrack can occasionally assign a replacement ID after a brief
        # detection loss. Transfer a nearby active incident to the new ID
        # instead of generating a second event/video for the same vehicle.
        incident_code = incident_key[1]
        if bbox:
            for active_key, state in list(self.active_violations.items()):
                if active_key[1] != incident_code:
                    continue
                if ts - state["last_true"] >= 3.0:
                    continue
                if not self._boxes_are_spatially_continuous(state.get("bbox"), bbox):
                    continue
                self.active_violations.pop(active_key, None)
                self.active_violations[incident_key] = {
                    "last_true": ts,
                    "bbox": list(bbox),
                }
                return None

        k = f"{key}_{title}"
        if k in self.cooldowns and ts - self.cooldowns[k] < self.trigger_cooldown:
            return None
            
        self.cooldowns[k] = ts
        self.active_violations[incident_key] = {
            "last_true": ts,
            "bbox": list(bbox) if bbox else None,
        }
        
        meta = {"trigger_val": key}
        if event_code:
            meta["event_code"] = event_code
        if bbox: meta["bbox"] = bbox
        if stats: meta["stats"] = stats

        return Event(
            device_id=self.device_id,
            type=type,
            title=title,
            description=desc,
            timestamp=datetime.fromtimestamp(ts),
            meta_data=meta,
            snapshot_path=None,
            video_path=None,
        )

    def _expire_inactive_violations(self, timestamp: float) -> None:
        """Re-arm a rule only after its condition has stayed false."""
        # Track continuity must not grow to hours when alert cooldown does.
        rearm_seconds = 2.0
        self.active_violations = {
            key: state
            for key, state in self.active_violations.items()
            if timestamp - state["last_true"] < rearm_seconds
        }

    @staticmethod
    def _boxes_are_spatially_continuous(previous, current) -> bool:
        if not previous or not current or len(previous) != 4 or len(current) != 4:
            return False
        ax1, ay1, ax2, ay2 = (float(value) for value in previous)
        bx1, by1, bx2, by2 = (float(value) for value in current)
        intersection_width = max(0.0, min(ax2, bx2) - max(ax1, bx1))
        intersection_height = max(0.0, min(ay2, by2) - max(ay1, by1))
        intersection = intersection_width * intersection_height
        area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
        area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
        union = area_a + area_b - intersection
        if union > 0 and intersection / union >= 0.15:
            return True

        center_distance = math.hypot(
            ((ax1 + ax2) - (bx1 + bx2)) / 2.0,
            ((ay1 + ay2) - (by1 + by2)) / 2.0,
        )
        scale = max(math.hypot(ax2 - ax1, ay2 - ay1), math.hypot(bx2 - bx1, by2 - by1))
        return scale > 0 and center_distance <= scale * 1.5

    # ---------------------------------------------------------
    # Persistence
    # ---------------------------------------------------------
    def save_events(self, events: List[Event]) -> bool:
        """
        Persist events to DB & publish to Redis.
        """
        if not events:
            return True

        # 1. DB Save
        db: Session = SessionLocal()
        committed = False
        try:
            for e in events:
                db.add(e)
            db.commit()
            committed = True
            for e in events:
                db.refresh(e)
        except Exception as err:
            print(f"[AnomalyDetector] DB Write Error: {err}")
            db.rollback()
        finally:
            db.close()

        # 2. Publish to Redis
        from app.core.database import redis_client
        import json
        
        if redis_client:
            try:
                for e in events:
                    # Convert to dict for JSON serialization
                    # Ensure keys match Java Entity (camelCase mapping handled by Java or manual)
                    # Java Entity: deviceId, type, title, description, timestamp, snapshotPath, metaData
                    
                    # Construct payload
                    # Note: e.timestamp is a datetime object
                    timestamp_iso = e.timestamp.isoformat() if e.timestamp else datetime.now().isoformat()
                    
                    payload = {
                        "deviceId": e.device_id,
                        "type": e.type,
                        "title": e.title,
                        "description": e.description,
                        "timestamp": timestamp_iso, # Java Jackson handles ISO chars
                        "snapshotPath": e.snapshot_path,
                        "videoPath": e.video_path,
                        "metaData": e.meta_data,
                        
                        # Legacy fields for Frontend (if still using Redis List directly)
                        "id": getattr(e, 'id', None),
                        "time": e.timestamp.strftime("%H:%M:%S") if e.timestamp else "",
                        "tag": "Alert"
                    }
                    
                    # 1. Publish to Java Channel
                    redis_client.publish("meta:events:detected", json.dumps(payload))
                    # print(f"Published Event to Redis: {e.title}")
                    
                    # 2. Maintain Legacy Dashboard List (Optional, for now)
                    # Frontend might consume this for "Recent Events" ticker
                    redis_client.lpush("dashboard:recent_events", json.dumps(payload))
                
                # Keep Legacy List Clean
                redis_client.ltrim("dashboard:recent_events", 0, 49)
                
            except Exception as r_err:
                print(f"Redis Write Error: {r_err}")
        return committed

    # --- Aggregation & Persistence ---
    
    def _update_stats(
        self, current_ids, detections, timestamp, new_flow_ids=None
    ):
        """
        Called every frame. Updates Redis (Real-time) and Local Accumulators (for DB batch).
        """
        from app.core.database import redis_client
        
        # 1. Unique Count (Per Minute Window - Local)
        if not hasattr(self, 'window_seen_ids'): self.window_seen_ids = set()
        if not hasattr(self, 'window_speeds'): self.window_speeds = []
        if not hasattr(self, 'window_start_time'): self.window_start_time = timestamp
        
        new_flow_ids = set(new_flow_ids or ())

        # Count only confirmed flow events. A class-label change cannot add a
        # vehicle because the event is keyed exclusively by its stable track.
        flow_speeds = {}
        for tid in new_flow_ids:
            self.window_seen_ids.add(tid)
            if tid in self.tracks:
                speed = self._calculate_speed(tid) * self.pixels_to_kmh
                if speed > 1:
                    flow_speeds[tid] = speed
                    self.window_speeds.append(speed)

        # 2. Real-Time Redis Updates
        if redis_client:
            # print("DEBUG: Redis is connected, attempting update...")
            try:
                # Track currently publishing cameras without sharing their
                # mutable metric values. Stale members are pruned when the
                # global view is read.
                redis_client.zadd(
                    "stats:cameras:active", {str(self.device_id): timestamp}
                )

                # A. Today's flow. Keep both the camera-scoped count used by
                # dashboard drill-down and the existing system total used by
                # the historical flow endpoint.
                today_str = datetime.now().strftime("%Y-%m-%d")
                for tid in new_flow_ids:
                    redis_client.incr(
                        f"{self.redis_stats_prefix}:flow:{today_str}"
                    )
                    redis_client.incr(f"stats:flow:{today_str}")

                    spd = flow_speeds.get(tid, 0)
                    if spd > 1:
                        speed_key = f"{self.redis_stats_prefix}:speeds:recent"
                        redis_client.lpush(speed_key, spd)
                        redis_client.ltrim(speed_key, 0, 99)
                        redis_client.expire(speed_key, 120)

                # B. Congestion & Alerts (Set current state). Congestion now
                # Use the same lane-based metric as the local dashboard.
                cong_level = self.congestion_metrics["score"]
                redis_client.set(
                    f"{self.redis_stats_prefix}:congestion",
                    f"{cong_level:.1f}",
                    ex=30,
                )
                
                # Active Alerts Count
                active_alerts = len(self.active_violations)
                redis_client.set(
                    f"{self.redis_stats_prefix}:alerts",
                    active_alerts,
                    ex=30,
                )

            except Exception as e:
                print(f"Redis Stats Error: {e}")
        
        # 3. Check Window Expiry (Periodic DB Write)
        if timestamp - self.window_start_time >= 60.0:
            # Update Local Accumulator (Fallback for no Redis)
            if not hasattr(self, 'total_flow_accumulator'):
                self.total_flow_accumulator = 0
            self.total_flow_accumulator += len(self.window_seen_ids)
            
            # Reset Window
            self.window_seen_ids = set()
            self.window_speeds = []
            self.window_start_time = timestamp
            
    def get_global_stats(self) -> Dict:
        """
        Return real-time stats. Uses Redis if available, otherwise falls back to local memory.
        """
        from app.core.database import redis_client

        if not self.analytics_configured:
            return {
                "current_count": 0,
                "violations": empty_violation_counts(),
                "traffic_states": {
                    TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING]: 0,
                },
                "today_flow": 0,
                "avg_speed": 0,
                "congestion": 0,
                "active_alerts": 0,
                "stopped_count": 0,
                "stopped_ratio": 0.0,
                "traffic_state": "未配置区域",
                "analytics_configured": False,
            }
        
        # 1. Local Memory Calculation (Fallback)
        # Calculate speed from the current 1-minute window
        w_speeds = getattr(self, 'window_speeds', [])
        local_avg_speed = sum(w_speeds) / len(w_speeds) if w_speeds else 0
        
        # Calculate flow (Current Window + Historical Session Accumulator)
        # Note: Without Redis, 'today_flow' resets on restart.
        current_window_flow = len(getattr(self, 'window_seen_ids', set()))
        # We need a total accumulator. If it doesn't exist, init it.
        if not hasattr(self, 'total_flow_accumulator'):
             self.total_flow_accumulator = 0
             
        # For display, we use the session accumulator + current window
        # In _update_stats, we should increment total_flow_accumulator when window flushes.
        # But for now, let's just use what we have.
        local_flow = self.total_flow_accumulator + current_window_flow
        
        local_cong = self.congestion_metrics["score"]
        local_alerts = len(self.active_violations)
        
        # Initialize final variables
        flow = local_flow
        speed = local_avg_speed
        cong = local_cong
        alerts = local_alerts
        
        # 2. Redis Override (If available)
        if redis_client:
            try:
                today_str = datetime.now().strftime("%Y-%m-%d")
                r_flow = redis_client.get(
                    f"{self.redis_stats_prefix}:flow:{today_str}"
                )
                if r_flow is not None: flow = int(r_flow)

                camera_speeds = redis_client.lrange(
                    f"{self.redis_stats_prefix}:speeds:recent", 0, -1
                ) or []
                if camera_speeds:
                    speed_values = [float(value) for value in camera_speeds]
                    speed = sum(speed_values) / len(speed_values)

                camera_congestion = redis_client.get(
                    f"{self.redis_stats_prefix}:congestion"
                )
                if camera_congestion is not None:
                    cong = float(camera_congestion)

                camera_alerts = redis_client.get(
                    f"{self.redis_stats_prefix}:alerts"
                )
                if camera_alerts is not None:
                    alerts = int(camera_alerts)
                
            except Exception as e:
                # Silently fail back to local
                pass

        # Ensure counters exist (safety fallback)
        if not hasattr(self, 'stats_counters'):
            self.stats_counters = empty_violation_counts()
        if not hasattr(self, 'traffic_state_counters'):
            self.traffic_state_counters = {
                TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING]: 0,
            }
            
        return {
            "current_count": self.current_vehicle_count,
            "violations": self.stats_counters,
            "traffic_states": self.traffic_state_counters,
            "today_flow": flow,
            "avg_speed": speed if speed > 1 else 0, # Filter noise
            "congestion": cong,
            "active_alerts": alerts,
            "stopped_count": self.current_stopped_count,
            "stopped_ratio": self.current_stopped_ratio,
            "traffic_state": self.traffic_state,
            "analytics_configured": True,
            "congestion_metrics": self.congestion_metrics.copy(),
        }

# Singleton
rule_engine = AnomalyDetector()
