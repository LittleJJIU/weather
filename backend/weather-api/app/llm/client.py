"""No SDK dependency, no proxy inheritance, no redirects or automatic retries."""
import json
import logging
import re
import time

import requests
from urllib3.exceptions import ReadTimeoutError

from .errors import AgentError
from .stream import read_events

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
audit = logging.getLogger("traffic.agent.llm")


def _token_count(value):
    return value if type(value) is int and 0 <= value <= 1_000_000 else None


def final_answer_text(message):
    """Extract only user-visible text, including unparsed reasoning fallbacks."""
    content = message.get("content")
    if not isinstance(content, str):
        return ""
    if "<think>" in content:
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL)
        content = content.split("<think>", 1)[0]
    elif "</think>" in content:
        content = content.rsplit("</think>", 1)[-1]
    return content.strip()


class LLMClient:
    def __init__(self, config, session_factory=requests.Session):
        self.config = config
        self.session_factory = session_factory

    def complete(self, messages, *, deadline, tools=None, media_options=None, on_text=None):
        self.config.require_enabled()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AgentError("timeout", "大模型请求超时，请稍后重试。", 504)
        payload = {"model": self.config.model, "messages": messages,
                   "max_tokens": self.config.max_tokens, "stream": False}
        if on_text is not None and self.config.stream_enabled:
            payload.update(stream=True, stream_options={"include_usage": True})
        if self.config.thinking_token_budget:
            payload["thinking_token_budget"] = self.config.thinking_token_budget
        if tools:
            payload.update(tools=tools, tool_choice="auto")
        if media_options:
            # Constructed only by the trusted media adapter, never a chat field.
            if set(media_options) - {"mm_processor_kwargs", "media_io_kwargs"}:
                raise AgentError("invalid_media_options", "视频处理参数无效。", 500)
            payload.update(media_options)
        try:
            with self.session_factory() as session:
                session.trust_env = False
                with session.post(
                    self.config.base_url + "/chat/completions", json=payload,
                    headers={"Authorization": "Bearer " + self.config.api_key},
                    timeout=(min(5, remaining), remaining), allow_redirects=False, stream=True,
                ) as response:
                    self._check_status(response.status_code)
                    if payload["stream"] and "text/event-stream" in response.headers.get("Content-Type", ""):
                        data = read_events(response, deadline, on_text, MAX_RESPONSE_BYTES * 8)
                    else:
                        body = bytearray()
                        for chunk in response.iter_content(chunk_size=8192):
                            body.extend(chunk)
                            if len(body) > MAX_RESPONSE_BYTES:
                                raise AgentError("invalid_response", "模型返回内容过大。")
                            if time.monotonic() >= deadline:
                                raise AgentError("timeout", "大模型请求超时，请稍后重试。", 504)
                        data = json.loads(body)
            choices = data["choices"]
            choice = choices[0]
            message = choice["message"]
            if not isinstance(message, dict) or message.get("role") != "assistant":
                raise ValueError("message")
            usage = data.get("usage")
            usage = usage if isinstance(usage, dict) else {}
            details = usage.get("completion_tokens_details")
            details = details if isinstance(details, dict) else {}
            finish = choice.get("finish_reason")
            finish = finish if finish in {"stop", "length", "tool_calls", "content_filter"} else "other"
            audit.info("llm_result finish=%s prompt_tokens=%s completion_tokens=%s reasoning_tokens=%s final_chars=%s max_tokens=%s thinking_budget=%s",
                       finish, _token_count(usage.get("prompt_tokens")), _token_count(usage.get("completion_tokens")),
                       _token_count(details.get("reasoning_tokens")), len(final_answer_text(message)),
                       self.config.max_tokens, self.config.thinking_token_budget)
            # Never expose reasoning_content, gateway metadata or raw errors.
            if choice.get("finish_reason") == "length":
                if message.get("tool_calls") or "<tool_call>" in (message.get("content") or ""):
                    raise AgentError("output_limit", "本轮工具请求被截断，未执行该请求，请重试或联系管理员调整输出预算。")
                content = final_answer_text(message)
                if not content:
                    prompt_tokens = _token_count(usage.get("prompt_tokens"))
                    generated_tokens = _token_count(usage.get("completion_tokens"))
                    if prompt_tokens is not None and generated_tokens is not None and generated_tokens < self.config.max_tokens:
                        raise AgentError("output_limit", f"本次输入占用{prompt_tokens} Token，实际输出{generated_tokens} Token，低于配置预算{self.config.max_tokens}，仍无最终回答；请检查上游上下文及输出限制。")
                    raise AgentError("output_limit", "模型输出达到Token上限，但尚无最终回答，请检查思考预算与总输出预算设置。")
                # Keep useful final text, but explicitly mark it incomplete.
                # This is not a retry and never executes partial tool arguments.
                message = {**message, "content": content, "_truncated": True}
            # Whitelist numeric usage independently of model-generated content.
            message.pop("_usage", None)
            if usage:
                message["_usage"] = {"input": _token_count(usage.get("prompt_tokens")),
                                     "output": _token_count(usage.get("completion_tokens")),
                                     "reasoning": _token_count(details.get("reasoning_tokens"))}
            return message
        except requests.Timeout:
            raise AgentError("timeout", "大模型请求超时，请稍后重试。", 504) from None
        except requests.RequestException as exc:
            # requests wraps read timeouts encountered while iterating a
            # streamed response in ConnectionError rather than Timeout.
            if any(isinstance(arg, ReadTimeoutError) for arg in exc.args):
                raise AgentError("timeout", "大模型请求超时，请稍后重试。", 504) from None
            raise AgentError("connection_failed", "无法连接大模型网关，请检查服务和 SSH 隧道。", 503) from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise AgentError("invalid_response", "大模型返回了无法解析的响应。") from None

    @staticmethod
    def _check_status(status):
        if status == 200:
            return
        if status in {401, 403}:
            # Weather's frontend treats 401 as an expired login. Keep upstream
            # credentials failures distinct from the user's application identity.
            raise AgentError("upstream_auth_error", "模型网关鉴权或模型授权失败，请联系管理员。", 502)
        if status == 429:
            raise AgentError("upstream_rate_limited", "模型服务繁忙或额度受限，请稍后重试。", 503)
        if status in {400, 413, 422}:
            raise AgentError("upstream_input_rejected", "模型无法处理本次输入，请减少附件或缩短问题，并确认上游支持视觉输入。", 502)
        if status in {408, 504}:
            raise AgentError("timeout", "大模型上游请求超时，请稍后重试。", 504)
        raise AgentError("upstream_unavailable", "模型服务暂时不可用，请稍后重试。", 502)
