"""Versioned public contracts for the first event reconstruction workflow."""
from datetime import datetime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

RECONSTRUCTION_ROLES = frozenset({"admin", "user"})
JobStatus = Literal["queued", "running", "completed", "failed", "cancelled", "needs_evidence", "deleting"]


class CreateJob(BaseModel):
    event_id: int = Field(..., ge=1, le=2147483647)
    retry: bool = False

    class Config:
        extra = "forbid"


class EventSource(BaseModel):
    event_id: Optional[int]
    source_kind: Literal['event', 'upload'] = 'event'
    source_name: Optional[str] = None
    title: str
    event_type: str
    event_status: str
    device_id: Optional[str]
    timestamp: datetime
    ready: bool
    message: str
    video_url: Optional[str] = None
    trigger_seconds: Optional[float] = None
    source_target_id: Optional[str] = None
    target_mode: str = "unavailable"
    tracking_available: bool = False


class JobResponse(BaseModel):
    id: str
    event_id: Optional[int]
    source_kind: Literal['event', 'upload'] = 'event'
    source_name: Optional[str] = None
    algorithm_version: str
    status: JobStatus
    stage: str
    progress: int
    message: str
    cancel_requested: bool
    created_at: datetime
    updated_at: datetime
    views: Dict[str, str] = Field(default_factory=dict)
    target: Optional[dict] = None
    warnings: List[str] = Field(default_factory=list)


class JobHistoryItem(BaseModel):
    id: str
    event_id: Optional[int]
    source_kind: Literal['event', 'upload'] = 'event'
    title: str
    device_id: Optional[str] = None
    status: JobStatus
    progress: int
    created_at: datetime
    updated_at: datetime


class JobHistoryPage(BaseModel):
    items: List[JobHistoryItem]
    total: int
    offset: int
    limit: int
    has_more: bool
