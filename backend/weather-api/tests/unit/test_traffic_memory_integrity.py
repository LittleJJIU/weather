import json
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

from app.agent.memory.budget import ContextBudget, fit_context
from app.agent.memory.summary import advance_summary
from app.agent.memory.task import MEMORY_TOOL, TurnMemory
from app.agent.registry import ToolContext, traffic_permissions
from app.agent.schemas import ChatRequest
from app.agent.service import TrafficAgent
from app.agent.tools.traffic import build_traffic_registry
from app.agent.workflows.investigation import _structured_report
from app.llm.config import LLMConfig
from app.llm.errors import AgentError


SITUATION = "get_traffic_situation"
INTERVAL = {"start": "2026-10-02T06:00:00+08:00", "end": "2026-10-02T06:05:00+08:00"}


def call(name, arguments):
    return {"id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def turn(text, previous=None):
    return TurnMemory("this", text, "2026-12-12T10:00+08:00", previous or {}, {}, (), lambda *_: {})


class MemoryIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.update = {"operation": "continue", "domain": "situation", "edits": [
            {"slot": "devices", "operation": "replace", "quotes": ["东口"]},
            {"slot": "comparison", "operation": "clear"}]}
        self.previous = {"domain": "situation", "revision": 2, "scopes": [
            {"message_id": "old", "receipt_id": "old:1", "scope": {
                "primary": {"device": {"id": "west", "name": "西口"}, **INTERVAL}}}]}
        self.memory = turn("改查东口，同一时段，不比较", self.previous)
        self.memory.apply(json.dumps(self.update))
        self.args = {"primary": {"deviceId": "东口", **INTERVAL}}
        self.result = {"primary": {"device": {"id": "east", "name": "东口"}, **INTERVAL}}

    def test_stale_device_or_time_cannot_be_queried_or_recorded(self):
        for changes in ({"deviceId": "西口"}, {"start": "2026-10-02T05:00+08:00"}):
            args = {"primary": {**self.args["primary"], **changes}}
            with self.assertRaises(AgentError) as error:
                self.memory.validate_scope(SITUATION, json.dumps(args))
            self.assertEqual(error.exception.code, "task_scope_conflict")
        with self.assertRaises(AgentError):
            self.memory.add_receipt(SITUATION, json.dumps(self.args), json.dumps(self.previous["scopes"][0]["scope"]))
        self.assertEqual(self.memory.receipts, [])
        self.assertNotIn("scopes", self.memory.record()["task"])

    def test_verified_alias_and_offset_are_accepted_but_cancellation_survives_restart(self):
        self.memory.resolve_device = lambda value: {"东口": "east"}.get(value, value)
        request = {"primary": {"deviceId": "east", **INTERVAL, "start": "2026-10-01T22:00Z"}}
        self.memory.add_receipt(SITUATION, json.dumps(request), json.dumps(self.result))
        state = self.memory.record()["task"]
        restored = turn("再核对一下", state)
        with self.assertRaises(AgentError):
            restored.validate_scope(SITUATION, json.dumps({**request, "comparison": request["primary"]}))
        self.assertEqual(state["scopes"][0]["receipt_id"], "this:1")

    def test_event_id_must_match_request_and_returned_rows(self):
        memory = turn("核对编号 #2871")
        memory.apply(json.dumps({"operation": "new", "domain": "events", "edits": [
            {"slot": "events", "operation": "replace", "quotes": ["#2871"]}]}))
        for arguments in ("{}", '{"event_id":2872}'):
            with self.assertRaises(AgentError):
                memory.validate_scope("get_traffic_events", arguments)
        with self.assertRaises(AgentError):
            memory.add_receipt("get_traffic_events", '{"event_id":2871}', '{"items":[{"id":2872}]}')
        self.assertFalse(memory.receipts)

    def test_combined_scopes_do_not_create_unrequested_device_time_pairs(self):
        other = {"message_id": "old", "receipt_id": "old:2", "scope": {"primary": {
            "device": {"id": "east"}, **INTERVAL, "end": "2026-10-02T06:10:00+08:00"}}}
        self.previous["scopes"].append(other)
        memory = turn("用上面的两个时段", self.previous)
        with self.assertRaises(AgentError):
            memory.validate_scope(SITUATION, json.dumps({"primary": {"deviceId": "east", **INTERVAL}}))

    def test_bound_diagnostic_cannot_expand_to_overview(self):
        with self.assertRaises(AgentError):
            self.memory.validate_scope("diagnose_traffic_pipeline", "{}")

    def test_explicit_clock_and_date_cannot_drift(self):
        memory = turn("核查 2026年10月2日 06:00到06:05")
        memory.apply(json.dumps({"operation": "new", "domain": "situation", "edits": [
            {"slot": "time", "operation": "replace", "quotes": [memory.question]}]}))
        memory.validate_scope(SITUATION, json.dumps(self.args))
        with self.assertRaises(AgentError):
            memory.validate_scope(SITUATION, json.dumps(self.args).replace("06:05", "06:06"))

    def run_chat(self, question, outputs):
        db = Mock()
        client = Mock(config=LLMConfig("", "", max_tokens=8192, context_window=32768))
        client.complete.side_effect = outputs
        body = ChatRequest(clientRequestId="this", message=question)
        body._memory = turn(question)
        agent = TrafficAgent(client, build_traffic_registry(db))
        result = agent.chat(body, ToolContext(1, traffic_permissions("admin"), "this"))
        db.assert_not_called()
        return result, client

    def test_invalid_edit_blocks_business_reads_even_when_order_is_reversed(self):
        result, client = self.run_chat("只核对另一条支线", [
            {"tool_calls": [call(SITUATION, self.args), call(MEMORY_TOOL, self.update)]},
            {"content": "已保存并查询东口"}])
        self.assertIn("未能核对", result.message)
        self.assertEqual(result._memory_record["receipts"], [])
        self.assertEqual(len(result._memory_record["context"]["calls"]), 2)
        self.assertIn("invalid_memory_arguments", str(client.complete.call_args.args[0]))

    def test_remember_only_skips_simultaneous_read_and_second_model_call(self):
        result, client = self.run_chat("只记下东口，稍后再查", [
            {"tool_calls": [call(SITUATION, self.args), call(MEMORY_TOOL, {
                **self.update, "execution": "remember_only"})]}])
        self.assertEqual(client.complete.call_count, 1)
        self.assertEqual(result.toolsUsed, [])
        self.assertEqual(result._memory_record["task"]["fields"]["devices"][0]["quote"], "东口")

    def test_flattened_update_still_checks_quotes_and_preserves_incomplete_goal(self):
        memory = turn("记住排查东口卡顿")
        update = {"operation": "new", "domain": "diagnostic", "execution": "remember_only"}
        with self.assertRaises(ValueError):
            memory.apply(json.dumps({**update, "goal": "伪造目标"}))
        memory.apply(json.dumps({**update, "goal": "排查东口卡顿"}))
        self.assertEqual(memory.record()["task"]["fields"]["goal"][0]["quote"], "排查东口卡顿")
        incomplete = turn("记住排查东口卡顿")
        incomplete.apply(json.dumps({**update, "devices": ["东口"]}))
        self.assertEqual(incomplete.record()["task"]["pending_request"]["quote"], incomplete.question)

    def test_max_length_chinese_request_preserved_with_real_registry(self):
        text = "测" * 4000
        response, client = self.run_chat(text, [{"content": "收到"}])
        trace = response._memory_record["context"]
        self.assertLessEqual(trace["input_estimate"], trace["input_budget"])
        self.assertEqual(client.complete.call_args.args[0][-1]["content"], text)
        call = trace["calls"][-1]
        self.assertLessEqual(call["input_budget"] + call["output_budget"], call["context_window"])
        self.assertEqual(client.complete.call_count, 1)

    def test_middle_constraint_survives_archive_pressure_and_is_traceable(self):
        clause = "只查看原始目标，不修改状态。"
        text = "现场条件" * 100 + clause + "补充说明" * 100
        rows = [SimpleNamespace(origin="traffic", content=text if i == 0 else f"普通说明{i}",
                                result=None, id=i, message_id=str(i), created_at=datetime.now()) for i in range(90)]
        memory = turn("沿用原来的限制")
        memory.summary = advance_summary({}, rows)
        self.assertLessEqual(len(memory.summary["excerpts"]), 48)
        prompt = fit_context([], [{"role": "user", "content": memory.question}], [], memory,
                             ContextBudget(LLMConfig("", "")))
        self.assertIn(clause, prompt[0]["content"])
        span = memory.context_trace["excerpt_sources"][0]
        self.assertEqual(span["message_id"], "0")
        self.assertIn(clause, text[span["start"]:span["end"]])


class CongestionReviewTests(unittest.TestCase):
    def assess(self, queue, movement, *, trigger=2, duration=None):
        evidence = [SimpleNamespace(frames=[SimpleNamespace(index=i+1, timestampSeconds=float(i)) for i in range(5)])]
        observations = [{"detail": "可见多车排队", "aspect": "queue", "frames": queue}]
        if movement:
            observations.append({"detail": "队列缓慢移动", "aspect": "movement", "frames": movement})
        report = {"verdict": "supports_alert", "summary": "持续拥堵", "observations": observations, "limitations": []}
        rules = {"source": "event_snapshot", "thresholds": {"congestion_confirm_seconds": duration}}
        return _structured_report(json.dumps(report), evidence, SimpleNamespace(kind="拥堵预警"), {},
                                  {"triggerSeconds": trigger}, rules)[0]

    def test_inadequate_temporal_or_scene_evidence_is_inconclusive(self):
        for queue, movement in (([1], []), ([1, 3, 5], []), ([1, 2], [1, 2]), ([1, 2], [2, 3])):
            self.assertEqual(self.assess(queue, movement), "insufficient_evidence")
        self.assertEqual(self.assess([1, 3], [3, 5], trigger=6), "insufficient_evidence")
        self.assertEqual(self.assess([1, 3], [3, 5], duration=30), "insufficient_evidence")

    def test_scene_evidence_does_not_require_single_vehicle_tracking(self):
        self.assertEqual(self.assess([1, 3], [3, 5]), "supports_alert")
