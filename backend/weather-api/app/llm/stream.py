"""Decode OpenAI chat events. Only completed calls can reach the tool registry."""
import json
import time

from .errors import AgentError


def read_events(response, deadline, on_text, limit):
    total = 0
    content = []
    calls = {}
    usage = {}
    finish = None
    complete = False
    private = False
    preview = ""
    for line in response.iter_lines(chunk_size=512):
        if time.monotonic() >= deadline:
            raise AgentError("timeout", "大模型请求超时，请稍后重试。", 504)
        total += len(line)
        if total > limit:
            raise AgentError("invalid_response", "模型返回内容过大。")
        if not line or line.startswith(b":") or not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()
        if payload == b"[DONE]":
            complete = True
            break
        event = json.loads(payload)
        if not isinstance(event, dict) or "error" in event:
            raise AgentError("upstream_unavailable", "模型输出中断，请稍后重试。", 503)
        if event.get("usage"):
            usage = event["usage"]
        for choice in event.get("choices", []):
            if choice.get("index", 0) != 0:
                continue
            delta = choice.get("delta") or {}
            for item in delta.get("tool_calls") or []:
                index = item["index"]
                if type(index) is not int or not 0 <= index < 8:
                    raise ValueError("tool index")
                call = calls.setdefault(index, {"id": "", "type": "function",
                                                "function": {"name": "", "arguments": ""}})
                if item.get("type", "function") not in (None, "function"):
                    raise ValueError("tool type")
                if item.get("id"):
                    if call["id"] and item["id"] != call["id"]:
                        raise ValueError("tool id")
                    call["id"] = item["id"]
                for key in ("name", "arguments"):
                    call["function"][key] += (item.get("function") or {}).get(key) or ""
            text = delta.get("content")
            if text:
                content.append(text)
                # Ignore separate reasoning fields and withhold tagged output,
                # JSON plans, fenced tool envelopes and all tool arguments.
                if "<" in text or calls or (not preview and text.lstrip().startswith(("{", "[", "\x60"))):
                    private = True
                if on_text and not private:
                    preview = (preview + text).lstrip()
                    if preview:
                        on_text(preview)
            finish = choice.get("finish_reason") or finish
    if not complete or not finish:
        raise AgentError("stream_incomplete", "模型流未完整结束，未执行未完成的工具调用。", 502)
    message = {"role": "assistant", "content": "".join(content)}
    if calls:
        message["tool_calls"] = [calls[i] for i in range(len(calls))]
    return {"choices": [{"message": message, "finish_reason": finish}], "usage": usage}
