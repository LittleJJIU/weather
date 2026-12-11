"""Independent WebSocket senders with a bounded latest-frame mailbox."""
import asyncio
import threading
import time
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
        self._preview_receipts = OrderedDict()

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
                    return False
            return True

    def preview_receipt(self, camera_id, generation):
        with self._handoff_lock:
            receipt = self._preview_receipts.get((camera_id, generation), {})
            return dict(receipt)

    def _record_preview(self, message, outcome, subscribers=None):
        generation = message.get("stream_generation")
        if message.get("type") != "frame_update" or not generation:
            return
        key = (str(message["cam_id"]), generation)
        receipt = {"at": time.time(), "frame_id": message["frame_id"], "captured_at": message["timestamp"]}
        if subscribers is not None:
            receipt["subscribers"] = subscribers
        with self._handoff_lock:
            self._preview_receipts.setdefault(key, {})[outcome] = receipt
            self._preview_receipts.move_to_end(key)
            while len(self._preview_receipts) > self.MAX_PENDING:
                self._preview_receipts.popitem(last=False)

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
        self._record_preview(message, "dispatch", len(self._clients))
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
        message = {}
        try:
            while state.pending and self._clients.get(connection) is state:
                _, message = state.pending.popitem(last=False)
                await asyncio.wait_for(connection.send_json(message), timeout=self.SEND_TIMEOUT_SECONDS)
                self._record_preview(message, "sent")
        except asyncio.CancelledError:
            raise
        except Exception:
            self._record_preview(message, "send_failed")
            self.disconnect(connection)
            try:
                await asyncio.wait_for(connection.close(code=1011), timeout=1)
            except Exception:
                pass


manager = ConnectionManager()
