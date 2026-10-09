from pydantic import BaseModel
from typing import Optional, Dict, Any
from datetime import datetime
from enum import Enum

# Enums to be used in Pydantic models
class TaskType(str, Enum):
    SIM_TO_DETECT = "SimToDetect"
    REAL_TO_SIM = "RealToSim"

class TaskStatus(str, Enum):
    PENDING = "Pending"
    RUNNING = "Running"
    COMPLETED = "Completed"
    FAILED = "Failed"


# Schemas for SimulationTask
class TaskBase(BaseModel):
    task_type: TaskType
    meta_data: Optional[Dict[str, Any]] = None

class TaskCreate(TaskBase):
    source_video_id: Optional[int] = None

class TaskUpdate(BaseModel):
    status: Optional[TaskStatus] = None
    result_video_path: Optional[str] = None
    meta_data: Optional[Dict[str, Any]] = None

class Task(TaskBase):
    id: int
    status: TaskStatus
    created_at: datetime
    result_video_path: Optional[str] = None
    source_video_id: Optional[int] = None

    class Config:
        orm_mode = True


# Schemas for SourceVideo
class VideoBase(BaseModel):
    filename: str
    file_path: str
    duration: Optional[float] = None

class VideoCreate(VideoBase):
    pass

class Video(VideoBase):
    id: int
    upload_time: datetime

    class Config:
        orm_mode = True

# Schemas for Device
class DeviceBase(BaseModel):
    name: str
    type: str
    ip_address: str
    location: Optional[str] = None
    status: Optional[str] = "online"
    video_path: Optional[str] = None  # 本地视频路径（模拟摄像头）
    ai_enabled: Optional[bool] = True  # 是否参与 AI 调度
    # 推理模型类型：'2d'=夜间2D检测，'3d'=MonoDINO 3D检测
    model_type: Optional[str] = "2d"

class DeviceCreate(DeviceBase):
    id: Optional[str] = None

class DeviceResponse(DeviceBase):
    id: str
    created_at: datetime

    class Config:
        orm_mode = True

# Schemas for Event
class EventBase(BaseModel):
    device_id: Optional[str] = None
    type: str
    title: str
    description: Optional[str] = None
    snapshot_path: Optional[str] = None
    video_path: Optional[str] = None
    meta_data: Optional[Dict[str, Any]] = None

class EventCreate(EventBase):
    timestamp: Optional[datetime] = None

class EventResponse(EventBase):
    id: int
    timestamp: datetime
    status: Optional[str] = "pending"

    class Config:
        orm_mode = True

# Schemas for SimulationRecord
class SimulationRecordBase(BaseModel):
    mapType: Optional[str] = None
    density: Optional[float] = None
    duration: Optional[int] = None
    videoUrl: Optional[str] = None
    thumbUrl: Optional[str] = None
    sizeBytes: Optional[int] = None
    status: Optional[str] = "success"

class SimulationRecordCreate(SimulationRecordBase):
    id: str
    created_at: Optional[datetime] = None

class SimulationRecordResponse(SimulationRecordBase):
    id: str
    created_at: datetime

    class Config:
        orm_mode = True

# Schemas for Auth

class Token(BaseModel):
    access_token: str
    token_type: str

class TokenData(BaseModel):
    username: Optional[str] = None

class UserCreate(BaseModel):
    username: str
    password: str

class UserResponse(BaseModel):
    id: int
    username: str
    role: str

    class Config:
        orm_mode = True
