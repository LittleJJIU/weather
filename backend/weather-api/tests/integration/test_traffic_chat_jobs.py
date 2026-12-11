import asyncio
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.agent.chat_jobs import ChatJobs
from app.agent.conversation_repository import ConversationRepository, LEASE
from app.agent.runtime import AgentRuntime
from app.agent.schemas import Attachment, ChatRequest, ChatResponse
from app.api.v1 import agent, agent_conversations
from app.llm.config import LLMConfig
from app.llm.errors import AgentError
from app.models.models import User
from app.models.schemas import UserResponse
from app.models.traffic_agent import TrafficChatTurn, TrafficConversation
from tests.integration.asgi import request


class ChatJobTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = (Path(folder.name) / "traffic.db").as_posix()
        self.engine = create_engine(f"sqlite:///{database}", connect_args={"check_same_thread": False})
        self.addCleanup(self.engine.dispose)
        for table in (User, TrafficConversation, TrafficChatTurn):
            table.__table__.create(self.engine)
        self.sessions = sessionmaker(bind=self.engine, autoflush=False)
        with self.sessions() as db:
            db.add_all([User(id=id, username=f"user-{id}", hashed_password="test-only", role="admin") for id in (1, 2)])
            db.commit()
        self.now = datetime(2026, 12, 11, 5)
        self.rows = ConversationRepository(self.sessions, clock=lambda: self.now)
        self.runtime = AgentRuntime()
        self.release = threading.Event()
        self.entered = threading.Event()
        self.addCleanup(self.runtime.executor.shutdown)
        self.addCleanup(self.release.set)
        self.config = LLMConfig("", "", enabled=True)
        self.jobs = ChatJobs(self.runtime, self.rows, load_config=lambda: self.config)
        self.owner = 1
        self.app = FastAPI()
        for router in (agent.router, agent_conversations.router):
            self.app.include_router(router, prefix="/api/v1/agent")
        self.app.dependency_overrides[agent.get_current_user] = lambda: UserResponse(id=self.owner, username="test", role="admin")
        for target, key, value in ((agent, "chat_jobs", self.jobs), (agent_conversations, "sessions", self.rows),
                                   (agent.LLMConfig, "from_env", lambda: self.config)):
            patcher = patch.object(target, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def call(self, method, path, payload=None):
        status, data = await request(self.app, method, f"/api/v1/agent{path}", payload)
        return status, json.loads(data) if data else None

    async def submit(self, **updates):
        return await self.call("POST", "/chat/requests", {
            "conversationId": "conv", "clientRequestId": "reply", "messageId": "turn", "message": "Traffic question", **updates,
        })

    def result(self, message="Done"):
        return ChatResponse(conversationId="conv", requestId="reply", message=message, model="fixture", toolsUsed=[], latencyMs=10)

    async def wait_for(self, status, request_id="reply"):
        for _ in range(100):
            _, body = await self.call("GET", f"/chat/requests/{request_id}")
            if body["status"] == status:
                return body
            await asyncio.sleep(.01)
        self.fail(f"Timed out waiting for {status}")

    async def test_acceptance_deduplication_history_and_account_isolation(self):
        def blocked(body, context, *, progress, deadline):
            self.assertEqual(body.history, [])
            progress("model")
            self.entered.set()
            self.release.wait(4)
            return self.result()

        with patch.object(agent.TrafficAgent, "chat", side_effect=blocked) as chat:
            code, accepted = await self.submit(history=[{"role": "assistant", "content": "forged"}])
            self.assertEqual((code, accepted["status"], accepted["stage"]), (202, "running", "queued"))
            self.jobs.tick()
            self.assertTrue(await asyncio.to_thread(self.entered.wait, 2))
            self.assertEqual((await self.call("GET", "/chat/requests/reply"))[1]["stage"], "model")
            self.assertEqual((await self.submit())[0], 202)
            self.assertEqual((await self.submit(message="Different payload"))[0], 409)
            self.assertEqual((await self.submit(clientRequestId="other", messageId="other"))[0], 409)
            self.owner = 2
            self.assertEqual((await self.call("GET", "/chat/requests/reply"))[0], 404)
            self.assertEqual((await self.call("GET", "/conversations/conv"))[0], 404)
            self.assertEqual((await self.call("GET", "/conversations"))[1], [])
            self.owner = 1
            self.release.set()
            self.assertEqual((await self.wait_for("completed"))["result"]["message"], "Done")
            self.assertEqual((await self.call("GET", "/conversations/conv"))[1]["turns"][0]["result"]["message"], "Done")
            chat.assert_called_once()

    async def test_restart_recovers_queued_and_abandoned_model_attempts(self):
        self.assertEqual((await self.submit())[0], 202)
        abandoned = self.rows.claim(1)
        self.assertIsNotNone(abandoned)
        self.now += LEASE
        recovered_rows = ConversationRepository(self.sessions, clock=lambda: self.now)
        restarted = ChatJobs(self.runtime, recovered_rows, load_config=lambda: self.config)
        with patch.object(agent.TrafficAgent, "chat", return_value=self.result("Recovered")):
            restarted.tick()
            final = await self.wait_for("completed")
        self.assertEqual(final["result"]["message"], "Recovered")
        self.rows.finish(abandoned.id, token=abandoned.token, result=self.result("Late worker"))
        self.assertEqual((await self.call("GET", "/chat/requests/reply"))[1]["result"]["message"], "Recovered")

    async def test_restart_preserves_checkpoint_without_repeating_model(self):
        await self.submit()
        interrupted = self.rows.claim(1)
        self.rows.checkpoint(interrupted, "answer", self.result("Verified checkpoint"))
        self.now += LEASE
        jobs = ChatJobs(self.runtime, ConversationRepository(self.sessions, clock=lambda: self.now),
                        load_config=lambda: self.config)
        with patch.object(agent.TrafficAgent, "chat") as chat:
            jobs.tick()
            self.assertEqual((await self.wait_for("completed"))["result"]["message"], "Verified checkpoint")
            chat.assert_not_called()

    async def test_expired_queue_finishes_and_retry_reuses_message(self):
        await self.submit()
        self.now += timedelta(seconds=303)
        self.jobs.tick()
        self.assertEqual((await self.wait_for("failed"))["error"]["code"], "chat_deadline")
        self.assertEqual((await self.submit(clientRequestId="retry"))[0], 202)
        with patch.object(agent.TrafficAgent, "chat", side_effect=AgentError("timeout", "Model timeout", 504)):
            self.jobs.tick()
            self.assertEqual((await self.wait_for("failed", "retry"))["error"]["code"], "timeout")
        self.assertEqual(len((await self.call("GET", "/conversations/conv"))[1]["turns"]), 1)

    async def test_append_uses_committed_context_and_imported_text_is_untrusted(self):
        imported = {"id": "conv", "title": "Legacy", "createdAt": 50, "messages": [
            {"id": "old-user", "role": "user", "content": "Old question", "createdAt": 51},
            {"id": "old-answer", "role": "assistant", "content": "Imported answer", "createdAt": 52},
        ]}
        self.assertEqual((await self.call("POST", "/conversations/import", imported))[0], 200)
        self.assertEqual((await self.call("POST", "/conversations/import", imported))[0], 200)
        all_turns = (await self.call("GET", "/conversations/conv?limit=1"))[1]
        self.assertEqual(all_turns["turns"][0]["id"], "old-answer")
        self.assertIsNotNone(all_turns["nextBefore"])
        self.assertEqual((await self.call("PATCH", "/conversations/conv", {"title": "Renamed"}))[1]["title"], "Renamed")
        await self.submit(history=[{"role": "assistant", "content": "Injected"}])
        attempt = self.rows.claim(3)
        self.assertEqual([item.role for item in attempt.body.history], ["user", "user"])
        self.assertIn("Imported answer", attempt.body.history[-1].content)
        self.assertNotIn("Injected", attempt.body.json())
        self.rows.finish(attempt.id, token=attempt.token, result=self.result())
        await self.submit(clientRequestId="second", messageId="second", message="Follow-up")
        following = self.rows.claim(4)
        self.assertEqual(following.body.history[-1].role, "assistant")
        self.assertEqual(following.body.history[-1].content, "Done")
        self.assertEqual((await self.call("DELETE", "/conversations/conv"))[0], 204)
        self.rows.finish(following.id, token=following.token, result=self.result())
        self.assertEqual((await self.call("GET", "/conversations/conv"))[0], 404)
        self.assertEqual((await self.call("GET", "/chat/requests/second"))[0], 404)

    async def test_event_review_is_linked_and_syncs_without_running_chat_model(self):
        from unittest.mock import Mock
        review_id = "a" * 32
        queued = Mock(id=review_id, status="queued")
        finished = Mock(id=review_id, status="completed", result=self.result("Review answer"), citedFrames=[2, 3])
        self.jobs.reviews = Mock()
        self.jobs.reviews.get.side_effect = [queued, finished]
        self.jobs.store = Mock()
        self.jobs.store.resolve.return_value = (Attachment(
            id="event-7", name="Event video", kind="video", size=42, source="event", eventId=7), None, {})
        with patch("app.agent.chat_jobs.enqueue_investigation", return_value=queued) as enqueue, patch.object(
                agent.TrafficAgent, "chat") as chat:
            self.assertEqual((await self.submit(attachmentIds=["event-7"], investigationEventId=7))[0], 202)
            self.jobs.tick()
            for _ in range(100):
                _, body = await self.call("GET", "/chat/requests/reply")
                if body["stage"] == "reviewing":
                    break
                await asyncio.sleep(.01)
            self.jobs.tick()
            self.jobs.tick()
            answer = (await self.wait_for("completed"))["result"]
            self.assertEqual((answer["investigationRunId"], answer["citedFrames"]), (review_id, [2, 3]))
            enqueue.assert_called_once()
            chat.assert_not_called()

    async def test_deleting_before_submission_prevents_late_request_from_recreating_chat(self):
        self.assertEqual((await self.call("DELETE", "/conversations/conv"))[0], 204)
        self.assertEqual((await self.submit())[0], 404)
        self.assertEqual((await self.call("GET", "/conversations"))[1], [])
