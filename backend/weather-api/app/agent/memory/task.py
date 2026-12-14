"""Apply semantic task edits and record independently verified tool receipts."""
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Literal, get_args

from pydantic import BaseModel, Field, constr, root_validator

from app.llm.errors import AgentError
from .scope import CLOCK, conflict, validate_observation, validate_read


MEMORY_TOOL = "update_traffic_task"
RECALL_TOOL = "recall_traffic_context"
RECORD_VERSION = 1
Slot = Literal["goal", "devices", "events", "time", "comparison", "target", "constraints", "open_questions"]
Domain = Literal["general", "situation", "diagnostic", "investigation", "events", "simulation"]
Quote = constr(strict=True, strip_whitespace=True, min_length=1, max_length=280)
TOOL_DOMAINS = {
    "get_traffic_situation": "situation", "get_traffic_summary": "situation",
    "diagnose_traffic_pipeline": "diagnostic", "get_traffic_events": "events",
    "list_traffic_simulations": "simulation",
    "list_traffic_reconstructions": "simulation",
}
SCOPE_SLOTS = {"devices", "events", "time", "comparison", "target"}
MAX_ACTIVE_QUOTE_CHARS = 3600


class MemoryArguments(BaseModel):
    class Config:
        extra = "forbid"


class SlotEdit(MemoryArguments):
    slot: Slot
    operation: Literal["replace", "add", "remove", "clear"]
    quotes: list[Quote] = Field(default_factory=list, max_items=8, description=(
        "replace/add 引用本轮用户消息的连续原文；remove 引用当前任务已有的完整片段；clear 不传 quotes。"))

    @root_validator(skip_on_failure=True)
    def check_quotes(cls, values):
        if bool(values["quotes"]) == (values["operation"] == "clear"):
            raise ValueError("a clear edit must have no quotes; other edits require quotes")
        return values


class TaskUpdate(MemoryArguments):
    operation: Literal["continue", "switch", "new", "clear", "resume"]
    resume_from: constr(strict=True, regex=r"^[A-Za-z0-9_-]{1,80}$") | None = None
    execution: Literal["auto", "remember_only"] = "auto"
    domain: Domain
    keep: list[Slot] = Field(default_factory=list, max_items=8, description="仅 switch 使用，列出用户仍要沿用的字段。")
    edits: list[SlotEdit] = Field(default_factory=list, max_items=12)

    @root_validator(pre=True)
    def normalize_explicit_fields(cls, values):
        # Some gateways flatten task fields instead of returning edits. Accept
        # only unambiguous replacements, still subject to source verification.
        data = dict(values)
        edits = data.get("edits", [])
        if not isinstance(edits, list):
            return data
        edits = list(edits)
        for slot in get_args(Slot):
            if slot not in data:
                continue
            if any(isinstance(edit, dict) and edit.get("slot") == slot for edit in edits):
                raise ValueError("ambiguous task edit")
            quotes = data.pop(slot)
            edits.append({"slot": slot, "operation": "replace",
                          "quotes": [quotes] if isinstance(quotes, str) else quotes})
        return {**data, "edits": edits}

    @root_validator(skip_on_failure=True)
    def check_operation(cls, values):
        if bool(values.get("resume_from")) != (values["operation"] == "resume"):
            raise ValueError("resume requires an exact source message")
        if values["keep"] and values["operation"] not in {"switch", "continue"}:
            raise ValueError("keep requires an existing task")
        if values["edits"] and values["operation"] == "clear":
            raise ValueError("clear cannot contain edits")
        return values


class RecallQuery(MemoryArguments):
    query: constr(strict=True, strip_whitespace=True, min_length=2, max_length=160)
    keywords: list[constr(strict=True, strip_whitespace=True, min_length=2, max_length=40)] = Field(default_factory=list, max_items=4)


def _definition(name, schema, description):
    return {"type": "function", "function": {
        "name": name, "description": description, "parameters": schema.schema(),
    }}


TASK_DEFINITION = _definition(MEMORY_TOOL, TaskUpdate, (
    "在明确建立任务、纠正条件、换对象/话题、增加或取消约束时，更新本会话工作记忆。"
    "continue 保留未修改条件；switch 仅保留 keep；new 开独立任务；clear 结束任务。"
    "恢复旧任务用 resume，resume_from 填本会话历史消息编号。明确暂不查询或仅记录时 execution 填 remember_only，必须将待办目标逐字写入 goal。每轮最多一次成功更新，可与业务查询同轮提交。"
    "模糊指代先澄清。devices 只引用准确的单个设备名或编号，每台一项；保存用户原话；设备编号、绝对时间和查证结果来自业务工具。"))
RECALL_DEFINITION = _definition(RECALL_TOOL, RecallQuery, (
    "在本轮引用较早对话或当前上下文不足时，按关键词、对象名称、事件编号或消息编号找本会话原文。"
    "原句不确定时在 keywords 补充至多四个可能出现在原文的简短搜索词。"
    "提供完整的收据编号（消息编号:序号）可读取旧工具收据。历史回答和收据不能代替本轮需要的业务查询。"))


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _scope(name, args, result):
    if name == "get_traffic_situation":
        return {key: {"device": value["device"], "start": value["start"], "end": value["end"]}
                for key in ("primary", "comparison") if (value := result.get(key))}
    if name == "diagnose_traffic_pipeline":
        return {"devices": [{"id": item["id"], "name": item["name"]} for item in result["cameras"]],
                "start": result["start"], "end": result["end"], "historical": result["historical"],
                "focus": result["focus"], "target_class": result.get("target_class")}
    return {"filters": args, "since": result.get("since")}


def legacy_state(result, message_id, attachments):
    """Migrate only sources present on this turn, without inventing receipts."""
    events = {item["eventId"] for item in attachments if item.get("eventId")}
    if attachments:
        state = {"domain": "investigation", "attachments": {"ids": [item["id"] for item in attachments], "message_id": message_id}}
        if len(events) == 1:
            state["event"] = {"id": next(iter(events)), "message_id": message_id}
            if run_id := (result or {}).get("investigationRunId"):
                state["event"]["run_id"] = run_id
        return state
    for key, tool in (("situations", "get_traffic_situation"), ("trafficDiagnostics", "diagnose_traffic_pipeline")):
        if reports := (result or {}).get(key):
            return {"domain": TOOL_DOMAINS[tool], "scopes": [
                {"tool": tool, "message_id": message_id, "scope": _scope(tool, {}, report),
                 "checked_at": report.get("queriedAt") or report.get("checked_at")}
                for report in reports[:4]
            ]}
    return {}


def saved_record(result):
    record = (result or {}).get("_traffic_memory")
    return record if isinstance(record, dict) and record.get("version") == RECORD_VERSION else None


def _scope_anchors(scopes):
    anchors = {}
    for item in scopes:
        scope = item["scope"]
        primary = scope.get("primary", scope)
        source = {key: item[key] for key in ("message_id", "receipt_id", "checked_at") if key in item}
        devices = [primary["device"]] if "device" in primary else primary.get("devices", [])
        if event_id := primary.get("filters", {}).get("event_id"):
            anchors.setdefault("events", []).append({**source, "value": event_id})
        if device_id := primary.get("filters", {}).get("device_id"):
            devices = [{"id": device_id}]
        if devices:
            anchors.setdefault("devices", []).append({**source, "value": devices})
        if primary.get("start") and primary.get("end") and primary.get("historical", True):
            anchors.setdefault("time", []).append({**source, "value": {"start": primary["start"], "end": primary["end"]}})
        if comparison := scope.get("comparison"):
            anchors.setdefault("comparison", []).append({**source, "value": comparison})
        if target := primary.get("target_class"):
            anchors.setdefault("target", []).append({**source, "value": target})
    return anchors


@dataclass
class TurnMemory:
    message_id: str
    question: str
    as_of: str
    previous: dict
    summary: dict
    history: tuple
    recall: Callable[[str, list[str]], dict]
    attachments: tuple = ()
    restore: Callable | None = None
    resolve_device: Callable | None = None
    remember_only: bool = field(default=False, init=False)
    retrieved: list = field(default_factory=list, init=False)
    retrieval: dict = field(default_factory=dict, init=False)
    receipts: list = field(default_factory=list, init=False)
    state: dict = field(default_factory=dict, init=False)
    context_trace: dict | None = field(default=None, init=False)
    edited: bool = field(default=False, init=False)
    recalled: bool = field(default=False, init=False)
    recalled_sources: list = field(default_factory=list, init=False)
    cleared_slots: set = field(default_factory=set, init=False)
    time_changed: bool = field(default=False, init=False)

    def __post_init__(self):
        self.state = self.previous
        if self.attachments:
            binding = legacy_state(None, self.message_id, self.attachments)
            if binding["attachments"]["ids"] == self.previous.get("attachments", {}).get("ids"):
                self.state = {**self.previous, **binding}
            else:
                self.state = binding

    def apply(self, arguments):
        if self.edited:
            raise ValueError("one task edit per turn")
        update = TaskUpdate.parse_raw(arguments)
        source = self.state
        if update.operation == "resume":
            if self.attachments:
                raise ValueError("cannot resume a different task over bound evidence")
            source = self.restore(update.resume_from) if self.restore else None
            if not source or not source.get("domain") or source.get("attachments") or source.get("event"):
                raise ValueError("unknown task or requires original evidence")
        same_task = update.operation in {"continue", "resume"}
        if same_task and source.get("domain", update.domain) != update.domain:
            raise ValueError("a different domain requires new or switch")
        if self.attachments and (update.domain != "investigation" or update.operation == "clear"):
            raise ValueError("the current evidence binding requires an investigation task")
        if any(item["tool"] in TOOL_DOMAINS for item in self.receipts):
            raise ValueError("update scope before executing a business query")
        retained = source.get("fields", {})
        fields = dict(retained) if same_task else {key: retained[key] for key in update.keep if key in retained}
        for edit in update.edits:
            current = fields.get(edit.slot, [])
            if edit.operation in {"replace", "add"}:
                if any(quote not in self.question for quote in edit.quotes):
                    raise ValueError("a quote was not found in the current question")
                indices = {item["quote"]: item for item in current} if edit.operation == "add" else {}
                for quote in edit.quotes:
                    start = self.question.index(quote)
                    indices[quote] = {"quote": quote, "message_id": self.message_id,
                                      "start": start, "end": start + len(quote), "as_of": self.as_of}
                if len(indices) > 8:
                    raise ValueError("too many active quotes in a field")
                fields[edit.slot] = list(indices.values())
            elif edit.operation == "remove":
                if set(edit.quotes) - {item["quote"] for item in current}:
                    raise ValueError("a removed quote is not an active value")
                fields[edit.slot] = [item for item in current if item["quote"] not in edit.quotes]
            else:
                fields.pop(edit.slot, None)
        if sum(len(item["quote"]) for values in fields.values() for item in values) > MAX_ACTIVE_QUOTE_CHARS:
            raise ValueError("the active task exceeds the quote limit")

        state = dict(source) if same_task else {}
        changed = {edit.slot for edit in update.edits}
        if not same_task or changed & SCOPE_SLOTS:
            state.pop("scopes", None)
            anchors = {**source.get("scope_anchors", {}), **_scope_anchors(source.get("scopes", []))}
            preserved = SCOPE_SLOTS if same_task else set(update.keep)
            anchors = {slot: value for slot, value in anchors.items() if slot in preserved - changed}
            if anchors:
                state["scope_anchors"] = anchors
            else:
                state.pop("scope_anchors", None)
        if any(edit.slot == "events" for edit in update.edits):
            state.pop("event", None)
        if self.attachments:
            binding = legacy_state(None, self.message_id, self.attachments)
            if binding.get("event") and "events" in changed:
                raise ValueError("cannot change the bound event through a task edit")
            state.update(binding)
        if update.operation != "clear":
            state.update(domain=update.domain, fields={key: value for key, value in fields.items() if value})
            state.setdefault("opened_from", self.message_id)
        if update.operation == "resume":
            state["resumed_from"] = update.resume_from
        cleared = set(source.get("cleared", []))
        if not same_task:
            cleared.intersection_update(update.keep)
        cleared.difference_update(changed)
        self.cleared_slots = {edit.slot for edit in update.edits
                              if edit.operation in {"clear", "remove"} and not fields.get(edit.slot)}
        cleared.update(self.cleared_slots)
        if (update.operation == "switch" and update.domain == "situation"
                and "comparison" not in set(update.keep) | changed):
            cleared.add("comparison")
        if cleared:
            state["cleared"] = sorted(cleared)
        else:
            state.pop("cleared", None)
        if (update.execution == "remember_only" and update.operation in {"switch", "new", "continue"}
                and not fields.get("goal")):
            # Preserve the request without making up a semantic field or losing
            # its unparsed intent when a small model extracts only the device.
            state["pending_request"] = {"message_id": self.message_id, "quote": self.question,
                                        "start": 0, "end": len(self.question), "as_of": self.as_of}
        elif "goal" in changed:
            state.pop("pending_request", None)
        self.state = state
        self.time_changed = "time" in changed
        self.remember_only = update.execution == "remember_only" or update.operation == "clear"
        self.edited = True
        return self.state

    def run_recall(self, arguments):
        if self.recalled:
            raise ValueError("one history lookup per turn")
        query = RecallQuery.parse_raw(arguments)
        self.recalled = True
        result = self.recall(query.query, query.keywords)
        self.recalled_sources = [
            {key: item[key] for key in ("message_id", "role", "start", "end", "source_sha256")}
            for item in result.get("history", [])
        ] + [{"receipt_id": item["id"]} for item in result.get("receipts", [])]
        return result

    def validate_scope(self, tool, arguments):
        if self.remember_only:
            conflict("本轮只记录任务，不查询业务数据。")
        if tool not in TOOL_DOMAINS or not isinstance(arguments, str) or len(arguments) > 4096:
            return
        try:
            args = json.loads(arguments)
        except ValueError:
            return  # Business schema validation will reject it.
        anchors = {**self.state.get("scope_anchors", {}), **_scope_anchors(self.state.get("scopes", []))}
        validate_read(self.state, anchors, tool, args, self.resolve_device)

    def confirmation(self):
        if not self.state.get("domain"):
            return "已结束当前任务，原有条件不再沿用。"
        labels = {"goal": "目标", "devices": "设备", "time": "时间", "comparison": "对照",
                  "constraints": "约束", "target": "对象", "events": "事件", "open_questions": "待确认"}
        lines = ["已记录任务条件，本轮没有查询业务数据。"]
        for slot, items in self.state.get("fields", {}).items():
            lines.append(labels[slot] + "为「" + "」、「".join(item["quote"] for item in items) + "」。")
        if self.state.get("pending_request"):
            lines.append("待办原文为「" + self.state["pending_request"]["quote"] + "」。")
        if self.cleared_slots:
            lines.append("已清除" + "、".join(labels[key] for key in sorted(self.cleared_slots)) + "条件。")
        return "\n".join(lines)

    def add_receipt(self, name, arguments, content):
        self.validate_scope(name, arguments)
        args, result = json.loads(arguments), json.loads(content)
        validate_observation(name, args, result, self.resolve_device)
        receipt_id = f"{self.message_id}:{len(self.receipts) + 1}"
        receipt = {"id": receipt_id, "tool": name, "arguments": args, "result": result,
                   "checked_at": result.get("queriedAt") or result.get("checked_at") or datetime.now(timezone.utc).isoformat()}
        self.receipts.append(receipt)
        return encode({**result, "receipt_id": receipt_id})

    def record(self):
        state = dict(self.state)
        relevant = [item for item in self.receipts if item["tool"] in TOOL_DOMAINS]
        if relevant and not self.edited and not self.attachments:
            domain = TOOL_DOMAINS[relevant[0]["tool"]]
            if state.get("domain") != domain:
                state = {"domain": domain, "opened_from": self.message_id}
        active = [item for item in relevant if TOOL_DOMAINS[item["tool"]] == state.get("domain")]
        if active:
            scopes = [{"tool": item["tool"], "message_id": self.message_id, "receipt_id": item["id"],
                       "checked_at": item["checked_at"], "scope": _scope(item["tool"], item["arguments"], item["result"])}
                      for item in active]
            if not self.edited:
                changed = _changed_slots(state.get("scopes", []), scopes)
                if changed and "fields" in state:
                    state["fields"] = {key: value for key, value in state["fields"].items() if key not in changed}
            state.pop("pending_request", None)
            state["scopes"] = scopes
            state.pop("scope_anchors", None)
        if state != self.previous or self.edited:
            state["revision"] = self.previous.get("revision", 0) + 1
            state["updated_from"] = self.message_id
        context = {**self.context_trace, "recalled_sources": self.recalled_sources} if self.context_trace else None
        return {"version": RECORD_VERSION, "task": state, "receipts": list(self.receipts), "context": context}

    def verified_time_reply(self, text):
        """Treat unqueried clock times as suggestions, never confirmed scope."""
        values = self.state.get("fields", {}).get("time", [])
        if not self.time_changed or not values:
            return text
        original = "、".join(item["quote"] for item in values)
        stated = {(int(hour), int(minute)) for hour, minute in CLOCK.findall(self.question + "\n" + original)}
        generated = {(int(hour), int(minute)) for hour, minute in CLOCK.findall(text)}
        if generated <= stated:
            return text
        reminder = "已取消对照。" if "comparison" in self.cleared_slots else ""
        return f"已将时间条件更新为「{original}」。{reminder}具体起止时间仍待确认。"


def _changed_slots(previous, current):
    if not previous:
        return set()

    def values(scopes):
        fields = {key: set() for key in SCOPE_SLOTS}
        for item in scopes:
            scope = item["scope"]
            main = scope.get("primary", scope)
            devices = [main["device"]] if "device" in main else main.get("devices", [])
            fields["devices"].update(device["id"] for device in devices)
            if main.get("start") and main.get("end"):
                fields["time"].add((main["start"], main["end"]))
            if comparison := scope.get("comparison"):
                fields["comparison"].add(encode(comparison))
            if target := main.get("target_class"):
                fields["target"].add(target)
            if args := scope.get("filters"):
                fields["events"].add(args.get("event_id"))
                fields["devices"].add(args.get("device_id"))
                fields["time"].add((args.get("hours"), args.get("minutes")))
        return fields

    old, new = values(previous), values(current)
    return {key for key in old if old[key] != new[key]}


def memory_tool_result(memory, name, arguments):
    try:
        if not isinstance(arguments, str) or len(arguments) > 4096:
            raise ValueError("invalid arguments")
        if name == MEMORY_TOOL:
            return encode({"task": memory.apply(arguments), "source": "current_user_message"})
        return encode({**memory.run_recall(arguments), "source": "archival_conversation"})
    except (ValueError, TypeError):
        guidance = ("请先更新再查询。恢复任务需提供有效 resume_from，复核需重新绑定证据。请按 operation、domain、keep、edits 提交。每项 edit 使用 slot、operation、quotes；"
                    "新增引文必须逐字出自本轮，清除字段用 clear 且省略 quotes。")
        return encode({"error": "invalid_memory_arguments", "message": guidance if name == MEMORY_TOOL else "请提供受控长度的搜索词。"})
    except AgentError as exc:
        return encode({"error": exc.code, "message": exc.message})


def decode_memory_envelope(text, permitted, call_id):
    """Accept an exact typed memory envelope from text-only gateway parsers."""
    if text.startswith("<tool_call>") and text.endswith("</tool_call>"):
        text = text[len("<tool_call>"):-len("</tool_call>")].strip()
    elif text.startswith("```json\n") and text.endswith("```"):
        text = text[len("```json\n"):-3].strip()
    if not text.startswith("{") or len(text) > 5000:
        return None
    try:
        entry = json.loads(text)
    except ValueError:
        return None
    if not isinstance(entry, dict) or set(entry) != {"name", "arguments"} or entry["name"] not in permitted:
        return None
    arguments = entry["arguments"]
    try:
        arguments = arguments if isinstance(arguments, str) else encode(arguments)
    except (ValueError, TypeError):
        return None
    return {"id": call_id, "type": "function", "function": {"name": entry["name"], "arguments": arguments}}
