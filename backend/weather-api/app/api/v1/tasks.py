from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from uuid import uuid4
from datetime import datetime
from typing import Optional

router = APIRouter()

# in-memory tasks store for initial scaffolding
TASKS = {}

class TaskCreate(BaseModel):
    task_type: str
    meta_data: Optional[dict] = None
    source_video_id: Optional[int] = None

class Task(BaseModel):
    id: str
    task_type: str
    status: str
    created_at: datetime
    video_filename: Optional[str] = None
    meta_data: Optional[dict] = None
    source_video_id: Optional[int] = None

@router.post("/tasks")
async def create_task(payload: TaskCreate):
    task_id = str(uuid4())
    task = Task(
        id=task_id,
        task_type=payload.task_type,
        status="Pending",
        created_at=datetime.utcnow(),
        meta_data=payload.meta_data,
        source_video_id=payload.source_video_id
    )
    TASKS[task_id] = task
    return task

@router.get("/tasks")
async def list_tasks():
    return list(TASKS.values())

@router.get("/tasks/{task_id}")
async def get_task(task_id: str):
    task = TASKS.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task

@router.delete("/tasks/{task_id}")
async def delete_task(task_id: str):
    task = TASKS.pop(task_id, None)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"deleted": task_id}
