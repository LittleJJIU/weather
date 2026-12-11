"""Persistent jobs for event-driven three-dimensional reconstruction."""
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Integer, JSON, String

from app.core.database import Base


class EventSimulationJob(Base):
    __tablename__ = "event_simulation_jobs"

    id = Column(String(32), primary_key=True)
    owner_id = Column(Integer, nullable=False, index=True)
    event_id = Column(Integer, nullable=True, index=True)
    source_kind = Column(String(16), nullable=False, default='event', server_default='event')
    source_name = Column(String(160), nullable=True)
    fingerprint = Column(String(64), nullable=False, index=True)
    algorithm_version = Column(String(50), nullable=False)
    status = Column(String(24), nullable=False, default="queued", index=True)
    stage = Column(String(32), nullable=False, default="queued")
    progress = Column(Integer, nullable=False, default=0)
    message = Column(String(300), nullable=False, default="等待后台重建")
    cancel_requested = Column(Boolean, nullable=False, default=False)
    result = Column(JSON, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)
