import json
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, root_validator, validator
from typing import Any, Dict, List, Literal, Optional

from app.core.paths import runtime_config_path
from app.api.v1.auth import require_admin
from app.core.scheduling_settings import (
    SchedulingSettings, get_scheduling_settings, update_scheduling_settings,
)

router = APIRouter()


@router.get("/scheduling", dependencies=[Depends(require_admin)])
def scheduling_configuration():
    return get_scheduling_settings().dict()


@router.put("/scheduling", dependencies=[Depends(require_admin)])
def save_scheduling_configuration(body: SchedulingSettings):
    return update_scheduling_settings(body.dict())


@router.get("/scheduling/status", dependencies=[Depends(require_admin)])
def scheduling_status():
    from app.core.streamer import stream_manager
    snapshot = stream_manager.scheduler.snapshot()
    for camera in snapshot["cameras"]:
        camera["name"] = stream_manager.stream_info.get(camera["camera_id"], {}).get("name", camera["camera_id"])
    return snapshot

# Config file path — persists across backend restarts
_CONFIG_FILE = runtime_config_path("anomaly_config.json")


def _load_from_file():
    """Load config from file, merging into the global anomaly_config dict."""
    from app.core.rules import anomaly_config
    if _CONFIG_FILE.is_file():
        try:
            with _CONFIG_FILE.open("r", encoding="utf-8") as f:
                saved = json.load(f)
            anomaly_config.update(saved)
        except Exception as e:
            print(f"[Settings] Failed to load config file: {e}")


def _save_to_file():
    """Persist current anomaly_config to JSON file."""
    from app.core.rules import anomaly_config
    try:
        with _CONFIG_FILE.open("w", encoding="utf-8") as f:
            json.dump(anomaly_config, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[Settings] Failed to save config file: {e}")


# Load saved config on module import (backend startup)
_load_from_file()


class AnomalySettings(BaseModel):
    enabled: Optional[bool] = None
    popup_notify: Optional[bool] = None
    detect_speeding: Optional[bool] = None
    detect_wrong_way: Optional[bool] = None
    detect_lane_change: Optional[bool] = None
    detect_parking: Optional[bool] = None
    detect_congestion: Optional[bool] = None
    speed_limit_kmh: Optional[float] = None
    parking_limit: Optional[float] = None
    congestion_threshold: Optional[int] = None
    congestion_occupancy_percent: Optional[float] = Field(None, ge=5, le=95, allow_inf_nan=False)
    congestion_slow_ratio_percent: Optional[float] = Field(None, ge=10, le=100, allow_inf_nan=False)
    congestion_motion_threshold: Optional[float] = Field(None, ge=0.01, le=2, allow_inf_nan=False)
    congestion_confirm_seconds: Optional[float] = Field(None, ge=1, le=3600, allow_inf_nan=False)
    congestion_intersection_seconds: Optional[float] = Field(None, ge=1, le=3600, allow_inf_nan=False)
    congestion_clear_seconds: Optional[float] = Field(None, ge=1, le=300, allow_inf_nan=False)
    trigger_cooldown: Optional[float] = Field(None, ge=1, le=86400, allow_inf_nan=False)
    event_clip_pre_seconds: Optional[float] = Field(None, ge=0, le=30)
    event_clip_post_seconds: Optional[float] = Field(None, ge=1, le=120)


@router.get("/anomaly")
async def get_anomaly_settings():
    from app.core.rules import anomaly_config
    return anomaly_config


@router.put("/anomaly", dependencies=[Depends(require_admin)])
async def update_anomaly_settings(body: AnomalySettings):
    from app.core.rules import anomaly_config
    update = body.dict(exclude_none=True)
    anomaly_config.update(update)
    _save_to_file()
    print(f"[Settings] Anomaly config updated: {anomaly_config}")
    return anomaly_config


class DetectionSettingsUpdate(BaseModel):
    global_profile: Dict[str, Any]
    device_overrides: Dict[str, Dict[str, Any]] = Field(default_factory=dict)


@router.get("/detection")
async def get_detection_configuration():
    from app.core.detection_settings import get_detection_settings
    return get_detection_settings()


@router.get("/detection/resolved")
async def get_resolved_detection_configuration(device_id: Optional[str] = None):
    from app.core.detection_settings import get_detection_profile
    return get_detection_profile(device_id)


@router.put("/detection", dependencies=[Depends(require_admin)])
async def update_detection_configuration(body: DetectionSettingsUpdate):
    from app.core.detection_settings import update_detection_settings
    return update_detection_settings(body.dict())


class RulePoint(BaseModel):
    x: float = Field(..., ge=0.0, le=1.0)
    y: float = Field(..., ge=0.0, le=1.0)


class RuleRegion(BaseModel):
    id: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=80)
    type: Literal["lane"]
    points: List[RulePoint]
    enabled: bool = True

    @validator("points")
    def validate_polygon(cls, value):
        if len(value) < 3:
            raise ValueError("区域至少需要三个点")
        return value


class RuleLine(BaseModel):
    id: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=80)
    type: Literal[
        "solid_boundary", "lane_direction",
    ]
    points: List[RulePoint]
    enabled: bool = True
    lane_id: Optional[str] = None

    @validator("points")
    def validate_line(cls, value):
        if len(value) != 2:
            raise ValueError("线段必须包含两个端点")
        return value

    @validator("lane_id", always=True)
    def validate_lane_reference(cls, value, values):
        if values.get("type") == "lane_direction" and not value:
            raise ValueError("车道方向必须关联车道")
        return value


class CameraRulesUpdate(BaseModel):
    version: int = 2
    traffic_scene: Literal["road", "signalized"] = "road"
    regions: List[RuleRegion] = Field(default_factory=list, max_items=100)
    lines: List[RuleLine] = Field(default_factory=list, max_items=200)

    @root_validator
    def validate_lane_directions(cls, values):
        enabled_lane_ids = {
            region.id for region in values.get("regions", []) if region.enabled
        }
        direction_lane_ids = [
            line.lane_id for line in values.get("lines", [])
            if line.type == "lane_direction" and line.enabled
        ]
        invalid_lane_ids = set(direction_lane_ids) - enabled_lane_ids
        if invalid_lane_ids:
            raise ValueError("车道方向引用了不存在或未启用的车道")
        if len(direction_lane_ids) != len(set(direction_lane_ids)):
            raise ValueError("每条车道只能设置一个行驶方向")
        missing_lane_ids = enabled_lane_ids - set(direction_lane_ids)
        if missing_lane_ids:
            raise ValueError("每条已启用车道都必须设置行驶方向")
        return values


@router.get("/camera-rules/{device_id}")
async def get_camera_rule_configuration(device_id: str):
    from app.core.camera_rules import get_camera_rules
    return get_camera_rules(device_id)


@router.put("/camera-rules/{device_id}", dependencies=[Depends(require_admin)])
async def update_camera_rule_configuration(device_id: str, body: CameraRulesUpdate):
    from app.core.camera_rules import update_camera_rules
    return update_camera_rules(device_id, body.dict())


@router.delete("/camera-rules/{device_id}", dependencies=[Depends(require_admin)])
async def delete_camera_rule_configuration(device_id: str):
    from app.core.camera_rules import remove_camera_rules
    remove_camera_rules(device_id)
    return {"status": "deleted", "device_id": device_id}
