"""Bound model-proposed tools and gate business reads on a valid task edit."""
import json
from dataclasses import dataclass, field

from app.llm.errors import AgentError
from .memory.scope import conflict
from .memory.task import MEMORY_TOOL, RECALL_TOOL, memory_tool_result


def compact_schema(value):
    """Drop generated schema labels, retaining types, refs and validation rules."""
    if isinstance(value, dict):
        return {key: compact_schema(item) for key, item in value.items()
                if not (key == "title" and isinstance(item, str))}
    if isinstance(value, list):
        return [compact_schema(item) for item in value]
    return value


@dataclass
class ToolPlan:
    remaining: int
    identifiers: set = field(default_factory=set)
    invalid_edit: bool = False
    conflicts: dict = field(default_factory=dict)

    def available(self, definitions, memory):
        hidden = set()
        if memory:
            if memory.edited:
                hidden.add(MEMORY_TOOL)
            if memory.recalled:
                hidden.add(RECALL_TOOL)
        if self.remaining == 0:
            return []
        return [tool for tool in definitions if tool["function"]["name"] not in hidden]

    def accept(self, calls, available):
        if not available or not isinstance(calls, list) or len(calls) > self.remaining + 2:
            raise AgentError("tool_limit", "工具调用达到本次请求上限，请缩小问题范围。")
        allowed = {tool["function"]["name"] for tool in available}
        clean = []
        for call in calls:
            if not isinstance(call, dict):
                raise AgentError("invalid_response", "模型工具调用格式无效。")
            ident, function = call.get("id"), call.get("function")
            if (call.get("type") != "function" or not isinstance(ident, str)
                    or not 1 <= len(ident) <= 128 or ident in self.identifiers
                    or not isinstance(function, dict) or not isinstance(function.get("name"), str)):
                raise AgentError("invalid_response", "模型工具调用格式无效。")
            name = function["name"]
            if name not in allowed:
                raise AgentError("unknown_tool", "模型请求了本轮不可用的工具。")
            self.identifiers.add(ident)
            clean.append({"id": ident, "type": "function",
                          "function": {"name": name, "arguments": function.get("arguments")}})
        names = [call["function"]["name"] for call in clean]
        memory = (MEMORY_TOOL, RECALL_TOOL)
        self.remaining -= sum(name not in memory for name in names)
        if self.remaining < 0 or any(names.count(name) > 1 for name in memory):
            raise AgentError("tool_limit", "工具调用达到本次请求上限，请缩小问题范围。")
        return clean

    def apply_memory(self, calls, memory):
        results = {}
        for call in calls:
            function = call["function"]
            name = function["name"]
            if name in (MEMORY_TOOL, RECALL_TOOL):
                data = memory_tool_result(memory, name, function["arguments"])
                results[call["id"]] = data
                if name == MEMORY_TOOL:
                    self.invalid_edit = "error" in json.loads(data)
                    if not self.invalid_edit:
                        self.conflicts.clear()
        return results

    def check_read(self, memory, name, arguments):
        if self.invalid_edit:
            conflict("任务修改未通过，已暂停同批查询。")
        if memory:
            memory.validate_scope(name, arguments)

    def resolved(self, name):
        self.conflicts.pop(name, None)

    @property
    def unresolved(self):
        return self.invalid_edit or bool(self.conflicts)

    def clarification(self):
        if self.invalid_edit:
            return "未能核对任务变更，原有条件已保留。请确认要修改的条件和需要沿用的范围。"
        return next(iter(self.conflicts.values())).split(" 请按")[0] + " 请确认要查询的对象和时间范围。"
