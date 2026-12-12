import json
import time
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from app.agent.inference import DEEP_TOOL, Inference
from app.agent.live import LiveTurn
from app.agent.schemas import ChatRequest
from app.llm.capacity import resolve_capacity
from app.llm.client import LLMClient
from app.llm.config import LLMConfig
from app.llm.errors import AgentError
from app.llm.stream import read_events


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.config = LLMConfig("https://test.local/v1", "key", "test", True,
                                thinking_token_budget=3072, adaptive=True, stream_enabled=True)
        self.request = ChatRequest(clientRequestId="request", message="核对交通情况")
        self.request._live = LiveTurn()

    def test_metadata_refresh_changes_capacity_without_changing_explicit_override(self):
        automatic = replace(self.config, auto_window=True)
        with patch("app.llm.capacity._read_window", side_effect=[136832, 64000, None]) as get:
            self.assertEqual(resolve_capacity(automatic, refresh=True).context_window, 136832)
            self.assertEqual(resolve_capacity(automatic).context_window, 136832)
            self.assertEqual(resolve_capacity(automatic, refresh=True).context_window, 64000)
            self.assertEqual(resolve_capacity(automatic, refresh=True).capacity_source, "fallback")
            self.assertIs(resolve_capacity(self.config), self.config)
            self.assertEqual(get.call_count, 3)

    def test_gateway_metadata_matches_alias_and_does_not_use_output_limit(self):
        with patch("app.llm.capacity.requests.Session") as session:
            response = session.return_value.__enter__.return_value.get.return_value
            response.status_code = 200
            response.json.return_value = {"data": [
                {"model_name": "other", "model_info": {"max_input_tokens": 8000}},
                {"model_name": "test", "model_info": {"max_input_tokens": 135000, "max_output_tokens": 1000}},
            ]}
            result = resolve_capacity(replace(self.config, auto_window=True), refresh=True)
            self.assertEqual(result.context_window, 135000)
            self.assertEqual(result.capacity_source, "gateway")

    def test_model_can_escalate_once_and_quick_model_is_optional(self):
        client = LLMClient(replace(self.config, fast_model="quick"))
        calls = []

        def complete(instance, prompt, **options):
            calls.append((instance.config.model, instance.config.thinking_token_budget,
                          [item["function"]["name"] for item in options["tools"]]))
            if len(calls) == 1:
                return {"tool_calls": [{"function": {"name": DEEP_TOOL, "arguments": "{}"}}]}
            return {"content": "回答"}

        with patch.object(LLMClient, "complete", complete):
            inference = Inference(client, self.request)
            result = inference.complete([{"role": "system", "content": "test"}], 1,
                                        [{"function": {"name": "lookup"}}], time.monotonic() + 60)
        self.assertEqual(result["content"], "回答")
        self.assertEqual(calls, [("quick", 0, ["lookup", DEEP_TOOL]), ("test", 3072, ["lookup"])])
        self.assertEqual(client.config.model, "test")

    def test_explicit_modes_and_media(self):
        for mode, images, expected in [("fast", [], 384), ("deep", [], 3072), ("fast", ["vid"], 3072)]:
            body = self.request.copy(update={"reasoningMode": mode, "attachmentIds": images})
            self.assertEqual(Inference(LLMClient(self.config), body).options().thinking_token_budget, expected)

    def read(self, deltas, on_text, done=True):
        response = Mock()
        events = [{"choices": [{"index": 0, "delta": delta}]} for delta in deltas]
        events.extend([{"choices": [{"delta": {}, "finish_reason": "stop"}]},
                       {"choices": [], "usage": {"prompt_tokens": 115}}])
        lines = [b"data: " + json.dumps(item).encode() for item in events]
        response.iter_lines.return_value = lines + ([b"data: [DONE]"] if done else [])
        return read_events(response, time.monotonic() + 30, on_text, 100000)

    def test_stream_accumulates_only_visible_content_and_numeric_usage(self):
        events = []
        data = self.read([{"reasoning_content": "secret"}, {"content": "西"}, {"content": "口"}], events.append)
        self.assertEqual(events, ["西", "西口"])
        self.assertEqual(data["usage"]["prompt_tokens"], 115)
        self.assertNotIn("secret", str(data))

    def test_tool_fragments_and_incomplete_stream_never_reach_preview(self):
        events = []
        deltas = [{"tool_calls": [{"id": "id", "index": 0, "function": {"name": "lookup", "arguments": "{"}}]},
                  {"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]}]
        result = self.read(deltas, events.append)
        self.assertEqual(result["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"], "{}")
        with self.assertRaises(AgentError):
            self.read(deltas, events.append, done=False)
        self.read([{"content": "<thi"}, {"content": "nk>secret</think>ok"}], events.append)
        self.read([{"content": '{"name":"update_traffic_task"}'}], events.append)
        self.assertFalse(events)

    def test_stream_rejection_falls_back_without_tool_execution(self):
        client = Mock(config=self.config)
        client.complete.side_effect = [AgentError("upstream_input_rejected", "no stream"), {"content": "完整回答"}]
        self.request.reasoningMode = "deep"
        inference = Inference(client, self.request)
        result = inference.complete([{"role": "system", "content": "test"}], 1, None, time.monotonic() + 30)
        self.assertEqual(result["content"], "完整回答")
        self.assertIn("on_text", client.complete.call_args_list[0].kwargs)
        self.assertNotIn("on_text", client.complete.call_args_list[1].kwargs)
