import base64
import json
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent.registry import ToolContext
from app.agent.schemas import ChatRequest
from app.agent.service import TrafficAgent
from app.agent.tools.traffic import build_traffic_registry
from app.agent.workflows.diagnostic_media import DiagnosticFrameCache, diagnostic_frames
from app.agent.workflows.diagnostic_contracts import BrowserFrame, DiagnosticRequest
from app.agent.workflows.diagnostic_answer import format_diagnostic_answer
from app.agent.workflows.diagnostics import DIAGNOSTIC_TOOL, diagnose_pipeline
from app.agent.workflows.situation import SHANGHAI
from app.api.v1 import agent as api
from app.core.streamer import StreamManager
from app.core.traffic_diagnostics import CameraDiagnostics, visible_detections
from app.core.ws import ConnectionManager
from app.llm.config import LLMConfig
from app.llm.errors import AgentError
from app.models.models import Device, Event, TrafficStats
from app.models.schemas import UserResponse
from app.models.traffic_situation import TrafficCongestionSample
from tests.integration.asgi import request as asgi_request


class DiagnosticTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(db_engine.dispose)
        for model in (Device, Event, TrafficStats, TrafficCongestionSample):
            model.__table__.create(db_engine)
        self.sessions = sessionmaker(bind=db_engine)
        self.now = datetime.now(SHANGHAI)
        self.stamp = self.now.timestamp()
        self.runtime = CameraDiagnostics("rtsp", "2d", clock=lambda: self.stamp - 60)
        self.manager = Mock()
        self.manager.get_diagnostics.side_effect = lambda ident: self.runtime if ident == "west" else None
        self.websockets = ConnectionManager()
        self.config = LLMConfig("http://127.0.0.1:4000/v1", "testing", enabled=True)
        self.context = ToolContext(17, frozenset({"traffic.read"}), "test-w3")
        self.profile = {"inference_classes": ["car", "person"], "visible_classes": ["car", "person"],
                        "analytics_classes": ["car"], "class_thresholds": {"car": .25, "person": .4}}
        profile = patch("app.agent.workflows.diagnostics.get_detection_profile", return_value=self.profile)
        region = patch("app.agent.workflows.diagnostics.get_camera_rules", return_value={"regions": []})
        profile.start()
        region.start()
        self.addCleanup(profile.stop)
        self.addCleanup(region.stop)
        with self.sessions() as db:
            db.add_all([
                Device(id="west", name="西口", type="Camera", ip_address="private-address",
                       video_path="rtsp://user:secret@private/stream"),
                Device(id="east", name="东口", type="Camera", ip_address="private-address", status="offline"),
                Device(id="radar", name="雷达", type="Radar", ip_address="private-address"),
            ])
            db.commit()
        self.runtime.record("capture", "reading", at=self.stamp - .3, success=True, frame_id=7)

    def report(self, **kwargs):
        with self.sessions() as db:
            return diagnose_pipeline(db, DiagnosticRequest(devices=["西口"], **kwargs),
                                     self.manager, self.websockets, now=self.now)

    def inference(self, output, *, status="ok", tracks=None, service=None, age=.4):
        self.runtime.record("inference", status, at=self.stamp - .2, success=status == "ok",
                            captured_at=self.stamp - age, frame_id=5, detector_counts=output,
                            tracked_counts=tracks or {}, service_counts=service, jpeg=b"original-inference-frame")

    def preview(self, counts, visible):
        self.runtime.record("preview", "ready", at=self.stamp - .1, success=True, jpeg=b"next-preview-frame",
                            captured_at=self.stamp - .2, frame_id=7, handed_off=True, basis_frame_id=5,
                            overlay_counts=counts, visible_counts=visible)

    def codes(self, result):
        return {item.code for item in result.report.cameras[0].findings}

    def test_empty_failed_stale_and_filtered_are_separate(self):
        self.inference({}, service={})
        self.assertIn("successful_empty", self.codes(self.report(target_class="person")))
        self.inference({}, service={"person": 2})
        self.assertIn("candidate_filtered", self.codes(self.report(target_class="person")))
        self.inference({}, status="timeout")
        result = self.report(target_class="person", visual="matched")
        self.assertIn("timeout", self.codes(result))
        self.assertNotIn("successful_empty", self.codes(result))
        self.assertIsNone(result.jpeg)
        self.inference({}, age=10)
        self.assertIn("inference_stale", self.codes(self.report()))

    def test_matched_frame_display_filter_and_websocket_are_distinct(self):
        self.profile["visible_classes"] = ["car"]
        self.inference({"person": 1}, tracks={"person": 1})
        self.preview({"person": 1}, {})
        self.websockets._record_preview(dict(type="frame_update", cam_id="west",
                                             stream_generation=self.runtime.generation, frame_id=7,
                                             timestamp=self.stamp - .2), "sent")
        result = self.report(target_class="person", visual="matched")
        self.assertEqual(result.jpeg, b"original-inference-frame")
        self.assertEqual(result.report.visual.frame_id, 5)
        self.assertEqual(self.report(visual="preview").jpeg, b"next-preview-frame")
        self.assertTrue({"tracked", "overlay_hidden", "all_boxes_hidden", "websocket_sent"} <= self.codes(result))
        self.assertNotIn("private-address", result.report.json())
        self.assertNotIn("rtsp://", result.report.json())

    def test_browser_evidence_from_prior_generation_is_ignored(self):
        self.inference({"person": 1}, tracks={"person": 1})
        self.preview({"person": 1}, {"person": 1})
        payload = dict(device_id="west", view="dashboard", frame_id=7, captured_at=self.stamp - .2,
                       observed_at=self.stamp - .1, counts={}, enabled=True)
        current = BrowserFrame(**payload, generation=self.runtime.generation)
        old = BrowserFrame(**payload, generation="a" * 32)
        with self.sessions() as db:
            result = diagnose_pipeline(db, DiagnosticRequest(devices=["west"]), self.manager,
                                       self.websockets, browser_frames=(old, current), now=self.now)
        self.assertTrue(result.report.cameras[0].browser["same_preview"])
        self.assertIn("local_overlay_difference", self.codes(result))

    def test_historical_checks_real_rows_and_never_uses_current_failure(self):
        self.runtime.record("traffic_stats", "write_failed", at=self.stamp - .4)
        past = self.now - timedelta(hours=1)
        with self.sessions() as db:
            db.add(TrafficStats(device_id="west", timestamp=past.replace(tzinfo=None)))
            db.add(TrafficCongestionSample(device_id="west", score=0, profile="test",
                                          observed_at=past.astimezone(timezone.utc).replace(tzinfo=None)))
            db.commit()
        result = self.report(start=past - timedelta(seconds=1), end=past + timedelta(seconds=1))
        camera = result.report.cameras[0]
        self.assertEqual(camera.persisted["traffic_stats"]["count"], 1)
        self.assertEqual(camera.persisted["congestion_sample"]["count"], 1)
        self.assertEqual(camera.persisted["event_store"]["count"], 0)
        self.assertEqual(camera.stages, {})
        self.assertIsNone(camera.timeline_start)
        self.assertNotIn("write_failed", self.codes(result))
        self.assertIn("write_failed", self.codes(self.report()))

    def test_timeline_retains_recovery_and_only_records_transitions(self):
        self.runtime.record("capture", "reconnecting", at=self.stamp - .25)
        self.runtime.record("capture", "reconnecting", at=self.stamp - .20)
        self.runtime.record("capture", "reading", at=self.stamp - .1, success=True)
        result = self.report(include_timeline=True)
        camera = result.report.cameras[0]
        self.assertEqual([row.status for row in camera.timeline], ["reading", "reconnecting", "reading"])
        self.assertIn("capture_fresh", self.codes(result))
        self.assertIn("capture_recovered", self.codes(result))
        self.assertNotIn("reconnecting", self.codes(result))

    def test_stream_manager_exposes_startup_failures_without_a_capture_handle(self):
        manager = StreamManager()
        manager._start_device_stream({"cam_id": "missing", "video_path": ""})
        with patch.object(StreamManager, "_open_capture", return_value=None):
            manager._start_device_stream({"cam_id": "file", "video_path": "synthetic-file.mp4"})
        for ident, status in (("missing", "source_missing"), ("file", "open_failed")):
            self.assertNotIn(ident, manager.streams)
            snapshot = manager.get_diagnostics(ident).snapshot(time.time())
            self.assertEqual(snapshot["stages"]["capture"]["status"], status)
            self.assertIsNone(snapshot["stages"]["capture"]["last_ok_at"])

    def call(self, ident, **kwargs):
        return {"type": "function", "id": ident,
                "function": {"name": DIAGNOSTIC_TOOL, "arguments": json.dumps(kwargs)}}

    def test_explicit_live_overlay_question_skips_gateway_when_cause_is_confirmed(self):
        with self.sessions() as db:
            db.add(Device(id="camera-1", name="1", type="Camera", ip_address="example", ai_enabled=False))
            db.commit()
        self.manager.get_diagnostics.side_effect = lambda ident: self.runtime if ident == "camera-1" else None
        self.runtime.record("inference", "ai_disabled")
        client = Mock(config=self.config)
        agent = TrafficAgent(client, build_traffic_registry(self.sessions, self.manager, self.websockets))
        for question in ("为什么摄像头1画面没有检测框", "请问１号摄像机实时画面为什么不显示目标框？"):
            with self.subTest(question=question):
                request = ChatRequest(clientRequestId="direct", message=question)
                result = agent.chat(request, self.context)
                self.assertFalse(result.modelInvoked)
                self.assertEqual(result.toolsUsed, [DIAGNOSTIC_TOOL])
                self.assertIn("AI 推理已关闭", result.message)
                self.assertEqual(result.trafficDiagnostics[0].cameras[0].persisted, {})
        client.complete.assert_not_called()

    def test_unconfirmed_and_historical_overlay_questions_follow_model_intent(self):
        with self.sessions() as db:
            db.add(Device(id="camera-1", name="1", type="Camera", ip_address="example", ai_enabled=False))
            db.commit()
        self.manager.get_diagnostics.side_effect = lambda ident: self.runtime if ident == "camera-1" else None
        self.inference({})
        client = Mock(config=self.config)
        client.complete.return_value = {"content": "已进入模型分析。"}
        agent = TrafficAgent(client, build_traffic_registry(self.sessions, self.manager, self.websockets))
        for question in ("为什么摄像头1画面没有检测框", "昨天为什么摄像头1画面没有检测框？"):
            result = agent.chat(ChatRequest(clientRequestId="slow", message=question), self.context)
            self.assertTrue(result.modelInvoked)
            self.assertEqual(result.message, "已进入模型分析。")
        self.assertEqual(client.complete.call_count, 2)

    def test_background_chat_keeps_ordinary_tool_results_if_model_explanation_times_out(self):
        client = Mock(config=self.config)
        client.complete.side_effect = [
            {"tool_calls": [{"type": "function", "id": "summary", "function": {
                "name": "get_traffic_summary", "arguments": '{"minutes":60}'
            }}]},
            AgentError("timeout", "模型说明超时", 504),
        ]
        progress = Mock()
        agent = TrafficAgent(client, build_traffic_registry(self.sessions, self.manager, self.websockets))
        result = agent.chat(ChatRequest(clientRequestId="summary-fallback", message="交通监测数据如何？"),
                            self.context, progress=progress)
        self.assertIn("暂无交通统计采样", result.message)
        self.assertIn("说明尚未完成", result.warning)
        self.assertIn("answer", [call.args[0] for call in progress.call_args_list])
        self.assertLessEqual(client.complete.call_args_list[0].kwargs["deadline"] - time.monotonic(), 120)

    def test_background_chat_retries_one_quick_gateway_disconnect(self):
        client = Mock(config=self.config)
        client.complete.side_effect = [AgentError("connection_failed", "连接中断", 503), {"content": "已恢复。"}]
        agent = TrafficAgent(client, build_traffic_registry(self.sessions, self.manager, self.websockets))
        result = agent.chat(ChatRequest(clientRequestId="gateway-retry", message="解释累计流量"),
                            self.context, progress=Mock())
        self.assertEqual(result.message, "已恢复。")
        self.assertEqual(client.complete.call_count, 2)

    def test_chat_accepts_flexible_follow_up_and_pins_only_one_image(self):
        self.inference({"person": 1}, tracks={"person": 1})
        self.preview({"person": 1}, {"person": 1})
        client = Mock(config=self.config)
        client.complete.side_effect = [
            {"tool_calls": [self.call("a", devices=["west"], visual="matched", target_class="person")]},
            {"tool_calls": [self.call("b", devices=["west"], visual="preview"),
                            self.call("c", devices=["east"], focus="capture")]},
            {"content": "两路的证据不同。"},
        ]
        request = ChatRequest(clientRequestId="x", message="这路有人却没框，另一边也这样吗？",
                              diagnosticDevices=["west"])
        result = TrafficAgent(client, build_traffic_registry(self.sessions, self.manager, self.websockets)).chat(request, self.context)
        self.assertEqual([row.visual_status for row in result.trafficDiagnostics], ["attached", "limit", "not_requested"])
        report = result.trafficDiagnostics[0]
        preview_id = report.visual.preview_id
        self.assertEqual(diagnostic_frames.get(self.context.user_id, preview_id), b"original-inference-frame")
        self.assertIsNone(diagnostic_frames.get(55, preview_id))
        gateway_input = client.complete.call_args_list[-1].args[0]
        images = [part for m in gateway_input if isinstance(m["content"], list)
                  for part in m["content"] if part["type"] == "image_url"]
        self.assertEqual(len(images), 1)
        self.assertTrue(images[0]["image_url"]["url"].endswith(base64.b64encode(b"original-inference-frame").decode()))
        self.assertNotIn(preview_id, str(gateway_input))

    def test_multimodal_gateway_rejection_preserves_program_card(self):
        self.inference({})
        client = Mock(config=self.config)
        client.complete.side_effect = [
            {"tool_calls": [self.call("a", devices=["west"], visual="matched")]},
            AgentError("gateway_error", "视觉调用失败"),
            AgentError("timeout", "说明超时"),
        ]
        request = ChatRequest(clientRequestId="x", message="看一下西口为什么没框")
        result = TrafficAgent(client, build_traffic_registry(self.sessions, self.manager, self.websockets)).chat(request, self.context)
        self.assertEqual(result.trafficDiagnostics[0].visual_status, "gateway_unavailable")
        self.assertIn("输出中该范围的目标数为零", result.message)
        self.assertIn("说明尚未完成", result.warning)

    def test_answer_cannot_turn_a_configured_threshold_into_a_proven_cause(self):
        self.inference({}, service={})
        report = self.report(target_class="person", visual="matched").report
        text, valid = format_diagnostic_answer("人没检出是置信度太低，请调整为0.3。", [report])
        self.assertFalse(valid)
        self.assertNotIn("太低", text)
        camera = report.cameras[0]
        index = next(i for i, finding in enumerate(camera.findings, 1) if finding.code == "successful_empty")
        text, valid = format_diagnostic_answer(
            json.dumps({"findings": [f"R1C1F{index}"], "visual": "target_visible"}), [report])
        self.assertTrue(valid)
        self.assertIn("存在疑似漏检，现有证据无法确定具体原因", text)

    async def test_diagnostic_frame_endpoint_restricts_owner_and_cache(self):
        app = FastAPI()
        app.include_router(api.router, prefix="/api/v1/agent")
        user = UserResponse(id=17, username="alice", role="admin", status="active")
        app.dependency_overrides[api.get_current_user] = lambda: user
        cache = DiagnosticFrameCache(clock=lambda: self.stamp)
        ident = cache.pin(17, b"safe-jpeg")
        path = f"/api/v1/agent/diagnostics/frames/{ident}"
        with patch.object(api.LLMConfig, "from_env", return_value=self.config), patch.object(api, "diagnostic_frames", cache):
            status, body = await asgi_request(app, "GET", path)
            self.assertEqual(status, 200)
            self.assertEqual(body, b"safe-jpeg")
            self.assertEqual(api.diagnostic_frame(ident, user).headers["cache-control"], "no-store")
            user.id = 18
            self.assertEqual((await asgi_request(app, "GET", path))[0], 404)
            user.id = 17
            self.stamp += cache.TTL_SECONDS
            self.assertEqual((await asgi_request(app, "GET", path))[0], 404)

    def test_confirmed_low_confidence_track_matches_frontend_visibility(self):
        weak = {"class": "person", "score": .2, "tracking_only": True, "track_id": 3}
        allowed = list(visible_detections([weak, {**weak, "tracking_confirmed": True}], self.profile))
        self.assertEqual(len(allowed), 1)
        self.assertTrue(allowed[0]["tracking_confirmed"])

    def test_permission_hides_w3_and_parameters_never_accept_media_urls(self):
        registry = build_traffic_registry(self.sessions, self.manager, self.websockets)
        denied = ToolContext(17, frozenset(), "test-w3")
        with self.assertRaises(AgentError) as unauthorized:
            registry.execute(DIAGNOSTIC_TOOL, "{}", denied, deadline=time.monotonic() + 5)
        self.assertEqual(unauthorized.exception.code, "permission_denied")
        with self.assertRaises(AgentError) as invalid:
            registry.execute(DIAGNOSTIC_TOOL, '{"url":"https://example.com"}', self.context, deadline=time.monotonic() + 5)
        self.assertEqual(invalid.exception.code, "invalid_tool_arguments")
