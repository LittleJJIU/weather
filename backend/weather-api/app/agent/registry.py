"""Tools receive trusted server context; model arguments never grant access."""
import json
import logging
import time
from dataclasses import dataclass
from typing import Callable, FrozenSet, Optional, Type

from pydantic import BaseModel, ValidationError

from app.llm.errors import AgentError
from app.services.event_simulation.contracts import RECONSTRUCTION_ROLES

audit = logging.getLogger("uvicorn.error.agent.audit")


def traffic_permissions(role):
    permissions = {"traffic.read"}
    if role in RECONSTRUCTION_ROLES:
        permissions.add("traffic.reconstructions.read")
    return frozenset(permissions)


@dataclass(frozen=True)
class ToolContext:
    user_id: int
    permissions: FrozenSet[str]
    request_id: str
    allow_diagnostic_visual: bool = True
    browser_frames: tuple = ()


@dataclass(frozen=True)
class ToolOutput:
    data: dict
    jpeg: Optional[bytes] = None


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    arguments: Type[BaseModel]
    permission: str
    handler: Callable


class ToolRegistry:
    def __init__(self, *, resolve_device=None):
        self._tools = {}
        self.resolve_device = resolve_device

    def register(self, tool: Tool):
        if tool.name in self._tools:
            raise ValueError("Duplicate tool name")
        self._tools[tool.name] = tool

    def definitions(self, context):
        return [{"type": "function", "function": {
            "name": tool.name, "description": tool.description,
            "parameters": tool.arguments.schema(),
        }} for tool in self._tools.values() if tool.permission in context.permissions]

    def execute(self, name, arguments, context, *, deadline):
        return self.execute_with_media(name, arguments, context, deadline=deadline)[0]

    def execute_with_media(self, name, arguments, context, *, deadline):
        started = time.monotonic()
        outcome = "ok"
        # Unknown model-provided names are never written to logs.
        tool = self._tools.get(name)
        try:
            if tool is None:
                raise AgentError("unknown_tool", "模型请求了未注册的工具。")
            if tool.permission not in context.permissions:
                raise AgentError("permission_denied", "没有访问该业务数据的权限。", 403)
            if started >= deadline:
                raise AgentError("timeout", "业务数据查询超时。", 504)
            if not isinstance(arguments, str) or len(arguments) > 4096:
                raise ValueError("arguments")
            args = tool.arguments.parse_raw(arguments)
            result = tool.handler(args, context)
            if time.monotonic() >= deadline:
                raise AgentError("timeout", "业务数据查询超时。", 504)
            output = result if isinstance(result, ToolOutput) else ToolOutput(result)
            encoded = json.dumps(output.data, ensure_ascii=False, allow_nan=False)
            if len(encoded.encode("utf-8")) > 24000:
                raise AgentError("tool_result_limit", "查询结果过大，请缩小查询范围。")
            return encoded, output.jpeg
        except AgentError as exc:
            outcome = exc.code
            raise
        except (ValueError, ValidationError, TypeError):
            outcome = "invalid_tool_arguments"
            raise AgentError(outcome, "暂时无法核对查询条件，请补充想查看的对象或操作。") from None
        except Exception:
            outcome = "tool_unavailable"
            raise AgentError(outcome, "业务数据暂时无法查询，请检查数据库服务。", 503) from None
        finally:
            audit.info("tool user_id=%s request_id=%s tool=%s permission=%s outcome=%s duration_ms=%s",
                       context.user_id, context.request_id, tool.name if tool else "unregistered",
                       tool.permission if tool else "none", outcome, int((time.monotonic() - started) * 1000))
