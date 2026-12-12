"""Resolve explicit device identifiers identically for reads and task checks."""
import re
from unicodedata import normalize

from sqlalchemy import func

from app.llm.errors import AgentError
from app.models.models import Device
from .diagnostic_contracts import MAX_CAMERAS


def _camera_alias(identifier):
    compact = "".join(normalize("NFKC", identifier).split())
    match = re.fullmatch(r"(?:摄像[头机]([0-9]{1,8})号?|([0-9]{1,8})号?摄像[头机])", compact)
    if match:
        return match[1] or match[2]
    # Only strip a generic device label after exact ID/name lookup failed.
    label = re.sub(r"^摄像[头机]|摄像[头机]$", "", identifier).strip()
    return label if label and label != identifier else None


def select_cameras(db, devices):
    query = db.query(Device.id, Device.name, Device.status, Device.model_type, Device.ai_enabled).filter(
        func.lower(Device.type) == "camera"
    )
    if not devices:
        return query.order_by(Device.id).limit(MAX_CAMERAS).all(), query.count()
    selected = {}
    for identifier in devices:
        row = query.filter(Device.id == identifier).first()
        if row is None:
            matches = query.filter(Device.name == identifier).limit(2).all()
            alias = _camera_alias(identifier)
            if not matches and alias:
                matches = query.filter(Device.name == alias).limit(2).all()
            if not matches:
                raise AgentError("camera_not_found", f"未找到摄像头「{identifier}」，请核对名称或编号。", 404)
            if len(matches) > 1:
                raise AgentError("ambiguous_camera", f"有多个摄像头名为「{identifier}」，请指定设备编号。", 422)
            row = matches[0]
        selected[row.id] = row
    return list(selected.values()), len(selected)
