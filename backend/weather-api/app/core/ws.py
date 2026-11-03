"""Independent WebSocket senders with a bounded latest-frame mailbox."""
import asyncio
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from fastapi import WebSocket


@dataclass
class _Client:
    pending: OrderedDict = field(default_factory=OrderedDict)
    sender: Optional[asyncio.Task] = None
    sequence: int = 0


class ConnectionManager:
    MAX_PENDING = 256
    MAX_EVENTS = 100
    SEND_TIMEOUT_SECONDS = 5

    def __init__(self):
        self.active_connections: List[WebSocket] = []
        self._clients: Dict[WebSocket, _Client] = {}
        self._handoff_lock = threading.Lock()
        self._handoff = OrderedDict()
        self._handoff_scheduled = False

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        self._clients[websocket] = _Client()

    def disconnect(self, websocket: WebSocket):
        state = self._clients.pop(websocket, None)
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        if state:
            state.pending.clear()
            if state.sender and state.sender is not asyncio.current_task():
                state.sender.cancel()

    def _merge_events(self, previous, latest):
        # Replacing a video frame must not discard alerts carried by it.
        events = OrderedDict()
        for event in previous.get("latest_events", []) + latest.get("latest_events", []):
            key = str(event.get("id")) if event.get("id") is not None else repr(event)
            events[key] = event
        return dict(latest, latest_events=list(events.values())[-self.MAX_EVENTS:])

    def broadcast_threadsafe(self, message, loop):
        """Coalesce frames before scheduling onto a temporarily busy event loop."""
        with self._handoff_lock:
            key = ("frame", str(message["cam_id"])) if message.get("type") == "frame_update" else object()
            previous = self._handoff.get(key)
            self._handoff[key] = self._merge_events(previous, message) if previous else message
            while len(self._handoff) > self.MAX_PENDING:
                self._handoff.popitem(last=False)
            if not self._handoff_scheduled:
                self._handoff_scheduled = True
                try:
                    loop.call_soon_threadsafe(self._start_flush)
                except RuntimeError:
                    self._handoff_scheduled = False
                    self._handoff.clear()

    def _start_flush(self):
        with self._handoff_lock:
            messages = list(self._handoff.values())
            self._handoff.clear()
            self._handoff_scheduled = False
        asyncio.create_task(self._broadcast_batch(messages))

    async def _broadcast_batch(self, messages):
        for message in messages:
            await self.broadcast(message)

    async def broadcast(self, message: dict):
        for connection, state in list(self._clients.items()):
            if message.get("type") == "frame_update" and message.get("cam_id") is not None:
                key = ("frame", str(message["cam_id"]))
                previous = state.pending.get(key)
                outgoing = self._merge_events(previous, message) if previous else message
            else:
                state.sequence += 1
                key, outgoing = ("message", state.sequence), message
            state.pending[key] = outgoing
            while len(state.pending) > self.MAX_PENDING:
                state.pending.popitem(last=False)
            if state.sender is None or state.sender.done():
                state.sender = asyncio.create_task(self._drain(connection, state))

    async def _drain(self, connection, state):
        try:
            while state.pending and self._clients.get(connection) is state:
                _, message = state.pending.popitem(last=False)
                await asyncio.wait_for(connection.send_json(message), timeout=self.SEND_TIMEOUT_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception:
            self.disconnect(connection)
            try:
                await asyncio.wait_for(connection.close(code=1011), timeout=1)
            except Exception:
                pass


manager = ConnectionManager()
