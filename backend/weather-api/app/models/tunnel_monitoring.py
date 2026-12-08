"""Persistent tunnel sources and auditable protection/environment alerts."""
from datetime import datetime
from sqlalchemy import Boolean, Column, DateTime, Float, Integer, JSON, String
from app.core.database import Base


class TunnelCamera(Base):
    __tablename__ = 'tunnel_cameras'
    id = Column(String(32), primary_key=True)
    name = Column(String(80), nullable=False)
    section_id = Column(String(32), nullable=True, index=True)
    source_kind = Column(String(16), nullable=False)
    source_ref = Column(String(500), nullable=False)
    configuration = Column(JSON, nullable=False)
    running = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class TunnelAlert(Base):
    __tablename__ = 'tunnel_alerts'
    id = Column(String(32), primary_key=True)
    fingerprint = Column(String(64), nullable=False, unique=True)
    kind = Column(String(24), nullable=False, index=True)
    title = Column(String(100), nullable=False)
    source_id = Column(String(32), nullable=True, index=True)
    source_name = Column(String(80), nullable=False, default='')
    section_id = Column(String(32), nullable=True, index=True)
    sensor_id = Column(String(32), nullable=True)
    occurred_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    status = Column(String(16), nullable=False, default='pending', index=True)
    details = Column(JSON, nullable=False)
    evidence_status = Column(String(16), nullable=False, default='waiting')
    video_file = Column(String(200), nullable=True)
    snapshot_file = Column(String(200), nullable=True)
    evidence_note = Column(String(200), nullable=False, default='')
    handled_by = Column(Integer, nullable=True)
    handled_at = Column(DateTime, nullable=True)
    handling_note = Column(String(500), nullable=False, default='')
