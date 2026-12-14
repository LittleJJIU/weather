"""Per-turn inference policy. The model can request more reasoning before any reads."""
from copy import copy
from dataclasses import replace
import json
import time

from app.llm.capacity import resolve_capacity
from app.llm.errors import AgentError
from .memory.budget import ContextBudget, fit_context


DEEP_TOOL = "request_deeper_analysis"
DEEP_DEFINITION = {"type": "function", "function": {
    "name": DEEP_TOOL,
    "description": "仅当复杂推理、因果分析或多条件综合需要更多思考时，单独调用一次以切换深度分析。普通查询直接使用业务工具。",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}}


def _escalation(message):
    calls = message.get("tool_calls")
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
        return False
    fn = calls[0].get("function")
    if not isinstance(fn, dict) or fn.get("name") != DEEP_TOOL:
        return False
    try:
        return json.loads(fn.get("arguments")) == {}
    except (ValueError, TypeError):
        return False


class Inference:
    def __init__(self, client, request):
        self.client = client
        self.config = resolve_capacity(client.config)
        self.model = self.config.model
        self.mode = request.reasoningMode
        self.memory = request._memory
        self.live = request._live
        self.deep = (self.mode == "deep" or bool(request.attachmentIds)
                     or (self.mode == "auto" and not self.config.adaptive))
        self.streaming = self.config.stream_enabled and self.live is not None

    def options(self):
        if self.deep:
            return self.config
        if self.config.fast_model and self.config.fast_model != self.config.model:
            return resolve_capacity(replace(self.config, model=self.config.fast_model,
                                            tokenizer_path="", thinking_token_budget=0,
                                            context_window=32768 if self.config.auto_window else self.config.context_window))
        quick = self.config.quick_thinking if self.config.thinking_token_budget else 0
        if self.mode == "auto" and self.memory and self.memory.previous and not self.memory.receipts:
            quick *= 2
        return replace(self.config, thinking_token_budget=min(quick, self.config.thinking_token_budget or quick,
                                                               self.config.max_tokens - 1))

    def complete(self, messages, prefix_size, tools, deadline, *, private=False):
        while True:
            config = self.options()
            self.model = config.model
            allow_deeper = self.mode == "auto" and not self.deep and bool(tools)
            available = [*tools, DEEP_DEFINITION] if allow_deeper else tools
            prompt = messages
            if not self.deep:
                instruction = "默认先给简短结论和必要依据，不复述问题或整张卡片。用户要求展开时可详述。仅需查询数据或排障建议时使用 direct_answer=true。"
                if allow_deeper:
                    instruction += "复杂分析可先单独调用 request_deeper_analysis。"
                prompt = [{**messages[0], "content": messages[0]["content"] + "\n" + instruction}, *messages[1:]]
            trace = {}
            if self.memory:
                try:
                    prompt = fit_context(prompt[:prefix_size], prompt[prefix_size:], available,
                                         self.memory, ContextBudget(config))
                except AgentError as exc:
                    # A smaller gateway window can leave too little space for the full
                    # question plus tool schemas. Rebalance locally before inference.
                    if exc.code != "context_limit" or config.max_tokens < 2048:
                        raise
                    output = config.max_tokens // 2
                    config = replace(config, max_tokens=output,
                                     thinking_token_budget=min(config.thinking_token_budget, output // 2))
                    prompt = fit_context(prompt[:prefix_size], prompt[prefix_size:], available,
                                         self.memory, ContextBudget(config))
                trace = self.memory.context_trace["calls"][-1]
                trace.update(model=config.model, mode="deep" if self.deep else "fast",
                             thinking_budget=config.thinking_token_budget, context_window=config.context_window,
                             output_budget=config.max_tokens)
            if self.live:
                stage = "answer" if self.memory and self.memory.receipts else "planning"
                self.live.step("deep" if self.deep else stage)
            client = self.client
            if config != client.config:
                client = copy(client)
                client.config = config
            stream = self.streaming and not private
            options = {"on_text": self.live.preview} if stream else {}
            started = time.monotonic()
            try:
                result = client.complete(prompt, deadline=deadline, tools=available, **options)
            except AgentError as exc:
                trace["error"] = exc.code
                if time.monotonic() + 5 >= deadline:
                    raise
                if stream and exc.code in {"upstream_input_rejected", "stream_incomplete"}:
                    self.streaming = False
                    self.live.preview("")
                    continue
                if not self.deep and (exc.code == "output_limit" or (
                        self.model != self.config.model and exc.code in {
                            "upstream_input_rejected", "upstream_unavailable", "invalid_response", "connection_failed"})):
                    self.deep = True
                    continue
                raise
            finally:
                trace["duration_ms"] = int((time.monotonic() - started) * 1000)
            if result.get("_usage"):
                trace["usage"] = result["_usage"]
            if allow_deeper and _escalation(result):
                trace["escalated"] = True
                self.deep = True
                continue
            return result
