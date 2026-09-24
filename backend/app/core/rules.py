import time
import math
import numpy as np
from typing import List, Dict, Tuple
from sqlalchemy.orm import Session
from app.core.database import SessionLocal
from app.core.event_types import (
    CONGESTION_WARNING,
    ILLEGAL_PARKING,
    SPEEDING,
    TRAFFIC_STATE_EVENT_TITLES,
    VIOLATION_EVENT_TITLES,
    WRONG_WAY,
    empty_violation_counts,
)
from app.models.models import Event, TrafficStats
from datetime import datetime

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
    "congestion_threshold": 12,
    "trigger_cooldown": 5.0,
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
        self.parking_dist_m    = 2.0     # 真实停车判定：移动距离 < 2米
        self.congestion_threshold = 12   # 区域内超过 12 辆车触发拥堵
        
        # State: { track_id: { 'history': [(t, x, y)], 'class': str, 'first_seen': t,
        #                       'hist_3d': [(t, x_m, z_m)] } }
        self.tracks = {} 
        self.last_cleanup = time.time()
        
        # Debounce: { track_id+event_type: last_trigger_time }
        self.cooldowns = {}
        self.trigger_cooldown = 5.0
        self.current_vehicle_count = 0

        # Violation counters
        self.stats_counters = empty_violation_counts()
        self.traffic_state_counters = {
            TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING]: 0,
        }

    def deactivate(self):
        """Clear transient tracking/stat state when this camera's AI is off."""
        self.tracks.clear()
        self.cooldowns.clear()
        self.current_vehicle_count = 0
        self.window_seen_ids = set()
        self.window_speeds = []
        self.window_start_time = time.time()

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

    # ... (lines omitted)

    def _check_parking(self, tid, now) -> bool:
        track = self.tracks[tid]
        duration = now - track['first_seen']
        if duration < self.parking_limit: return False
        
        # Check if displacement is small
        p_start = track['history'][0]
        p_end = track['history'][-1]
        dist = math.sqrt((p_end[1]-p_start[1])**2 + (p_end[2]-p_start[2])**2)
        
        return dist < 50 # Strict movement check (50px)

    def update(self, detections: List[Dict], timestamp: float) -> List[Event]:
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

        # Check global config — if disabled, still update stats but skip rule checks
        if not anomaly_config.get("enabled", True):
            # Still track objects for stats, but skip rule checks
            current_ids = set()
            for det in detections:
                tid = det.get('track_id')
                if tid is not None:
                    current_ids.add(tid)
            self.current_vehicle_count = len(current_ids)
            self._update_stats(current_ids, detections, timestamp)
            return []

        # Sync thresholds from global config
        self.speed_limit_kmh = anomaly_config.get("speed_limit_kmh", 80.0)
        self.parking_limit = anomaly_config.get("parking_limit", 30.0)
        self.congestion_threshold = anomaly_config.get("congestion_threshold", 12)
        self.trigger_cooldown = anomaly_config.get("trigger_cooldown", 5.0)

        triggered_events = []
        current_ids = set()
        
        # 1. Update State
        # 1. Update State (First Pass)
        for det in detections:
            tid = det['track_id']
            cls = det['class']
            bbox = det['bbox']
            cx = (bbox[0] + bbox[2]) / 2
            cy = (bbox[1] + bbox[3]) / 2
            
            if tid not in self.tracks:
                self.tracks[tid] = {
                    'history': [],
                    'hist_3d': [],      # [(t, x_m, z_m)] 真实世界坐标历史
                    'class': cls,
                    'first_seen': timestamp
                }
            
            self.tracks[tid]['history'].append((timestamp, cx, cy))
            self.tracks[tid]['bbox'] = bbox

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
            
            current_ids.add(tid)

        self.current_vehicle_count = len(current_ids)
            
        # 2. Calculate Scene Stats
        avg_sys_speed = np.mean([self._calculate_speed(tid) * self.pixels_to_kmh for tid in current_ids]) if current_ids else 0
        current_stats = {
            "vehicle_count": len(current_ids),
            "avg_speed": int(avg_sys_speed)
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
            if anomaly_config.get("detect_speeding", True) and kmh_speed > self.speed_limit_kmh:
                speed_src = "3D测速" if has_3d else "像素估算"
                evt = self._trigger(tid, "danger", VIOLATION_EVENT_TITLES[SPEEDING],
                                  f"车速 {int(kmh_speed)} km/h（限速 {int(self.speed_limit_kmh)}，{speed_src}）",
                                  timestamp, bbox=curr_bbox, stats=current_stats,
                                  event_code=SPEEDING)
                if evt:
                    triggered_events.append(evt)
                    self.stats_counters[VIOLATION_EVENT_TITLES[SPEEDING]] += 1

            # B. 逆行
            if anomaly_config.get("detect_wrong_way", False) and self._check_wrong_way(tid):
                evt = self._trigger(
                    tid, "danger", VIOLATION_EVENT_TITLES[WRONG_WAY],
                    "车辆行驶方向与车道方向相反", timestamp,
                    bbox=curr_bbox, stats=current_stats, event_code=WRONG_WAY,
                )
                if evt:
                    triggered_events.append(evt)
                    self.stats_counters[VIOLATION_EVENT_TITLES[WRONG_WAY]] += 1

            # C. 违规停车
            if anomaly_config.get("detect_parking", True):
                if self._check_parking_3d(tid, timestamp) if has_3d else self._check_parking(tid, timestamp):
                    evt = self._trigger(tid, "warning", VIOLATION_EVENT_TITLES[ILLEGAL_PARKING],
                                        f"车辆长时间停滞（超过 {self.parking_limit} 秒）",
                                        timestamp, bbox=curr_bbox, stats=current_stats,
                                        event_code=ILLEGAL_PARKING)
                    if evt:
                        triggered_events.append(evt)
                        self.stats_counters[VIOLATION_EVENT_TITLES[ILLEGAL_PARKING]] += 1

        # 2. Global Checks

        # D. 拥堵
        if anomaly_config.get("detect_congestion", True) and len(current_ids) > self.congestion_threshold:
            if avg_sys_speed < 20:
                 congestion_title = TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING]
                 evt = self._trigger("sys", "warning", congestion_title,
                                     f"当前区域车辆数 {len(current_ids)}，平均通行速度低",
                                     timestamp, stats=current_stats,
                                     event_code=CONGESTION_WARNING)
                 if evt:
                     triggered_events.append(evt)
                     self.traffic_state_counters[congestion_title] += 1



        if time.time() - self.last_cleanup > 10:
            self.tracks = {k:v for k,v in self.tracks.items() if k in current_ids}
            self.last_cleanup = time.time()
            
        # 5. Update Aggregation Window
        self._update_stats(current_ids, detections, timestamp)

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

    def _check_parking_3d(self, tid, now) -> bool:
        """
        用3D真实坐标判断违规停车：在 parking_limit 秒内真实位移 < parking_dist_m 米。
        """
        track = self.tracks[tid]
        duration = now - track['first_seen']
        if duration < self.parking_limit:
            return False
        hist = track.get('hist_3d', [])
        if len(hist) < 2:
            return False
        p_start, p_end = hist[0], hist[-1]
        dist_m = math.sqrt((p_end[1] - p_start[1])**2 + (p_end[2] - p_start[2])**2)
        return dist_m < self.parking_dist_m


    def _check_wrong_way(self, tid) -> bool:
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
        
        dot = (dx * self.lane_vector[0]) + (dy * self.lane_vector[1])
        return dot < -0.5 * mag # Significant opposing component

    def _check_parking(self, tid, now) -> bool:
        track = self.tracks[tid]
        duration = now - track['first_seen']
        if duration < self.parking_limit: return False
        
        # Check if displacement is small
        p_start = track['history'][0]
        p_end = track['history'][-1]
        dist = math.sqrt((p_end[1]-p_start[1])**2 + (p_end[2]-p_start[2])**2)
        
        return dist < 50 # Moved less than 50px in total duration

    def _trigger(
        self, key, type, title, desc, ts, bbox=None, stats=None,
        event_code=None,
    ) -> Event:
        k = f"{key}_{title}"
        if k in self.cooldowns and ts - self.cooldowns[k] < self.trigger_cooldown:
            return None
            
        self.cooldowns[k] = ts
        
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
            snapshot_path="/static/snapshots/alert_mock.jpg" # Placeholder
        )

    # ---------------------------------------------------------
    # Persistence
    # ---------------------------------------------------------
    def save_events(self, events: List[Event]):
        """
        Persist events to DB & publish to Redis.
        """
        if not events: return

        # 1. DB Save
        db: Session = SessionLocal()
        try:
            for e in events:
                db.add(e)
            db.commit()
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

    # --- Aggregation & Persistence ---
    
    def _update_stats(self, current_ids, detections, timestamp):
        """
        Called every frame. Updates Redis (Real-time) and Local Accumulators (for DB batch).
        """
        from app.core.database import redis_client
        
        # 1. Unique Count (Per Minute Window - Local)
        if not hasattr(self, 'window_seen_ids'): self.window_seen_ids = set()
        if not hasattr(self, 'window_speeds'): self.window_speeds = []
        if not hasattr(self, 'window_start_time'): self.window_start_time = timestamp
        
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

                # A. Today's Flow (Persistent INCR)
                # Check for new IDs globally? 
                # Ideally we need a set in Redis to avoid double counting across cameras/restarts, 
                # but for now we trust 'window_seen_ids' dedupes locally per camera/process.
                # We will only INCR if it's new to THIS process's window.
                # A better way is "stats:seen_ids:<date>" HyperLogLog.
                today_str = datetime.now().strftime("%Y-%m-%d")
                
                # Increment Flow
                for tid in current_ids:
                    if tid not in self.window_seen_ids:
                        # It's a new car for this window
                        redis_client.incr(f"stats:flow:{today_str}")
                        self.window_seen_ids.add(tid)
                        
                        # Speed Check
                        spd = self._calculate_speed(tid) * self.pixels_to_kmh
                        if spd > 1:
                            self.window_speeds.append(spd)
                            # Update Avg Speed (Weighted Moving Average or Simple Set)
                            # We'll just push to a list capping at 100 items for real-time avg calculation
                            speed_key = f"{self.redis_stats_prefix}:speeds:recent"
                            redis_client.lpush(speed_key, spd)
                            redis_client.ltrim(speed_key, 0, 99)
                            redis_client.expire(speed_key, 120)

                # B. Congestion & Alerts (Set current state)
                cong_level = min(len(current_ids) / 20.0, 1.0) * 10 # Scale 0-10
                redis_client.set(
                    f"{self.redis_stats_prefix}:congestion",
                    f"{cong_level:.1f}",
                    ex=30,
                )
                
                # Active Alerts Count
                active_alerts = len(self.cooldowns) // 2 
                redis_client.set(
                    f"{self.redis_stats_prefix}:alerts",
                    active_alerts,
                    ex=30,
                )

            except Exception as e:
                print(f"Redis Stats Error: {e}")
        
        # 3. Check Window Expiry (Periodic DB Write)
        if timestamp - self.window_start_time >= 60.0:
            self._persist_current_window(timestamp)
            
            # Update Local Accumulator (Fallback for no Redis)
            if not hasattr(self, 'total_flow_accumulator'):
                self.total_flow_accumulator = 0
            self.total_flow_accumulator += len(self.window_seen_ids)
            
            # Reset Window
            self.window_seen_ids = set()
            self.window_speeds = []
            self.window_start_time = timestamp
            
    def _persist_current_window(self, timestamp):
        """
        Write minute-level stats to DB (Historical Log).
        """
        count = len(self.window_seen_ids)
        avg_spd = sum(self.window_speeds) / len(self.window_speeds) if self.window_speeds else 0
        cong_level = min(count / 20.0, 1.0) 
        
        # Write to DB
        # [MIGRATION] Removed DB Logic
        # from app.models.models import TrafficStats
        # from app.core.database import SessionLocal
        
        # db = SessionLocal()
        # try:
        #     stat = TrafficStats(
        #         device_id="global", 
        #         timestamp=datetime.fromtimestamp(timestamp),
        #         vehicle_count=count,
        #         avg_speed=avg_spd,
        #         congestion_level=cong_level
        #     )
        #     db.add(stat)
        #     db.commit()
        #     print(f"[Stats] Persisted to DB: {count} vehicles, {avg_spd:.1f} km/h")
        # except Exception as e:
        #     print(f"Stats DB Error: {e}")
        #     db.rollback()
        # finally:
        #     db.close()
        
        # TODO: Publish Stats to Redis channel for Java (implementation later)
        pass
            
    def get_global_stats(self) -> Dict:
        """
        Return real-time stats. Uses Redis if available, otherwise falls back to local memory.
        """
        from app.core.database import redis_client
        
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
        
        local_cong = min(current_window_flow / 20.0, 1.0) * 10
        local_alerts = len(self.cooldowns) // 2
        
        # Initialize final variables
        flow = local_flow
        speed = local_avg_speed
        cong = local_cong
        alerts = local_alerts
        
        # 2. Redis Override (If available)
        if redis_client:
            try:
                today_str = datetime.now().strftime("%Y-%m-%d")
                r_flow = redis_client.get(f"stats:flow:{today_str}")
                if r_flow is not None: flow = int(r_flow)
                
                # Aggregate camera-scoped real-time values. The dashboard is
                # system-wide, so every camera should return the same global
                # view instead of the last writer's values.
                now = time.time()
                redis_client.zremrangebyscore(
                    "stats:cameras:active", "-inf", now - 30.0
                )
                active_camera_ids = redis_client.zrange(
                    "stats:cameras:active", 0, -1
                ) or [str(self.device_id)]

                all_speeds = []
                congestion_values = []
                alert_values = []
                for camera_id in active_camera_ids:
                    prefix = f"stats:camera:{camera_id}"
                    camera_speeds = redis_client.lrange(
                        f"{prefix}:speeds:recent", 0, -1
                    ) or []
                    all_speeds.extend(float(value) for value in camera_speeds)

                    camera_congestion = redis_client.get(f"{prefix}:congestion")
                    if camera_congestion is not None:
                        congestion_values.append(float(camera_congestion))

                    camera_alerts = redis_client.get(f"{prefix}:alerts")
                    if camera_alerts is not None:
                        alert_values.append(int(camera_alerts))

                if all_speeds:
                    speed = sum(all_speeds) / len(all_speeds)
                if congestion_values:
                    # Surface the most congested active camera in the global
                    # dashboard instead of hiding it in an average.
                    cong = max(congestion_values)
                if alert_values:
                    alerts = sum(alert_values)
                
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
            "active_alerts": alerts
        }

# Singleton
rule_engine = AnomalyDetector()
