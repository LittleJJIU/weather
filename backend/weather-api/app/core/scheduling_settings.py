"""Validated, atomic runtime policy for the Traffic camera scheduler."""
import json
import threading
from typing import Dict, Optional

from pydantic import BaseModel, Field, root_validator

from app.core.paths import runtime_config_path


class CameraSchedule(BaseModel):
    min_fps: float = Field(2, ge=0.25, le=30, allow_inf_nan=False)
    target_fps: Optional[float] = Field(None, ge=0.25, le=60, allow_inf_nan=False)
    weight: int = Field(1, ge=1, le=5)

    @root_validator
    def ordered_rates(cls, values):
        if values.get("target_fps") is not None and values.get("min_fps", 0) > values["target_fps"]:
            raise ValueError("基准频率不能高于目标频率")
        return values

    class Config:
        extra = "forbid"


class SchedulingSettings(CameraSchedule):
    policy_version: int = Field(2, const=True)
    automatic: bool = True
    total_fps_limit: Optional[float] = Field(None, ge=0.25, le=120, allow_inf_nan=False)
    max_frame_age_seconds: float = Field(2, ge=0.5, le=10, allow_inf_nan=False)
    cameras: Dict[str, CameraSchedule] = Field(default_factory=dict)

    @root_validator
    def validate_manual_and_ids(cls, values):
        if not values.get("automatic", True) and values.get("total_fps_limit") is None:
            raise ValueError("手动模式需要设置总处理上限")
        if len(values.get("cameras", {})) > 256 or any(
            not 1 <= len(key) <= 50 for key in values.get("cameras", {})
        ):
            raise ValueError("摄像头配置数量或编号无效")
        return values


CONFIG_FILE = runtime_config_path("scheduling_config.json")
_lock = threading.RLock()
_settings = None


def get_scheduling_settings():
    global _settings
    with _lock:
        if _settings is None:
            try:
                payload = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("invalid scheduling configuration")
                # V1's shipped automatic policy accidentally capped every camera
                # at 4 FPS. Upgrade only that global default; keep explicit
                # device limits, manual mode and the optional total cap.
                if ("policy_version" not in payload and payload.get("automatic", True)
                        and payload.get("target_fps", 4) == 4 and payload.get("min_fps", 2) == 2):
                    payload["target_fps"] = None
                _settings = SchedulingSettings.parse_obj(payload)
            except (OSError, ValueError):
                _settings = SchedulingSettings()
        return _settings.copy(deep=True)


def update_scheduling_settings(settings):
    global _settings
    validated = SchedulingSettings.parse_obj(settings)
    with _lock:
        temporary = CONFIG_FILE.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(validated.dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(CONFIG_FILE)
        _settings = validated
    return validated.dict()


def remove_scheduling_override(camera_id):
    with _lock:
        settings = get_scheduling_settings()
        if str(camera_id) in settings.cameras:
            settings.cameras.pop(str(camera_id))
            update_scheduling_settings(settings.dict())
