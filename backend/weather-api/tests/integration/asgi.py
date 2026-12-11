"""Exercise FastAPI routes in-process with the standard ASGI protocol."""
import asyncio
import json


async def request(app, method, path, payload=None):
    path, _, query = path.partition("?")
    data = json.dumps(payload or {}).encode()
    sent = False
    messages = []

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": data, "more_body": False}
        await asyncio.Future()

    async def send(message):
        messages.append(message)

    await app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
               "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query.encode(), "root_path": "",
               "headers": [(b"content-type", b"application/json")],
               "client": ("127.0.0.1", 1), "server": ("test", 80)}, receive, send)
    status = next(message["status"] for message in messages if message["type"] == "http.response.start")
    body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
    return status, body
