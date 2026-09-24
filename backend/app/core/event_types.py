"""Canonical traffic-event definitions shared by rules, APIs and demos."""

from typing import Dict, Tuple


SPEEDING = "speeding"
WRONG_WAY = "wrong_way"
ILLEGAL_LANE_CHANGE = "illegal_lane_change"
ILLEGAL_PARKING = "illegal_parking"

CONGESTION_WARNING = "congestion_warning"

VIOLATION_EVENT_TITLES: Dict[str, str] = {
    SPEEDING: "超速行驶",
    WRONG_WAY: "逆行",
    ILLEGAL_LANE_CHANGE: "违规变道",
    ILLEGAL_PARKING: "违规停车",
}

TRAFFIC_STATE_EVENT_TITLES: Dict[str, str] = {
    CONGESTION_WARNING: "拥堵预警",
}

VIOLATION_TITLES: Tuple[str, ...] = tuple(VIOLATION_EVENT_TITLES.values())

# Existing databases may contain the old short speeding title. Keep it only as
# a read alias; every newly created event uses the canonical title above.
EVENT_TITLE_ALIASES: Dict[str, Tuple[str, ...]] = {
    VIOLATION_EVENT_TITLES[SPEEDING]: ("超速行驶", "超速"),
    VIOLATION_EVENT_TITLES[WRONG_WAY]: ("逆行",),
    VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE]: ("违规变道",),
    VIOLATION_EVENT_TITLES[ILLEGAL_PARKING]: ("违规停车", "车辆违规停车"),
}


def empty_violation_counts() -> Dict[str, int]:
    """Return a new counter containing exactly the four violation types."""
    return {title: 0 for title in VIOLATION_TITLES}

