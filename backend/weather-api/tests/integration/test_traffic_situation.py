import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent.registry import ToolContext
from app.agent.schemas import ChatRequest
from app.agent.service import TrafficAgent
from app.agent.tools.traffic import build_traffic_registry
from app.agent.workflows.situation import SHANGHAI, SITUATION_TOOL, _utc_naive, analyze_situation
from app.agent.workflows.situation_contracts import SituationRequest
from app.api.v1 import agent as api
from app.core.event_types import CONGESTION_WARNING
from app.llm.config import LLMConfig
from app.llm.errors import AgentError
from app.models.models import Device, Event, TrafficStats
from app.models.schemas import UserResponse
from app.models.traffic_situation import TrafficCongestionSample
from tests.integration.asgi import request as asgi_request


class TrafficSituationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        for model in (Device, Event, TrafficStats, TrafficCongestionSample):
            model.__table__.create(engine)
        self.sessions = sessionmaker(bind=engine)
        self.start = datetime(2026, 10, 2, 6, tzinfo=SHANGHAI)
        self.other = datetime(2026, 10, 5, 13, 45, tzinfo=SHANGHAI)
        self.now = datetime(2026, 10, 8, 12, tzinfo=SHANGHAI)
        self.config = LLMConfig("http://127.0.0.1:4000/v1", "test-only", enabled=True)
        with self.sessions() as db:
            db.add_all([
                Device(id="west", name="西口", type="Camera", ip_address="private-address"),
                Device(id="east", name="东口", type="camera", ip_address="private-address"),
                Device(id="radar", name="雷达", type="Radar", ip_address="private-address"),
            ])
            db.commit()

    def window(self, start=None, camera="west", minutes=5):
        start = start or self.start
        return {"deviceId": camera, "start": start.isoformat(timespec="minutes"),
                "end": (start + timedelta(minutes=minutes)).isoformat(timespec="minutes")}

    def reading(self, offset, score, *, start=None, profile="geometry-west", policy="current", device="west"):
        with self.sessions() as db:
            db.add(TrafficCongestionSample(device_id=device,
                                            observed_at=_utc_naive((start or self.start) + offset),
                                            score=score, profile=profile, policy=policy))
            db.commit()

    def analyze(self, primary=None, comparison=None):
        with self.sessions() as db:
            return analyze_situation(db, SituationRequest(primary=primary or self.window(), comparison=comparison),
                                     now=self.now)

    def test_arbitrary_windows_keep_only_matched_minutes_with_the_same_profile(self):
        self.reading(timedelta(seconds=5), 2)
        self.reading(timedelta(seconds=30), 0)
        self.reading(timedelta(minutes=2), 8)
        self.reading(timedelta(minutes=5), 10)
        self.reading(timedelta(), 6, start=self.other)
        self.reading(timedelta(minutes=2), 4, start=self.other, profile="changed")
        self.reading(timedelta(minutes=3), 5, start=self.other)

        result = self.analyze(comparison=self.window(self.other, camera="西口"))
        self.assertEqual(result.primary.sampledMinutes, 2)
        self.assertEqual(result.primary.meanScore, 4)
        self.assertEqual(result.primary.buckets[0].meanScore, 0)
        self.assertIsNone(result.primary.buckets[1].meanScore)
        self.assertEqual(result.comparison.sampledMinutes, 3)
        self.assertEqual(result.scoreComparison.matchedMinutes, 1)
        self.assertEqual(result.scoreComparison.difference, -6)

    def test_cross_camera_comparison_checks_policy_and_duration(self):
        self.reading(timedelta(), 8)
        self.reading(timedelta(minutes=1), 5)
        self.reading(timedelta(), 4, profile="geometry-east", device="east")
        self.reading(timedelta(minutes=1), 2, profile="geometry-east", policy="different", device="east")
        result = self.analyze(comparison=self.window(camera="east"))
        self.assertEqual(result.scoreComparison.matchedMinutes, 1)
        self.assertEqual(result.scoreComparison.difference, 4)
        uneven = self.analyze(comparison=self.window(camera="east", minutes=4))
        self.assertIsNone(uneven.scoreComparison.difference)

    def test_historic_alerts_require_detector_metrics_without_reusing_legacy_samples(self):
        local_time = self.start.astimezone().replace(tzinfo=None)
        actual = {"event_code": CONGESTION_WARNING, "stats": {"congestion": {
            "confirm_seconds": 30, "occupancy": .42, "slow_ratio": .83,
        }}}
        with self.sessions() as db:
            db.add_all([
                Event(id=1, device_id="west", type="warning", title="拥堵预警", timestamp=local_time, meta_data=actual,
                      video_path="/local/actual.mp4"),
                Event(id=2, device_id="west", type="warning", title="拥堵预警", timestamp=local_time,
                      meta_data={"event_code": CONGESTION_WARNING, "stats": {"vehicle_count": 10}}),
                Event(id=3, device_id="east", type="warning", title="拥堵预警", timestamp=local_time, meta_data=actual),
                Event(id=4, device_id="west", type="warning", title="拥堵预警",
                      timestamp=local_time + timedelta(minutes=5), meta_data=actual),
                TrafficStats(device_id="west", timestamp=local_time, vehicle_count=200, congestion_level=.99),
            ])
            db.commit()
        result = self.analyze().primary
        self.assertEqual(result.alertCount, 1)
        self.assertEqual(result.alerts[0].id, 1)
        self.assertEqual(result.alerts[0].occupancy, .42)
        self.assertTrue(result.alerts[0].hasEvidence)
        self.assertNotIn("/local", result.json())
        self.assertEqual(result.sampledMinutes, 0)
        self.assertIsNone(result.meanScore)

    def test_bad_windows_and_non_camera_devices_are_rejected(self):
        for window in (self.window(minutes=10081), self.window(self.now), self.window(minutes=0), self.window(camera="radar")):
            with self.subTest(window=window), self.assertRaises(AgentError):
                self.analyze(primary=window)

    async def test_authenticated_chat_keeps_program_results_and_model_explanation(self):
        app = FastAPI()
        app.include_router(api.router)
        first = {"primary": self.window(), "comparison": self.window(self.other, camera="east")}
        updated = {**first, "primary": self.window(self.start + timedelta(hours=6))}
        client = Mock(config=self.config)
        client.complete.side_effect = [
            {"role": "assistant", "tool_calls": [
                {"id": "w2", "type": "function", "function": {"name": SITUATION_TOOL, "arguments": json.dumps(updated)}},
            ]},
            {"role": "assistant", "tool_calls": [
                {"id": "devices", "type": "function", "function": {"name": "list_traffic_devices", "arguments": "{}"}},
            ]},
            {"role": "assistant", "content": "已保留对比设备，并核对了主时段。"},
        ]
        payload = {"clientRequestId": "situation-followup", "message": "把主时段改到中午，保留对比时段",
                   "situationScopes": [first], "history": [{"role": "assistant", "content": "已完成上一轮查询。"}]}
        registry = build_traffic_registry(self.sessions)
        with patch.object(api, "build_traffic_registry", return_value=registry), \
                patch.object(api, "LLMClient", return_value=client), patch.object(api.LLMConfig, "from_env", return_value=self.config):
            status, _ = await asgi_request(app, "POST", "/chat", payload)
            self.assertEqual(status, 401)
            app.dependency_overrides[api.get_current_user] = lambda: UserResponse(id=1, username="first", role="admin")
            status, raw = await asgi_request(app, "POST", "/chat", payload)
        self.assertEqual(status, 200, raw)
        response = json.loads(raw)
        self.assertEqual(response["message"], "已保留对比设备，并核对了主时段。")
        self.assertEqual(datetime.fromisoformat(response["situations"][0]["primary"]["start"]),
                         datetime.fromisoformat(updated["primary"]["start"]))
        self.assertEqual(response["situations"][0]["comparison"]["device"]["id"], "east")
        self.assertEqual(response["toolsUsed"], [SITUATION_TOOL, "list_traffic_devices"])
        self.assertNotIn("private-address", raw.decode())
        first_messages = client.complete.call_args_list[0].args[0]
        self.assertIn("此前的态势范围", next(item["content"] for item in first_messages if item["role"] == "user"))
        self.assertEqual(client.complete.call_count, 3)

    def test_requested_program_report_returns_verified_intervals_without_second_completion(self):
        from dataclasses import replace
        from app.agent.memory.task import TurnMemory

        self.reading(timedelta(seconds=10), 0)
        self.reading(timedelta(minutes=3), 2)
        client = Mock(config=replace(self.config, adaptive=True, thinking_token_budget=384))
        client.complete.return_value = {"tool_calls": [{"id": "direct", "type": "function", "function": {
            "name": SITUATION_TOOL, "arguments": json.dumps({"direct_answer": True, "primary": self.window()})}}]}
        request = ChatRequest(clientRequestId="short", message="核对采样")
        request._memory = TurnMemory("short", request.message, self.now.isoformat(), {}, {}, (), lambda *_: {})
        answer = TrafficAgent(client, build_traffic_registry(self.sessions)).chat(
            request, ToolContext(1, frozenset({"traffic.read"}), "short"))
        self.assertEqual(client.complete.call_count, 1)
        self.assertIn("40.0%", answer.message)
        self.assertIn("06:00、06:03", answer.message)
        self.assertIn("平均拥堵评分 1", answer.message)
        self.assertEqual(answer._memory_record["receipts"][0]["id"], "short:1")

    def test_w2_argument_error_can_be_repaired_and_keep_card_if_explanation_times_out(self):
        invalid = {"primary": self.window(minutes=10081)}
        valid = {"primary": self.window()}
        client = Mock(config=self.config)
        responses = iter([
            {"role": "assistant", "tool_calls": [
                {"id": "wrong", "type": "function", "function": {"name": SITUATION_TOOL, "arguments": json.dumps(invalid)}},
            ]},
            {"role": "assistant", "tool_calls": [
                {"id": "corrected", "type": "function", "function": {"name": SITUATION_TOOL, "arguments": json.dumps(valid)}},
            ]},
        ])

        def model(messages, **options):
            if any(item["role"] == "tool" and item["tool_call_id"] == "corrected" for item in messages):
                raise AgentError("timeout", "模型超时。")
            if any(item["role"] == "tool" for item in messages):
                self.assertEqual(json.loads(messages[-1]["content"])["error"], "invalid_situation_window")
            return next(responses)

        client.complete.side_effect = model
        agent = TrafficAgent(client, build_traffic_registry(self.sessions))
        answer = agent.chat(ChatRequest(clientRequestId="situation", message="查询西口的时段拥堵"),
                            ToolContext(1, frozenset({"traffic.read"}), "situation"))
        self.assertEqual(len(answer.situations), 1)
        self.assertEqual(answer.situations[0].primary.dict(), self.analyze().primary.dict())
        self.assertIn("说明尚未完成", answer.warning)
        self.assertEqual(answer.toolsUsed, [SITUATION_TOOL])
