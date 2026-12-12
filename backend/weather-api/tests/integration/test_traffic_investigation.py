import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import FastAPI
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.agent.media import MediaStore
from app.agent.media.processing import run_ffmpeg
from app.agent.workflows.investigation import investigate
from app.agent.workflows.repository import InvestigationRepository
from app.agent.workflows.runner import InvestigationRunner
from app.api.v1 import agent_workflows as api
from app.llm.config import LLMConfig
from app.models.models import Event, User
from app.models.traffic_agent import TrafficChatTurn, TrafficConversation, TrafficInvestigationRun, ensure_investigation_schema
from tests.integration.asgi import request as asgi_request


class TrafficInvestigationSchemaTests(unittest.TestCase):
    def test_existing_review_table_gains_start_time_and_keeps_rows(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE traffic_investigation_runs (id VARCHAR(32) PRIMARY KEY)"))
            connection.execute(text("INSERT INTO traffic_investigation_runs (id) VALUES ('existing')"))
        ensure_investigation_schema(engine)
        ensure_investigation_schema(engine)
        columns = {item["name"] for item in inspect(engine).get_columns("traffic_investigation_runs")}
        self.assertEqual(columns, {"id", "started_at"})
        with engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT id, started_at FROM traffic_investigation_runs")).one(),
                             ("existing", None))


class TrafficInvestigationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.engine = create_engine("sqlite:///" + (root / "test.db").as_posix())
        self.addCleanup(self.engine.dispose)
        for table in (Event.__table__, User.__table__, TrafficInvestigationRun.__table__,
                      TrafficConversation.__table__, TrafficChatTurn.__table__):
            table.create(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.video = root / "event.mp4"
        encoded = run_ffmpeg(["-v", "error", "-f", "lavfi", "-i", "color=red:s=96x64:r=10:d=0.8",
                              "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", str(self.video)], timeout=10)
        self.assertEqual(encoded.returncode, 0)
        rules = {
            "regions": [{"id": "lane", "type": "lane", "enabled": True,
                         "points": [{"x": 0, "y": 0}, {"x": 1, "y": 0}, {"x": 1, "y": 1}, {"x": 0, "y": 1}]}],
            "lines": [{"id": "direction", "type": "lane_direction", "lane_id": "lane", "enabled": True,
                       "points": [{"x": .5, "y": .8}, {"x": .5, "y": .2}]}],
        }
        manifest = {"rule_snapshot": {"rules": rules}, "fps": 10, "trigger_time_seconds": .2, "frame_count": 8}
        self.video.with_suffix(".json").write_text(json.dumps(manifest), encoding="utf-8")
        with self.sessions() as db:
            db.add_all([User(id=1, username="first", hashed_password="unused", role="admin"),
                        User(id=2, username="second", hashed_password="unused", role="admin"),
                        Event(id=7, type="danger", title="逆行", device_id="camera", video_path="/datasets/events/event.mp4",
                              meta_data={"trigger_val": 9, "target_bbox_normalized": [.2, .2, .4, .4]})])
            db.commit()
        self.owner = 1
        self.store = MediaStore(root / "private", session_factory=self.sessions,
                                event_roots={"/datasets/events/": root})
        self.repo = InvestigationRepository(self.sessions)
        self.config = LLMConfig("http://127.0.0.1:4000/v1", "test-only", enabled=True)
        self.model = Mock(config=self.config)
        self.model.complete.return_value = {
            "role": "assistant", "reasoning_content": "private",
            "content": json.dumps({"verdict": "supports_alert", "summary": "目标向下移动。",
                                   "observations": [{"detail": "能看清目标", "frames": [1, 2]}], "limitations": []}),
        }
        self.runner = InvestigationRunner(runs=self.repo, store=self.store, load_config=lambda: self.config,
                                          execute=partial(investigate, client_factory=lambda config: self.model))
        for target, name, value in [(api, "repository", self.repo), (api, "media_store", self.store),
                                    (api.LLMConfig, "from_env", lambda: self.config)]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app = FastAPI()
        self.app.include_router(api.router)
        self.app.dependency_overrides[api.get_current_user] = lambda: User(id=self.owner, role="admin")
        self.path = "/workflows/runs"

    async def request(self, method, path, payload=None):
        status, raw = await asgi_request(self.app, method, path, payload)
        return status, json.loads(raw) if status != 200 or not path.endswith("/evidence") else raw

    async def submit(self, **changes):
        return await self.request("POST", self.path, {
            "clientRequestId": "test-request", "eventId": 7, "question": "核对目标方向", **changes,
        })

    async def test_event_to_saved_result_and_protected_video(self):
        status, run = await self.submit()
        self.assertEqual(status, 202, run)
        self.assertEqual(run["status"], "queued")
        self.assertEqual((await self.submit())[1]["id"], run["id"])
        self.assertEqual((await self.submit(question="另一个调查问题"))[0], 409)
        self.model.complete.assert_not_called()
        self.runner._execute(run["id"], "first-attempt")
        self.model.complete.assert_called_once()

        path = f"{self.path}/{run['id']}"
        _, detail = await self.request("GET", path)
        self.assertEqual(detail["status"], "completed")
        self.assertEqual(detail["citedFrames"], [1, 2])
        self.assertIn("帧0002（0.200秒）", detail["result"]["message"])
        self.assertNotIn("private", json.dumps(detail))
        self.assertEqual(detail["event"]["ruleSource"], "event_snapshot")
        self.assertEqual((await self.request("GET", self.path))[1][0]["id"], run["id"])
        self.assertEqual((await self.request("GET", path + "/evidence"))[1], self.video.read_bytes())

        self.owner = 2
        self.assertEqual((await self.request("GET", self.path))[1], [])
        self.assertEqual((await self.request("GET", path))[0], 404)
        self.assertEqual((await self.request("GET", path + "/evidence"))[0], 404)
        self.assertEqual((await self.request("POST", path + "/cancel"))[0], 404)

    async def test_changed_video_is_never_reviewed_under_old_binding(self):
        run_id = (await self.submit())[1]["id"]
        with self.video.open("ab") as output:
            output.write(b"changed bytes")
        self.runner._execute(run_id, "attempt")
        detail = self.repo.get(1, run_id)
        self.assertEqual((detail.status, detail.error.code), ("needs_evidence", "evidence_changed"))
        self.model.complete.assert_not_called()
        self.assertEqual((await self.request("GET", f"{self.path}/{run_id}/evidence"))[0], 409)

    async def test_bad_model_citation_leaves_partial_coverage_without_verdict(self):
        run_id = (await self.submit())[1]["id"]
        self.model.complete.return_value["content"] = json.dumps({
            "verdict": "supports_alert", "summary": "Bad citation",
            "observations": [{"detail": "Out of range", "frames": [99]}], "limitations": [],
        })
        self.runner._execute(run_id, "attempt")
        detail = self.repo.get(1, run_id)
        self.assertEqual(detail.status, "partial")
        self.assertIsNone(detail.verdict)
        self.assertEqual(detail.citedFrames, [])
        self.assertIn("未分析的帧", detail.result.warning)

    async def test_missing_original_target_restricts_the_verdict(self):
        with self.sessions() as db:
            db.query(Event).filter_by(id=7).update({"meta_data": {}})
            db.commit()
        run_id = (await self.submit())[1]["id"]
        self.runner._execute(run_id, "attempt")
        detail = self.repo.get(1, run_id)
        self.assertEqual((detail.status, detail.verdict), ("completed", "insufficient_evidence"))
        self.assertIn("缺少原告警目标定位", detail.result.message)

    async def test_recovered_attempt_fences_late_results_and_preserves_cancel(self):
        run_id = (await self.submit())[1]["id"]
        first_attempt = self.repo.claim(run_id, "expired")
        self.assertIsNotNone(first_attempt)
        with self.sessions() as db:
            db.query(TrafficInvestigationRun).filter_by(id=run_id).update({
                "lease_until": datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1),
            })
            db.commit()
        recovered = InvestigationRepository(self.sessions)
        self.assertEqual(recovered.ready([]), [(run_id, 1)])
        next_attempt = recovered.claim(run_id, "current")
        self.assertEqual(next_attempt.started_at, first_attempt.started_at)
        self.repo.finish(run_id, "expired", {"status": "failed"})
        self.assertEqual(recovered.get(1, run_id).status, "running")
        self.assertEqual(recovered.cancel(1, run_id).status, "cancel_requested")
        recovered.finish(run_id, "current", {"status": "completed", "result": {"verdict": "supports_alert"}})
        detail = recovered.get(1, run_id)
        self.assertEqual(detail.status, "cancelled")
        self.assertIsNone(detail.verdict)
