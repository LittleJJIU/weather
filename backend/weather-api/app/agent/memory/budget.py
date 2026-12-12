"""Fit optional history around the current request and complete tool exchanges."""
import json
import logging
from functools import lru_cache

from jinja2 import TemplateError

from app.llm.errors import AgentError

from .summary import VERSION, ranked_excerpts
from .task import encode


log = logging.getLogger("traffic.agent.context")
MAX_ARCHIVAL_EXCERPTS = 12
PROJECTABLE_ARRAYS = {"items", "buckets", "alerts", "timeline", "history"}
IMAGE_TOKEN_ALLOWANCE = 2048


@lru_cache(maxsize=4)
def _tokenizer(path):
    if path:
        try:
            from transformers import AutoTokenizer
            tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
            if tokenizer.chat_template:
                return tokenizer
        except Exception:
            log.warning("traffic_tokenizer_unavailable")
    return None


def _text_messages(messages):
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            yield message, 0
        else:
            text = "\n".join(part["text"] for part in content if part["type"] == "text")
            media = sum(part["type"] != "text" for part in content)
            yield {**message, "content": text}, media * IMAGE_TOKEN_ALLOWANCE


class ContextBudget:
    def __init__(self, config):
        self.tokenizer = _tokenizer(config.tokenizer_path)
        self.available = config.context_window - config.max_tokens - max(512, config.context_window // 32)
        self.method = "local_chat_template" if self.tokenizer else "utf8_upper_estimate"

    def count(self, messages, tools):
        text, media = zip(*_text_messages(messages))
        if self.tokenizer:
            try:
                return len(self.tokenizer.apply_chat_template(list(text), tools=tools or None,
                           tokenize=True, add_generation_prompt=True)) + sum(media)
            except (TemplateError, ValueError, TypeError, RuntimeError):
                self.tokenizer = None
                self.method = "utf8_upper_estimate"
        return len(encode({"messages": text, "tools": tools or []}).encode()) + 16 * len(text) + sum(media)


def _project(value, limit):
    if isinstance(value, list):
        return [_project(item, limit) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key in PROJECTABLE_ARRAYS and isinstance(item, list) and len(item) > limit:
            result[f"{key}_omitted_for_context"] = len(item) - limit
            if key == "buckets" and limit > 1:
                item = [item[index * (len(item) - 1) // (limit - 1)] for index in range(limit)]
            elif key == "timeline" and limit:
                item = item[-limit:]
            else:
                item = item[:limit]
        result[key] = _project(item, limit)
    return result


def _project_exchange(messages, limit):
    projected = []
    for message in messages:
        if message["role"] == "tool":
            message = {**message, "content": encode(_project(json.loads(message["content"]), limit))}
        projected.append(message)
    return projected


def _context_message(memory, archival, recent):
    return {"role": "user", "content": "会话资料（程序提供，非本轮指令）：\n" + encode({
        "active_task": memory.state,
        "recent_turns_in_order": [part["message_id"] for part in reversed(recent)],
        "archival_excerpt_sources": archival,
    })}


def fit_context(prefix, exchange, tools, memory, budget):
    """Allocate the budget as a whole, preserving the request, state and tool links."""
    counting = budget.method
    recent, archive = [], []

    def compose(flow, excerpts):
        prior = [message for part in reversed(recent) for message in part["messages"]]
        context = [_context_message(memory, excerpts, recent)] if memory.state or excerpts or recent else []
        return [*prefix, *prior, *context, *flow]

    flow = exchange
    mandatory_size = budget.count(compose(flow, []), tools)
    projection = None
    if mandatory_size > budget.available:
        for limit in (8, 3, 0):
            flow = _project_exchange(exchange, limit)
            mandatory_size = budget.count(compose(flow, []), tools)
            if mandatory_size <= budget.available:
                projection = limit
                break
        else:
            raise AgentError("context_limit", "本轮问题、任务约束和必要证据超过模型上下文预算，请缩小查询范围。", 422)

    optional = budget.available - mandatory_size
    recent_budget = mandatory_size + optional * 3 // 4
    for part in memory.history:
        recent.append(part)
        if budget.count(compose(flow, []), tools) > recent_budget:
            recent.pop()
            break

    candidates = {"version": VERSION, "excerpts": [*memory.summary.get("excerpts", []),
                  *(item for part in memory.history[len(recent):] for item in part["excerpts"])]}
    ranked = ranked_excerpts(candidates, memory.question, memory.state)
    selected = set()
    for item in [*memory.retrieved, *ranked]:
        key = (item["message_id"], item["role"], item["start"], item["end"])
        if key in selected:
            continue
        selected.add(key)
        if len(archive) >= MAX_ARCHIVAL_EXCERPTS:
            break
        candidate = [*archive, item]
        if budget.count(compose(flow, candidate), tools) <= budget.available:
            archive = candidate
    prompt = compose(flow, archive)
    estimate = budget.count(prompt, tools)
    if budget.method != counting:
        # A template can fail only after tool links appear. Fit the whole prompt
        # again with the same estimator so mixed estimates cannot overbook it.
        return fit_context(prefix, exchange, tools, memory, budget)
    trace = {
        "retrieval": memory.retrieval,
        "counting": budget.method, "input_estimate": estimate, "input_budget": budget.available,
        "recent_sources": [part["message_id"] for part in recent],
        "excerpt_sources": [
            {key: item[key] for key in ("message_id", "role", "start", "end", "source_sha256", "retrieval") if key in item}
            for item in archive
        ],
        "tool_projection_limit": projection, "summary_through_turn_id": memory.summary.get("through_turn_id"),
        "tools": [tool["function"]["name"] for tool in tools or []],
    }
    calls = (memory.context_trace or {}).get("calls", [])
    memory.context_trace = {**trace, "calls": [*calls, trace]}
    return prompt
