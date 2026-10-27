import asyncio
import hmac
import os
import secrets
import time
import uuid

import cv2
import numpy as np
from fastapi import APIRouter, Depends, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState
from websockets.exceptions import ConnectionClosed

from app.api.v1.auth import get_current_user
from .manager import manager

router = APIRouter()
# Short-lived one-use browser tickets avoid credentials in media URLs. Bounded store.
tickets = {}


@router.get("/cameras/{robot_id}")
def cameras(robot_id: str, user=Depends(get_current_user)):
    return manager.cameras(robot_id)


@router.post("/tickets")
async def ticket(body: dict, user=Depends(get_current_user)):
    cid, robot = body.get("cameraId"), body.get("robotId")
    with manager.lock:
        c = manager.sources.get(cid)
        if c is None or c["robotId"] != robot:
            raise HTTPException(404, "摄像头不存在或归属不匹配；检查后端元数据")
    now = time.time()
    for key in list(tickets):
        if tickets[key]["expires"] < now:
            tickets.pop(key, None)
    if len(tickets) >= 1024:
        raise HTTPException(429, "连接请求过多，请稍后重试")
    key = secrets.token_urlsafe(32)
    tickets[key] = {"camera": cid, "expires": now+30, "ai": bool(body.get("ai", False))}
    return {"ticket": key, "expiresIn": 30}


@router.websocket("/ws")
async def stream(ws: WebSocket):
    auth = tickets.pop(ws.query_params.get("ticket", ""), None)
    if not auth or auth["expires"] < time.time():
        await ws.close(code=4401)
        return
    cid, client = auth["camera"], uuid.uuid4().hex
    await ws.accept()
    ai = auth["ai"]
    receiver = None
    try:
        # Process startup/teardown are blocking; keep them off the traffic event loop.
        await asyncio.to_thread(manager.subscribe, cid, client, ai)
        async def receive():
            nonlocal ai
            while True:
                message = await ws.receive_json()
                if message.get("type") == "ai":
                    ai = bool(message.get("enabled"))
                    await asyncio.to_thread(manager.set_ai, cid, client, ai)
                elif message.get("type") == "reconnect":
                    await asyncio.to_thread(manager.reconnect, cid)
        receiver = asyncio.create_task(receive())
        last = None
        connected_at = time.monotonic()
        while not receiver.done() and time.monotonic()-connected_at < 1800:
            snapshot = await asyncio.to_thread(manager.snapshot, cid, ai)
            # A disconnect may arrive while the snapshot is being prepared.
            if (receiver.done() or ws.client_state != WebSocketState.CONNECTED
                    or ws.application_state != WebSocketState.CONNECTED):
                break
            signature = (snapshot.get("frameId"), snapshot.get("status"), str(snapshot.get("model")),
                         snapshot.get("inference", {}).get("frameId"), ai)
            if signature != last:
                # No outbound queue: backpressure naturally replaces old frames.
                try:
                    await asyncio.wait_for(ws.send_json(snapshot), timeout=3)
                except (WebSocketDisconnect, OSError, ConnectionClosed):
                    break
                except RuntimeError as exc:
                    # Uvicorn 0.21 / Starlette 0.27 can report a transport
                    # closure before the receiver has observed the disconnect.
                    if ("after sending 'websocket.close'" not in str(exc)
                            and 'once a close message has been sent' not in str(exc)):
                        raise
                    break
                last = signature
            await asyncio.sleep(1/manager.preview_fps)
    except (WebSocketDisconnect, asyncio.TimeoutError, ValueError):
        pass
    finally:
        if receiver:
            receiver.cancel()
            await asyncio.gather(receiver, return_exceptions=True)
        await asyncio.to_thread(manager.unsubscribe, cid, client)
        try:
            if (ws.client_state == WebSocketState.CONNECTED
                    and ws.application_state == WebSocketState.CONNECTED):
                await asyncio.wait_for(ws.close(), timeout=3)
        except (RuntimeError, WebSocketDisconnect, asyncio.TimeoutError, OSError, ConnectionClosed):
            pass


@router.post("/bridge/{camera_id}/frames")
async def bridge(camera_id: str, request: Request, authorization: str = Header(default="")):
    token = os.getenv("ROBOT_BRIDGE_TOKEN", "")
    if len(token)<32 or not hmac.compare_digest(authorization, "Bearer "+token):
        raise HTTPException(401, "边缘视频桥接身份无效")
    with manager.lock:
        source = manager.sources.get(camera_id)
        if not source or not source["enabled"] or source["sourceType"] != "udp-bridge":
            raise HTTPException(409, "摄像头未配置或未启用边缘视频桥接")
        last = manager.states.get(camera_id, {}).get("lastFrameAt")
        if last and time.time()-last < 1/manager.preview_fps:
            raise HTTPException(429, "桥接帧率超过预览限制")
    # Bounded streaming body read (including chunked requests).
    jpeg = bytearray()
    async for chunk in request.stream():
        jpeg.extend(chunk)
        if len(jpeg)>1024*1024:
            raise HTTPException(413, "JPEG 帧最大 1 MiB")
    if not jpeg.startswith(b"\xff\xd8"):
        raise HTTPException(400, "需要 JPEG 视频帧")
    frame = await asyncio.to_thread(cv2.imdecode, np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if frame is None or frame.shape[0]>1080 or frame.shape[1]>1920:
        raise HTTPException(400, "无效 JPEG 或分辨率超过 1920×1080")
    try:
        manager.push_bridge(camera_id, bytes(jpeg))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"accepted": True, "cameraId": camera_id, "receivedAt": time.time()}
