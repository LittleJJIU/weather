"""Shared tunnel sections, sensor channels and timestamped measurements (UTC)."""
from sqlalchemy import Boolean, Column, DateTime, Float, Index, Integer, JSON, String, UniqueConstraint
from app.core.database import Base


class TunnelSection(Base):
    __tablename__ = 'tunnel_sections'
    id = Column(String(32), primary_key=True)
    name = Column(String(80), nullable=False)
    tunnel_name = Column(String(80), nullable=False)
    location = Column(String(200), nullable=False, default='')
    camera_ids = Column(JSON, nullable=False)


class TunnelSensor(Base):
    __tablename__ = 'tunnel_sensors'
    id = Column(String(32), primary_key=True)
    section_id = Column(String(32), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    kind = Column(String(24), nullable=False)
    unit = Column(String(20), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    lower_limit = Column(Float, nullable=True)
    upper_limit = Column(Float, nullable=True)
    duration_seconds = Column(Integer, nullable=False)
    stale_seconds = Column(Integer, nullable=False)
    offline_seconds = Column(Integer, nullable=False)
    last_value = Column(Float, nullable=True)
    last_sample_at = Column(DateTime, nullable=True)
    last_received_at = Column(DateTime, nullable=True)
    last_quality = Column(String(16), nullable=True)
    abnormal_since = Column(DateTime, nullable=True)
    abnormal_side = Column(String(8), nullable=True)


class TunnelReading(Base):
    __tablename__ = 'tunnel_environment_readings'
    id = Column(Integer, primary_key=True, autoincrement=True)
    sensor_id = Column(String(32), nullable=False)
    recorded_at = Column(DateTime, nullable=False)
    received_at = Column(DateTime, nullable=False)
    value = Column(Float, nullable=True)
    quality = Column(String(16), nullable=False)
    __table_args__ = (UniqueConstraint('sensor_id', 'recorded_at', name='uq_tunnel_sensor_time'),
                      Index('ix_tunnel_reading_sensor_time', 'sensor_id', 'recorded_at'))
