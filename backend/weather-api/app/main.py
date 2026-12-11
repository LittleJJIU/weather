import signal
import threading
import sys
import os
import logging

# [CRITICAL] Global Signal Patch for Panda3D/Direct
# Prevents "signal only works in main thread" crash when running sim in background.
if not hasattr(signal, '_original_signal_ref'):
    signal._original_signal_ref = signal.signal

def _patched_signal(signum, handler):
    if threading.current_thread() is not threading.main_thread():
        # print(f"DEBUG: Suppressed signal({signum}) in {threading.current_thread().name}")
        return None
    return signal._original_signal_ref(signum, handler)

signal.signal = _patched_signal

# [CRITICAL] Force Proactor Event Loop on Windows for Subprocess Support
import asyncio
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    print("INFO: Enforced WindowsProactorEventLoopPolicy")

import mimetypes
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/webm", ".webm")

from contextlib import asynccontextmanager
from typing import AsyncGenerator

# Add the project-root MetaDrive source directory to the import path.
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../metadrive-main")))

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from app.api.v1 import videos, health, simulation_factory, digital_twin, devices, events, simulation, stats, detect, settings, monitor
from app.core.database import init_db
from app.core.streamer import stream_manager
from app.core.ws import manager as ws_manager
from app.robot_video.api import router as robot_video_router
from app.robot_video.manager import manager as robot_video_manager

# Auth dependencies
from app.api.v1 import (
    agent,
    agent_workflows,
    auth,
    event_simulations,
    inspection_agent,
    inspection_knowledge_admin,
    tunnel,
    tunnel_environment,
    tunnel_monitoring,
)
from app.services.event_simulation.manager import manager as event_simulation_manager
from app.agent.workflows.runner import runner as investigation_runner
from app.agent.chat_jobs import chat_jobs
from app.api.v1 import agent_conversations
from app.services.tunnel.live.manager import manager as tunnel_manager
from app.services.tunnel.live.access_log import TunnelFrameAccessFilter
logging.getLogger('uvicorn.access').addFilter(TunnelFrameAccessFilter())
# Register ORM models before initializing the database.
from app.models import models
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator:
    init_db()

    from app.services.inspection_agent.intent_embedding import IntentExampleRetriever

    intent_retriever = IntentExampleRetriever()
    intent_retriever.start_warmup()

    try:
        loop = asyncio.get_running_loop()
        stream_manager.set_main_loop(loop)

        from app.core.database import SessionLocal

        db = SessionLocal()
        try:
            stream_manager.start(db)
        finally:
            db.close()

        print("info: StreamManager started")

        robot_video_manager.start()
        event_simulation_manager.start()
        tunnel_manager.start()
        investigation_runner.start()
        chat_jobs.start()

        try:
            yield
        finally:
            await chat_jobs.close()
            await investigation_runner.close()
            tunnel_manager.close()
            event_simulation_manager.close()
            robot_video_manager.close()
            stream_manager.stop()

    finally:
        # 释放 Intent Embedding 线程池资源
        intent_retriever.close()

app = FastAPI(title="MetaWebSystem API", lifespan=lifespan)
app.include_router(robot_video_router, prefix="/robot-video", tags=["robot-video"])

@app.websocket("/ws/{client_id}")
async def websocket_endpoint(websocket: WebSocket, client_id: str):
    print(f"DEBUG: WS Endpoint hit by {client_id}")
    await ws_manager.connect(websocket)
    try:
        while True:
            # Keep alive loop (or receive client commands like 'pause')
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=auth.sessions.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount Routers
app.include_router(health.router, prefix="/api/v1")
app.include_router(videos.router, prefix="/api/v1")
app.include_router(simulation_factory.router, prefix="/api/v1")
app.include_router(event_simulations.router, prefix="/api/v1")
app.include_router(digital_twin.router, prefix="/api/v1")
app.include_router(devices.router, prefix="/api/v1/devices")
app.include_router(events.router, prefix="/api/v1/events")
app.include_router(simulation.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(inspection_agent.router, prefix="/api/v1")
app.include_router(inspection_knowledge_admin.router, prefix="/api/v1")
app.include_router(agent.router, prefix="/api/v1/agent", tags=["agent"])
app.include_router(agent_workflows.router, prefix="/api/v1/agent", tags=["agent"])
app.include_router(agent_conversations.router, prefix="/api/v1/agent", tags=["agent"])
app.include_router(stats.router, prefix="/api/v1/stats", tags=["stats"])
app.include_router(detect.router, prefix="/api/v1", tags=["detect"])
app.include_router(settings.router, prefix="/api/v1/settings", tags=["settings"])
app.include_router(monitor.router, prefix="/api/v1", tags=["monitor"])
app.include_router(tunnel.router, prefix="/api/v1")
app.include_router(tunnel_environment.router, prefix="/api/v1")
app.include_router(tunnel_monitoring.router, prefix="/api/v1")

# serve generated videos/static files
static_dir = os.path.join(os.path.dirname(__file__), "static")
if not os.path.exists(static_dir):
    os.makedirs(static_dir)
app.mount("/static", StaticFiles(directory=static_dir), name="static")

# [NEW] serve uploaded/mock files
uploads_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../uploads"))
if not os.path.exists(uploads_dir):
    os.makedirs(uploads_dir)
app.mount("/uploads", StaticFiles(directory=uploads_dir), name="uploads")

# Event evidence is a local dataset, separate from application static assets.
# Database rows store /datasets/... URLs while files stay outside app/static.
datasets_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../datasets"))
if not os.path.exists(datasets_dir):
    os.makedirs(datasets_dir)
app.mount("/datasets", StaticFiles(directory=datasets_dir), name="datasets")

@app.get("/")
def root():
    return {"message": "MetaWebSystem backend running"}
