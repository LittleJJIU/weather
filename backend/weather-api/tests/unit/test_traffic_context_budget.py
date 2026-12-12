import json
import unittest

from app.agent.memory.budget import ContextBudget, fit_context
from app.agent.memory.task import MEMORY_TOOL, TurnMemory, decode_memory_envelope
from app.llm.config import LLMConfig
from app.llm.errors import AgentError


class TrafficContextBudgetTests(unittest.TestCase):
    def setUp(self):
        self.budget = ContextBudget(LLMConfig("", "", max_tokens=3072, context_window=8192))
        self.prefix = [{"role": "system", "content": "Read-only Traffic analysis."}]

    def test_projection_keeps_tool_pair_and_query_scope(self):
        arguments = '{"device_id":"west"}'
        original = {"receipt_id": "turn:1", "since": "2026-12-12T08:00:00+08:00", "sample_count": 204,
                    "items": [{"id": index, "detail": "观测明细" * 60} for index in range(30)],
                    "average_vehicle_count_per_sample": 0.0, "note": "平均值，单位为辆/采样。"}
        exchange = [{"role": "user", "content": "统计范围是否足够？"},
                    {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": "linked",
                      "function": {"name": "get_traffic_summary", "arguments": arguments}}]},
                    {"role": "tool", "tool_call_id": "linked", "content": json.dumps(original, ensure_ascii=False)}]
        memory = TurnMemory("turn", "统计范围是否足够？", "2026-12-12T13:00+08:00", {}, {}, (), lambda _: {})
        output = fit_context(self.prefix, exchange, [], memory, self.budget)
        result = json.loads(output[-1]["content"])
        self.assertLessEqual(self.budget.count(output, []), self.budget.available)
        self.assertEqual(output[-2]["tool_calls"][0]["id"], output[-1]["tool_call_id"])
        self.assertEqual(result["sample_count"], original["sample_count"])
        self.assertEqual(result["average_vehicle_count_per_sample"], 0.0)
        self.assertEqual(result["receipt_id"], "turn:1")
        self.assertEqual(result["note"], original["note"])
        self.assertEqual(len(result["items"]) + result["items_omitted_for_context"], 30)
        self.assertEqual(len(json.loads(exchange[-1]["content"])["items"]), 30)

    def test_long_recent_turn_becomes_referenced_excerpt_and_current_request_is_kept(self):
        question = "只保留半小时，不查支线。"
        source = {"message_id": "older", "turn_id": 2, "role": "user", "origin": "traffic", "start": 10, "end": 20,
                  "source_sha256": "a" * 64, "text": "仅查主线时段。"}
        history = ({"message_id": "older", "messages": [{"role": "user", "content": "冗余内容" * 2000}],
                    "excerpts": [source]},)
        memory = TurnMemory("turn", question, "2026-12-12T13:00+08:00", {}, {}, history, lambda _: {})
        exchange = [{"role": "user", "content": question}]
        output = fit_context(self.prefix, exchange, [], memory, self.budget)
        self.assertEqual(output[-1], exchange[0])
        self.assertIn("仅查主线时段", output[-2]["content"])
        self.assertEqual(memory.context_trace["excerpt_sources"][0]["message_id"], "older")
        self.assertEqual(memory.context_trace["recent_sources"], [])

    def test_fixed_context_overflow_fails_explicitly(self):
        question = "完整问题" * 1000
        memory = TurnMemory("turn", question, "2026-12-12T13:00+08:00", {}, {}, (), lambda _: {})
        with self.assertRaises(AgentError) as caught:
            fit_context(self.prefix, [{"role": "user", "content": question}], [], memory, self.budget)
        self.assertEqual(caught.exception.code, "context_limit")

    def test_unqueried_time_cannot_become_a_confirmed_clock_range(self):
        question = "换到12月10日早高峰，取消对照。"
        memory = TurnMemory("turn", question, "2026-12-12T13:00+08:00", {"domain": "situation"}, {}, (), lambda *_: {})
        memory.apply('{"operation":"continue","domain":"situation","edits":['
                     '{"slot":"time","operation":"replace","quotes":["12月10日早高峰"]},'
                     '{"slot":"comparison","operation":"clear"}]}')
        reply = memory.verified_time_reply("时段已经确认是08:00至09:00。")
        self.assertIn("12月10日早高峰", reply)
        self.assertIn("待确认", reply)
        self.assertNotIn("08:00", reply)
        with self.assertRaises(AgentError) as caught:
            memory.validate_scope("get_traffic_situation", '{"comparison":{"deviceId":"old"}}')
        self.assertEqual(caught.exception.code, "task_scope_conflict")
        self.assertEqual(memory.state["fields"]["time"][0]["as_of"], memory.as_of)

    def test_text_envelopes_only_admit_allowlisted_memory_actions(self):
        request = '<tool_call>{"name":"update_traffic_task","arguments":{"operation":"clear","domain":"general"}}</tool_call>'
        call = decode_memory_envelope(request, (MEMORY_TOOL,), "synthetic")
        self.assertEqual(call["id"], "synthetic")
        self.assertIsNone(decode_memory_envelope(request.replace(MEMORY_TOOL, "get_traffic_events"), (MEMORY_TOOL,), "bad"))
        self.assertIsNone(decode_memory_envelope("some prose " + request, (MEMORY_TOOL,), "bad"))

    def test_explicitly_retained_window_keeps_its_verified_source_across_a_switch(self):
        previous = {"domain": "situation", "scopes": [{"message_id": "old", "receipt_id": "old:1",
            "scope": {"primary": {"device": {"id": "north"}, "start": "2026-12-10T06:10:00+08:00",
                                   "end": "2026-12-10T08:15:00+08:00"}}}]}
        question = "用刚才那段区间，改到园区西门。"
        memory = TurnMemory("turn", question, "2026-12-12T13:00+08:00", previous, {}, (), lambda *_: {})
        memory.apply('{"operation":"switch","domain":"situation","keep":["time"],"edits":['
                     '{"slot":"devices","operation":"replace","quotes":["园区西门"]}]}')
        state = memory.record()["task"]
        self.assertEqual(set(state["scope_anchors"]), {"time"})
        self.assertEqual(state["scope_anchors"]["time"][0]["receipt_id"], "old:1")
        self.assertNotIn("north", json.dumps(state))
