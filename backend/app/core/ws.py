from typing import List, Dict
from fastapi import WebSocket

class ConnectionManager:
    def __init__(self):
        # Active connections: list of websockets
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        print(f"Client connected. Total: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            print(f"Client disconnected. Total: {len(self.active_connections)}")

    async def broadcast(self, message: dict):
        """
        Broadcast JSON message to all connected clients.
        """
        import json
        # Silent failure if send fails (client disconnect race condition)
        to_remove = []
        for connection in self.active_connections:
            try:
                await connection.send_json(message)
                # print(f"DEBUG: Sent to client") 
            except Exception as e:
                # print(f"WS Send Error: {e}")
                to_remove.append(connection)
        
        for c in to_remove:
            self.disconnect(c)

manager = ConnectionManager()
