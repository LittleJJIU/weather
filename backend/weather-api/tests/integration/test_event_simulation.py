"""Event reconstruction boundaries without production databases or native inference."""
import ast
import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from unittest.mock import Mock
from urllib.parse import urlsplit

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1 import event_simulations as api
from app.core import evidence_tracking
from app.models.event_simulation import EventSimulationJob
from app.models.models import Event
from app.models.schemas import UserResponse
from app.services.event_simulation import source, storage
from app.services.event_simulation.manager import EventSimulationManager, sync_progress
from app.services.event_simulation.target_matching import match_target


class AsgiResponse:

    def __init__(self, messages):
        start = next(item for item in messages if item["type"] == "http.response.start")
        self.status_code = start["status"]
        self.headers = {key.decode(): value.decode() for key, value in start.get("headers", [])}
        self.content = b"".join(
            item.get("body", b"") for item in messages if item["type"] == "http.response.body")
        self.text = self.content.decode("utf8", errors="replace")

    def json(self):
        return json.loads(self.content)


class AsgiClient:
    """Use the existing ASGI contract directly; no additional test-client dependency."""

    def __init__(self, app):
        self.app = app

    async def request(self, method, path, payload=None, headers=None, raw_content=None):
        location = urlsplit(path)
        messages, sent = [], False
        encoded = raw_content if raw_content is not None else json.dumps(payload).encode() if payload is not None else b""

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": encoded, "more_body": False}
            await asyncio.Future()

        async def send(message):
            messages.append(message)

        request_headers = {"content-type": "application/json", **(headers or {})}
        await self.app(
            {
                "type":
                "http",
                "asgi": {
                    "version": "3.0"
                },
                "http_version":
                "1.1",
                "method":
                method,
                "scheme":
                "http",
                "path":
                location.path,
                "raw_path":
                location.path.encode(),
                "query_string":
                location.query.encode(),
                "root_path":
                "",
                "headers": [(key.lower().encode(), value.encode())
                            for key, value in request_headers.items()],
                "client": ("127.0.0.1", 1),
                "server": ("test", 80)
            }, receive, send)
        return AsgiResponse(messages)

    def get(self, path, headers=None):
        return asyncio.run(self.request("GET", path, headers=headers))

    def post(self, path, json=None):
        return asyncio.run(self.request("POST", path, json))

    def delete(self, path):
        return asyncio.run(self.request("DELETE", path))

    def close(self):
        pass


class EventSimulationApiTests(unittest.TestCase):

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.video = self.root / "evidence.mp4"
        self.video.write_bytes(b"0123456789abcdef")
        manifest = {
            "fps":
            30,
            "frame_count":
            6,
            "tracking_version":
            1,
            "trigger_time_seconds":
            .1,
            "frame_map": [{
                "index":
                i,
                "targets": [{
                    "track_id": "42",
                    "state": "observed",
                    "bbox": [.1, .2, .4, .7]
                }]
            } for i in range(6)]
        }
        self.video.with_suffix(".json").write_text(json.dumps(manifest), "utf8")
        self.engine = create_engine("sqlite://",
                                    connect_args={"check_same_thread": False},
                                    poolclass=StaticPool)
        Event.__table__.create(self.engine)
        EventSimulationJob.__table__.create(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.addCleanup(self.engine.dispose)
        with self.sessions() as db:
            db.add(
                Event(id=7,
                      title="逆行",
                      type="danger",
                      device_id="cam-1",
                      timestamp=datetime.now(),
                      video_path="/datasets/events/evidence.mp4",
                      meta_data={"trigger_val": 42},
                      status="pending"))
            db.commit()
        self.app = FastAPI()
        self.app.include_router(api.router, prefix="/api/v1")
        self.user = UserResponse(id=1, username="test", role="user")
        self.app.dependency_overrides[api.get_current_user] = lambda: self.user

        def database():
            with self.sessions() as db:
                yield db

        self.app.dependency_overrides[api.get_db] = database
        self.client = AsgiClient(self.app)
        self.addCleanup(self.client.close)
        for item in (patch.dict(evidence_tracking.EVENT_ROOTS, {"/datasets/events/": self.root},
                                clear=True), patch.object(storage, "ROOT", self.root / "private"),
                     patch.object(source, "runtime_signature", return_value=("runtime-v2", "cpu"))):
            item.start()
            self.addCleanup(item.stop)

    def create(self, **changes):
        return self.client.post("/api/v1/event-simulations/jobs", json={"event_id": 7, **changes})

    def test_reading_a_job_never_requests_an_exclusive_row_lock(self):
        job_id = self.create().json()["id"]
        from sqlalchemy.orm import Query
        # SQLite ignores FOR UPDATE in generated SQL; fail at the ORM boundary
        # so the regression is caught without requiring a production MySQL DB.
        with patch.object(Query, 'with_for_update', side_effect=AssertionError('read acquired a write lock')):
            response = self.client.get(f'/api/v1/event-simulations/jobs/{job_id}')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['id'], job_id)

    def test_delete_cleans_private_files_and_record_with_ownership_and_active_guards(self):
        job_id = self.create().json()["id"]
        url = f"/api/v1/event-simulations/jobs/{job_id}"
        folder = storage.job_folder(job_id)
        (folder / "presentation").mkdir()
        (folder / "presentation" / "oblique.mp4").write_bytes(b"result")
        self.user = UserResponse(id=2, username="other", role="user")
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertTrue(folder.exists())
        self.user = UserResponse(id=1, username="test", role="user")
        self.assertEqual(self.client.delete(url).status_code, 409)
        self.assertEqual(self.client.post(url + "/cancel").status_code, 200)
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertFalse(folder.exists())
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get("/api/v1/event-simulations/jobs").json()["total"], 0)
        self.assertEqual(self.video.read_bytes(), b"0123456789abcdef")

    def test_failed_file_cleanup_keeps_retryable_record(self):
        job_id = self.create().json()["id"]
        url = f"/api/v1/event-simulations/jobs/{job_id}"
        self.client.post(url + "/cancel")
        with patch.object(api.service, "remove_job_files", side_effect=PermissionError("busy")):
            self.assertEqual(self.client.delete(url).status_code, 503)
        self.assertEqual(self.client.get(url).json()["status"], "deleting")
        self.assertTrue(storage.job_folder(job_id).exists())
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertFalse(storage.job_folder(job_id).exists())

    def test_cleanup_refuses_escaped_paths_and_links(self):
        job_id = self.create().json()["id"]
        with patch.object(storage, "job_folder", return_value=self.root / "outside"):
            with self.assertRaises(ValueError):
                storage.remove_job_files(job_id)
        with patch.object(Path, "is_symlink", return_value=True):
            with self.assertRaises(ValueError):
                storage.remove_job_files(job_id)
        self.assertTrue(storage.job_folder(job_id).exists())

    def test_worker_terminal_state_waits_for_execution_lock_before_becoming_deletable(self):
        job_id = self.create().json()["id"]
        with self.sessions() as db:
            job = db.get(EventSimulationJob, job_id)
            job.status = "running"
            storage.atomic_json(storage.job_folder(job_id) / "progress.json", {
                "job_id": job_id, "fingerprint": job.fingerprint, "status": "cancelled"})
            db.commit()
        manager = EventSimulationManager(self.sessions)
        with storage.process_lock("execution") as locked:
            self.assertTrue(locked)
            self.assertFalse(manager._recover())
            self.assertEqual(self.client.get(f"/api/v1/event-simulations/jobs/{job_id}").json()["status"], "running")
            self.assertEqual(self.client.delete(f"/api/v1/event-simulations/jobs/{job_id}").status_code, 409)
        self.assertTrue(manager._recover())
        self.assertEqual(self.client.delete(f"/api/v1/event-simulations/jobs/{job_id}").status_code, 204)

    def test_history_is_owner_scoped_filtered_and_paginated(self):
        first = self.create().json()
        with self.sessions() as db:
            job = db.get(EventSimulationJob, first["id"])
            job.status = "failed"
            db.commit()
        second = self.create(retry=True).json()
        self.user = UserResponse(id=2, username="other", role="user")
        self.create()
        self.user = UserResponse(id=1, username="test", role="user")
        url = "/api/v1/event-simulations/jobs"
        response = self.client.get(url + "?limit=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        data = response.json()
        self.assertEqual(data["total"], 2)
        self.assertTrue(data["has_more"])
        self.assertEqual(data["items"][0]["id"], second["id"])
        self.assertEqual(data["items"][0]["title"], "逆行")
        older = self.client.get(url + "?limit=1&offset=1").json()
        self.assertEqual(older["items"][0]["id"], first["id"])
        self.assertFalse(older["has_more"])
        failed = self.client.get(url + "?status=failed&event_id=7").json()
        self.assertEqual([item["id"] for item in failed["items"]], [first["id"]])
        self.assertEqual(self.client.get(url + "?event_id=99").json()["items"], [])
        self.assertNotIn("fingerprint", response.text)
        self.assertNotIn(str(self.root), response.text)
        with self.sessions() as db:
            db.query(Event).filter(Event.id == 7).delete()
            db.commit()
        self.assertEqual(self.client.get(url).json()["total"], 2)
        for query in ("limit=51", "offset=-1", "status=unknown", "event_id=0"):
            self.assertEqual(self.client.get(url + "?" + query).status_code, 422)
        self.app.dependency_overrides.pop(api.get_current_user)
        self.assertEqual(self.client.get(url).status_code, 401)

    def test_source_is_authenticated_and_does_not_expose_filesystem_paths(self):
        response = self.client.get("/api/v1/event-simulations/source/7")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ready"])
        self.assertEqual(response.json()["source_target_id"], "42")
        self.assertNotIn(str(self.root), response.text)
        self.app.dependency_overrides.pop(api.get_current_user)
        self.assertEqual(self.client.get("/api/v1/event-simulations/source/7").status_code, 401)

    def test_repeated_navigation_reuses_task_and_requires_explicit_retry_after_failure(self):
        first = self.create().json()
        self.assertEqual(first["status"], "queued")
        self.assertEqual(self.create().json()["id"], first["id"])
        with self.sessions() as db:
            job = db.get(EventSimulationJob, first["id"])
            job.status = "failed"
            db.commit()
        self.assertEqual(self.create().json()["id"], first["id"])
        self.assertNotEqual(self.create(retry=True).json()["id"], first["id"])

    def test_changed_video_or_timing_metadata_invalidates_reuse(self):
        first = self.create().json()["id"]
        self.video.write_bytes(b"new evidence")
        second = self.create().json()["id"]
        self.assertNotEqual(first, second)
        manifest = json.loads(self.video.with_suffix(".json").read_text("utf8"))
        manifest["trigger_time_seconds"] = .12
        self.video.with_suffix(".json").write_text(json.dumps(manifest), "utf8")
        self.assertNotEqual(second, self.create().json()["id"])

    def test_ownership_cancellation_and_unknown_views_are_enforced(self):
        job = self.create().json()
        self.user = UserResponse(id=2, username="other", role="admin")
        self.assertEqual(
            self.client.get(f'/api/v1/event-simulations/jobs/{job["id"]}').status_code, 404)
        self.assertEqual(
            self.client.post(f'/api/v1/event-simulations/jobs/{job["id"]}/cancel').status_code, 404)
        self.user = UserResponse(id=1, username="test", role="user")
        cancelled = self.client.post(f'/api/v1/event-simulations/jobs/{job["id"]}/cancel')
        self.assertEqual(cancelled.json()["status"], "cancelled")
        self.assertTrue((storage.job_folder(job["id"]) / "cancel.json").exists())
        self.assertEqual(
            self.client.get(
                f'/api/v1/event-simulations/jobs/{job["id"]}/video/unknown').status_code, 404)

    def test_no_client_paths_and_unavailable_evidence_never_enqueue(self):
        self.assertEqual(self.create(video="C:/private/key.txt").status_code, 422)
        with self.sessions() as db:
            db.get(Event, 7).video_path = "/datasets/events/../outside.mp4"
            db.commit()
        self.assertFalse(self.client.get("/api/v1/event-simulations/source/7").json()["ready"])
        self.assertEqual(self.create().status_code, 409)
        with self.sessions() as db:
            self.assertEqual(db.query(EventSimulationJob).count(), 0)

    def test_source_video_has_authenticated_range_playback(self):
        response = self.client.get("/api/v1/event-simulations/source/7/video",
                                   headers={"Range": "bytes=2-5"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, b"2345")
        self.assertEqual(response.headers["content-range"], "bytes 2-5/16")
        self.assertEqual(
            self.client.get("/api/v1/event-simulations/source/7/video",
                            headers={
                                "Range": "bytes=20-"
                            }).status_code, 416)

    def test_viewer_role_and_missing_event_do_not_start_jobs(self):
        self.user = UserResponse(id=1, username="viewer", role="viewer")
        self.assertEqual(self.create().status_code, 403)
        self.user = UserResponse(id=1, username="test", role="user")
        self.assertEqual(self.create(event_id=999).status_code, 404)

    def test_only_complete_identity_bound_worker_artifacts_become_results(self):
        created = self.create().json()
        with self.sessions() as db:
            job = db.get(EventSimulationJob, created["id"])
            folder = storage.job_folder(job.id)
            storage.atomic_json(folder / "progress.json", {
                "job_id": job.id,
                "fingerprint": "wrong",
                "status": "completed"
            })
            with self.assertRaises(ValueError):
                sync_progress(job)
            artifacts = {}
            for name, filename in storage.ARTIFACTS.items():
                path = folder / "presentation" / filename
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"rendered video")
                artifacts[name] = {"bytes": path.stat().st_size, "sha256": source.file_hash(path)}
            storage.atomic_json(
                folder / "progress.json", {
                    "job_id": job.id,
                    "fingerprint": job.fingerprint,
                    "status": "completed",
                    "stage": "completed",
                    "progress": 100,
                    "message": "已完成",
                    "result": {
                        "artifacts": artifacts,
                        "target": {
                            "status": "matched",
                            "vehicle_ids": ["2"],
                            "note": "目标"
                        }
                    }
                })
            sync_progress(job)
            db.commit()
        result = self.client.get(f'/api/v1/event-simulations/jobs/{created["id"]}').json()
        self.assertEqual(set(result["views"]), set(storage.ARTIFACTS))
        self.assertNotIn("sha256", json.dumps(result))
        self.assertEqual(self.client.get(result["views"]["oblique"]).content, b"rendered video")

    def test_browser_playback_is_completed_owner_only_and_missing_data_keeps_video(self):
        created = self.create().json()
        url = f'/api/v1/event-simulations/jobs/{created["id"]}/playback'
        self.assertEqual(self.client.get(url).status_code, 409)
        with self.sessions() as db:
            job = db.get(EventSimulationJob, created["id"])
            job.status = "completed"
            artifacts = {}
            for name, filename in storage.ARTIFACTS.items():
                path = storage.job_folder(job.id) / "presentation" / filename
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"video")
                artifacts[name] = {"bytes": 5}
            job.result = {"artifacts": artifacts, "target": {"vehicle_ids": ["7"]}}
            db.commit()
        with patch.object(api, "load_playback", return_value={"schema_version": 1}) as load:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "private, no-store")
            self.assertEqual(load.call_args.kwargs["target_ids"], ["7"])
            self.user = UserResponse(id=2, username="other", role="user")
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(load.call_count, 1)
        self.user = UserResponse(id=1, username="test", role="user")
        with patch.object(api, "load_playback", side_effect=ValueError("bad metadata")):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(url.replace("/playback", "/video/oblique")).status_code, 200)

    def test_worker_connects_tracking_reconstruction_target_matching_and_rendering(self):
        from app.services.event_simulation import worker
        from app.reconstruction import tracking, camera_calibration
        from app.reconstruction.pipeline import inputs, calibration, reconstruction
        from app.services.event_simulation import rendering
        created = self.create().json()
        frames = [{
            "frame_index": i,
            "video_time_seconds": i / 30,
            "repeated": False,
            "padded": False
        } for i in range(6)]
        tracks = [{
            "track_id":
            8,
            "samples": [{
                "frame_index": i,
                "detector_bbox_xyxy": [10, 20, 40, 70]
            } for i in range(6)]
        }]
        loaded = (self.root, {
            "source": {
                "fps": 30,
                "width": 100,
                "height": 100
            }
        }, self.video, frames, tracks)
        vehicle = {"track_id": 2, "source_track_ids": ["8"], "states": [{} for _ in frames]}

        def build(loaded, geometry, output, config, **kwargs):
            output.mkdir()
            return {
                "vehicles": [vehicle],
                "scenario": {
                    "metadata": {}
                },
                "scope": {},
                "scale": 1,
                "policy": {
                    "calibration_checks_passed": True
                }
            }

        def render(context, output, targets, progress):
            self.assertEqual(targets, ["2"])
            self.assertIn("background", context)
            self.assertIn("source", context["summary"])
            output.mkdir()
            for name in storage.ARTIFACTS.values():
                (output / name).write_bytes(b"native-render-contract")
            progress("rendering", 99, "已生成视频")
            return {"frames": 6, "fps": 30}

        with patch.dict(sys.modules, {"torch": Mock()}), \
             patch.object(worker, "runtime_signature", return_value=("runtime-v2", "cpu")), \
             patch.object(inputs, "prepare", return_value=(self.video, {
                 "original_sha256": source.file_hash(self.video),
                 "full_source_selected": True,
                 "source_manifest_sha256": source.file_hash(self.video.with_suffix(".json"))})), \
             patch.object(tracking, "run") as detection, \
             patch.object(camera_calibration, "load_inputs", return_value=loaded), \
             patch.object(calibration, "resolve", return_value=({"camera": {}}, None)), \
             patch.object(reconstruction, "build", side_effect=build), \
             patch.object(rendering, "render_views", side_effect=render):
            worker.run(created["id"])
        detection.assert_called_once()
        progress = storage.read_json(storage.job_folder(created["id"]) / "progress.json")
        self.assertEqual(progress["status"], "completed")
        self.assertEqual(progress["result"]["target"]["vehicle_ids"], ["2"])
        with self.sessions() as db:
            job = db.get(EventSimulationJob, created["id"])
            sync_progress(job)
            db.commit()
        self.assertEqual(
            self.client.get(f'/api/v1/event-simulations/jobs/{created["id"]}').json()["status"],
            "completed")

    def test_cancelled_job_never_initializes_the_native_model(self):
        from app.services.event_simulation import worker
        from app.reconstruction import tracking
        created = self.create().json()
        self.client.post(f'/api/v1/event-simulations/jobs/{created["id"]}/cancel')
        with patch.object(tracking, "run") as detection:
            worker.run(created["id"])
        detection.assert_not_called()
        self.assertEqual(
            storage.read_json(storage.job_folder(created["id"]) / "progress.json")["status"],
            "cancelled")

    def test_worker_does_not_silently_reconstruct_a_truncated_event(self):
        from app.services.event_simulation import worker
        from app.reconstruction import tracking
        from app.reconstruction.pipeline import inputs
        created = self.create().json()
        preparation = {"original_sha256": source.file_hash(self.video), "full_source_selected": False,
                       "source_manifest_sha256": source.file_hash(self.video.with_suffix(".json"))}
        with patch.dict(sys.modules, {"torch": Mock()}), \
             patch.object(worker, "runtime_signature", return_value=("runtime-v2", "cpu")), \
             patch.object(inputs, "prepare", return_value=(self.video, preparation)), \
             patch.object(tracking, "run") as detection:
            worker.run(created["id"])
        detection.assert_not_called()
        self.assertEqual(storage.read_json(storage.job_folder(created["id"])/"progress.json")["status"], "needs_evidence")

    def test_corrupt_interrupted_job_does_not_block_queue_recovery(self):
        created = self.create().json()
        with self.sessions() as db:
            job = db.get(EventSimulationJob, created["id"])
            job.status = "running"
            db.commit()
        storage.atomic_json(
            storage.job_folder(created["id"]) / "progress.json", {"job_id": "wrong"})
        self.assertTrue(EventSimulationManager(self.sessions)._recover())
        result = self.client.get(f'/api/v1/event-simulations/jobs/{created["id"]}').json()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["stage"], "invalid_artifacts")

    def test_execution_lock_prevents_two_native_workers(self):
        with storage.process_lock("execution") as first:
            self.assertTrue(first)
            with storage.process_lock("execution") as second:
                self.assertFalse(second)


class TargetMatchingTests(unittest.TestCase):

    def test_follow_view_does_not_replace_an_absent_event_target_with_another_car(self):
        from app.reconstruction.presentation.cameras import choose_target
        actors = [{"track_id": 9}, {"track_id": 2}]
        self.assertEqual(choose_target(actors, 2, strict=True), {"track_id": 2})
        self.assertIsNone(choose_target(actors[:1], 2, strict=True))
        self.assertEqual(choose_target(actors[:1], 2), {"track_id": 9})

    def fixture(self):
        guidance = {
            "mode":
            "tracked",
            "frames": [{
                "frameIndex": i,
                "state": "observed",
                "bbox": [.1, .2, .4, .7]
            } for i in range(5)]
        }
        track = {
            "track_id": 8,
            "samples": [{
                "frame_index": i,
                "detector_bbox_xyxy": [10, 20, 40, 70]
            } for i in range(5)]
        }
        vehicle = {"track_id": 2, "source_track_ids": ["8"], "states": [{} for _ in range(5)]}
        return guidance, track, vehicle

    def test_ids_are_associated_by_temporal_observations_not_numeric_equality(self):
        guidance, track, vehicle = self.fixture()
        result = match_target(guidance, [track], [vehicle], [100, 100])
        self.assertEqual(result["vehicle_ids"], ["2"])
        self.assertEqual(result["source_track_id"], "8")

    def test_ambiguous_short_or_unreconstructed_targets_are_never_forced(self):
        guidance, track, vehicle = self.fixture()
        self.assertEqual(
            match_target(guidance, [track, {
                **track, "track_id": 9
            }], [vehicle], [100, 100])["status"], "ambiguous")
        self.assertEqual(
            match_target({
                **guidance, "frames": guidance["frames"][:1]
            }, [track], [vehicle], [100, 100])["vehicle_ids"], [])
        self.assertEqual(
            match_target(guidance, [track], [], [100, 100])["status"], "not_reconstructed")

    def test_application_runtime_has_no_research_imports(self):
        root = Path(__file__).resolve().parents[2] / "app"
        files = [
            *(root / "reconstruction").rglob("*.py"),
            *(root / "services/event_simulation").rglob("*.py")
        ]
        for path in files:
            for node in ast.walk(ast.parse(path.read_text("utf8"))):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse((node.module or "").startswith("experiments"), str(path))
                if isinstance(node, ast.Import):
                    self.assertFalse(
                        any(alias.name.startswith("experiments") for alias in node.names),
                        str(path))


if __name__ == "__main__":
    unittest.main()
