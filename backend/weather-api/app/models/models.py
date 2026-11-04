from sqlalchemy import Column, Integer, String, Float, DateTime, Enum, JSON, Boolean
from datetime import datetime
from app.core.database import Base

# Matching Pydantic schemas for string-based enum
class TaskType:
    SIM_TO_DETECT = "SimToDetect"
    REAL_TO_SIM = "RealToSim"

class TaskStatus:
    PENDING = "Pending"
    RUNNING = "Running"
    COMPLETED = "Completed"
    FAILED = "Failed"

class SimulationTask(Base):
    __tablename__ = "simulation_tasks"

    id = Column(Integer, primary_key=True, index=True)
    task_type = Column(String(50), default=TaskType.SIM_TO_DETECT)
    status = Column(String(50), default=TaskStatus.PENDING)
    created_at = Column(DateTime, default=datetime.now)
    result_video_path = Column(String(255), nullable=True)
    meta_data = Column(JSON, nullable=True) # Stores config and results
    source_video_id = Column(Integer, nullable=True) # Link to SourceVideo for RealToSim tasks


class SourceVideo(Base):
    __tablename__ = "source_videos"

    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String(255), index=True)
    file_path = Column(String(255))
    upload_time = Column(DateTime, default=datetime.now)
    duration = Column(Float, nullable=True)

class Device(Base):
    __tablename__ = "devices"

    id = Column(String(50), primary_key=True)
    name = Column(String(100), nullable=False)
    type = Column(String(20), nullable=False) # Camera, Radar, Lidar
    ip_address = Column(String(45), nullable=False)
    location = Column(String(200), nullable=True)
    status = Column(String(20), default="online") # online, offline, maintenance
    # 本地视频路径，用来模拟摄像头 RTSP 流
    video_path = Column(String(500), nullable=True)
    # 是否参与 AI 调度（默认开启）
    ai_enabled = Column(Boolean, default=True, nullable=False)
    # 推理模型类型：'2d'=夜间2D检测，'3d'=MonoDINO 3D检测（默认 2d）
    model_type = Column(String(10), default="2d", nullable=False)
    created_at = Column(DateTime, default=datetime.now)

class Event(Base):
    __tablename__ = "events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(String(50), nullable=True) # Logic FK
    type = Column(String(20), nullable=False) # danger, warning, info
    title = Column(String(100), nullable=False)
    description = Column(String(500), nullable=True)
    timestamp = Column(DateTime, default=datetime.now, index=True)
    snapshot_path = Column(String(255), nullable=True)
    video_path = Column(String(500), nullable=True)
    meta_data = Column(JSON, nullable=True) # Speed, plates, etc.
    status = Column(String(20), default="pending")  # pending, confirmed, ignored

class TrafficStats(Base):
    __tablename__ = "traffic_stats"

    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(String(50), nullable=True)
    timestamp = Column(DateTime, default=datetime.now, index=True)
    vehicle_count = Column(Integer, default=0)
    avg_speed = Column(Float, default=0.0)
    congestion_level = Column(Float, default=0.0) # 0.0 - 1.0

class SimulationRecord(Base):
    __tablename__ = "simulation_records"

    id = Column(String(50), primary_key=True)
    mapType = Column(String(50), nullable=True)
    density = Column(Float, nullable=True)
    duration = Column(Integer, nullable=True)
    videoUrl = Column(String(255), nullable=True)
    thumbUrl = Column(String(255), nullable=True)
    sizeBytes = Column(Integer, nullable=True)
    status = Column(String(20), default="success")
    created_at = Column(DateTime, default=datetime.now)

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, server_default="1")
    role = Column(String(20), default="user", server_default="user") # simple RBAC
    created_at = Column(DateTime, default=datetime.now)


class RefreshSession(Base):
    __tablename__ = "auth_refresh_sessions"
    __table_args__ = {"mysql_engine": "InnoDB"}
    id = Column(String(48), primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    absolute_expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)


class RefreshCredential(Base):
    __tablename__ = "auth_refresh_credentials"
    __table_args__ = {"mysql_engine": "InnoDB"}
    token_hash = Column(String(64), primary_key=True)
    session_id = Column(String(48), nullable=False, index=True)
    consumed_at = Column(DateTime, nullable=True)
