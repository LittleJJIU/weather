import random
import time
from datetime import datetime
from typing import List, Dict

from app.core.event_types import (
    ILLEGAL_LANE_CHANGE,
    ILLEGAL_PARKING,
    SPEEDING,
    VIOLATION_EVENT_TITLES,
    WRONG_WAY,
)

# Mock event types matching frontend requirements
EVENT_TYPES = [
    {"type": "danger", "event_code": SPEEDING,
     "title": VIOLATION_EVENT_TITLES[SPEEDING], "tag": "严重", "desc": "车辆速度超过道路限速"},
    {"type": "danger", "event_code": WRONG_WAY,
     "title": VIOLATION_EVENT_TITLES[WRONG_WAY], "tag": "严重", "desc": "车辆行驶方向与车道方向相反"},
    {"type": "warning", "event_code": ILLEGAL_LANE_CHANGE,
     "title": VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE], "tag": "警告", "desc": "车辆在实线区违规变道"},
    {"type": "warning", "event_code": ILLEGAL_PARKING,
     "title": VIOLATION_EVENT_TITLES[ILLEGAL_PARKING], "tag": "警告", "desc": "禁止停车区域停留超过60秒"},
]

LOCATIONS = [
    "中山路主干道 (Cam-02)",
    "科技园南门禁停区",
    "建设街路口",
    "北环大道出口",
    "明珠路与深南大道交汇处"
]

class EventDetector:
    """
    Simulates a comprehensive real-time anomaly detection engine.
    In a real system, this would process video frames and running YOLO/Tracking models.
    """
    
    def __init__(self):
        self.history: List[Dict] = []
        self._generate_initial_history()
    
    def _generate_initial_history(self):
        """Populate some fake history for the last 24 hours"""
        for i in range(20):
            self.generate_random_event(time_offset_minutes=random.randint(1, 1440))

    def generate_random_event_dict(self, time_offset_minutes=0) -> Dict:
        """Create a single random mock event data dict"""
        base = random.choice(EVENT_TYPES)
        event_time = datetime.now().timestamp() - (time_offset_minutes * 60)
        dt_str = datetime.fromtimestamp(event_time).strftime('%H:%M:%S')
        
        event = {
            "type": base["type"],
            "event_code": base["event_code"],
            "title": base["title"],
            "location": random.choice(LOCATIONS),
            "time": dt_str,
            "timestamp": event_time,
            "tag": base["tag"],
            "description": base["desc"],
            "snapshot_url": f"/static/snapshots/ev_{random.randint(1,5)}.jpg" 
        }
        return event

    def generate_random_event(self, time_offset_minutes=0) -> Dict:
        """Legacy in-memory generation"""
        event = self.generate_random_event_dict(time_offset_minutes)
        event["id"] = len(self.history) + 1001
        
        # Insert at beginning for "latest first"
        self.history.insert(0, event)
        if len(self.history) > 100:
            self.history = self.history[:100]  
        return event

    def get_recent_events(self, limit: int = 10) -> List[Dict]:
        return self.history[:limit]

    def get_stats(self) -> Dict:
        """Return fake statistics for the dashboard charts"""
        today_count = sum(1 for e in self.history if time.time() - e['timestamp'] < 86400)
        return {
            "total_events": len(self.history),
            "today_count": today_count,
            "danger_count": sum(1 for e in self.history if e['type'] == 'danger'),
            "warning_count": sum(1 for e in self.history if e['type'] == 'warning')
        }

# Global singleton
monitor_engine = EventDetector()
