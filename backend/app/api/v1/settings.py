import json
import os
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional

router = APIRouter()

# Config file path — persists across backend restarts
_CONFIG_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)
))), "anomaly_config.json")


def _load_from_file():
    """Load config from file, merging into the global anomaly_config dict."""
    from app.core.rules import anomaly_config
    if os.path.exists(_CONFIG_FILE):
        try:
            with open(_CONFIG_FILE, "r") as f:
                saved = json.load(f)
            anomaly_config.update(saved)
        except Exception as e:
            print(f"[Settings] Failed to load config file: {e}")


def _save_to_file():
    """Persist current anomaly_config to JSON file."""
    from app.core.rules import anomaly_config
    try:
        with open(_CONFIG_FILE, "w") as f:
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
    detect_parking: Optional[bool] = None
    detect_congestion: Optional[bool] = None
    speed_limit_kmh: Optional[float] = None
    parking_limit: Optional[float] = None
    congestion_threshold: Optional[int] = None
    trigger_cooldown: Optional[float] = None


@router.get("/anomaly")
async def get_anomaly_settings():
    from app.core.rules import anomaly_config
    return anomaly_config


@router.put("/anomaly")
async def update_anomaly_settings(body: AnomalySettings):
    from app.core.rules import anomaly_config
    update = body.dict(exclude_none=True)
    anomaly_config.update(update)
    _save_to_file()
    print(f"[Settings] Anomaly config updated: {anomaly_config}")
    return anomaly_config
