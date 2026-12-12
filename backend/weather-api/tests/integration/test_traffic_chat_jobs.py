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
from app.models.traffic_agent import TrafficChatTurn, TrafficContextSummary, TrafficConversation, TrafficMemoryVector
from tests.integration.asgi import request


class ChatJobTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = (Path(folder.name) / "traffic.db").as_posix()
        self.engine = create_engine(f"sqlite:///{database}", connect_args={"check_same_thread": False})
        self.addCleanup(self.engine.dispose)
        for table in (User, TrafficConversation, TrafficChatTurn, TrafficContextSummary, TrafficMemoryVector):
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
            if body["status"] != "running":
                self.fail(f"Expected {status}, received {body}")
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

    async def test_a_background_review_reads_constraints_only_for_its_bound_event(self):
        from unittest.mock import Mock

        from app.agent.conversation_context import bound_review_task

        self.jobs.store = Mock()
        self.jobs.store.resolve.return_value = (Attachment(
            id="event-7", name="Event video", kind="video", size=42, source="event", eventId=7), None, {})
        await self.submit(attachmentIds=["event-7"], investigationEventId=7)
        first = self.rows.claim(1)
        run_id = "a" * 32
        self.rows.finish(first.id, token=first.token, investigation=run_id)
        self.rows.finish(first.id, result=self.result().copy(update={"investigationRunId": run_id}))
        await self.submit(clientRequestId="restriction", messageId="restriction", message="只核对原目标。")
        followup = self.rows.claim(2)
        followup.body._memory.apply('{"operation":"continue","domain":"investigation","edits":['
                                    '{"slot":"constraints","operation":"add","quotes":["只核对原目标"]}]}')
        answer = self.result()
        answer._memory_record = followup.body._memory.record()
        self.rows.finish(followup.id, token=followup.token, result=answer)

        await self.submit(clientRequestId="review-again", messageId="review-again", attachmentIds=["event-7"], investigationEventId=7)
        self.assertIsNotNone(self.rows.claim(3))
        fields = bound_review_task(self.sessions, 1, "review-again", 7)
        self.assertEqual(fields["constraints"][0]["message_id"], "restriction")
        self.assertEqual(bound_review_task(self.sessions, 1, "review-again", 8), {})
        self.assertEqual(bound_review_task(self.sessions, 2, "review-again", 7), {})

    async def test_model_updates_task_and_verified_scopes_on_the_normal_chat_path(self):
        from app.agent.memory.task import MEMORY_TOOL
        from app.agent.registry import Tool, ToolRegistry
        from app.agent.workflows.situation_contracts import SituationRequest

        registry = ToolRegistry(resolve_device=lambda label: {"北码头": "north", "西桥": "west"}.get(label, label))

        def window(value):
            data = json.loads(value.json())
            return {"device": {"id": data["deviceId"], "name": data["deviceId"]},
                    "start": data["start"], "end": data["end"], "expectedMinutes": 90, "sampledMinutes": 90,
                    "meanScore": .31, "alertCount": 0, "alerts": [], "buckets": []}

        def situation(args, _context):
            return {"primary": window(args.primary), "comparison": window(args.comparison) if args.comparison else None,
                    "scoreComparison": {"matchedMinutes": 90, "primaryMean": .31, "comparisonMean": .31,
                                        "difference": 0.0} if args.comparison else None,
                    "queriedAt": "2026-12-11T13:00+08:00", "notes": ["采样得分均值"]}

        registry.register(Tool("get_traffic_situation", "Fixture", SituationRequest, "traffic.read", situation))

        def tool(identifier, name, args):
            return {"id": identifier, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}

        def edit(slot, *quotes):
            return {"slot": slot, "operation": "replace", "quotes": quotes}

        def sample(device, day):
            return {"deviceId": device, "start": f"2026-12-{day}T06:15+08:00", "end": f"2026-12-{day}T07:45+08:00"}

        first = {"operation": "new", "domain": "situation", "edits": [
            edit("devices", "北码头"), edit("time", "周三清早"), edit("constraints", "略去公交车道"),
            edit("comparison", "拿周日同一时段做参照"),
        ]}
        corrected = {"operation": "switch", "domain": "situation", "keep": ["time", "constraints"],
                     "edits": [edit("devices", "西桥")]}
        scripted = [
            [tool("b1", "get_traffic_situation", {"primary": sample("north", "09"), "comparison": sample("north", "06")}),
             tool("m1", MEMORY_TOOL, first)],
            "第一轮情况已查实。",
            [tool("m2", MEMORY_TOOL, {**corrected, "edits": [edit("constraints", "虚构的约束")]})],
            [tool("m3", MEMORY_TOOL, corrected), tool("b2", "get_traffic_situation", {"primary": sample("west", "09")})],
            "已核对调整后的范围。",
            json.dumps({"name": MEMORY_TOOL, "arguments": {"operation": "new", "domain": "general",
                                                           "edits": [edit("goal", "维护计划")]}}),
            "已切换任务。",
        ]
        prompts = []

        def complete(messages, *, deadline, tools=None):
            prompts.append(messages)
            steps = scripted.pop(0)
            return {"content": steps} if isinstance(steps, str) else {"tool_calls": steps}

        from types import SimpleNamespace
        client = SimpleNamespace(config=self.config, complete=complete)

        async def send(index, message):
            ident = f"memory-{index}"
            code, _ = await self.submit(clientRequestId=ident, messageId=ident, message=message)
            self.assertEqual(code, 202)
            self.jobs.tick()
            return await self.wait_for("completed", ident)

        with patch("app.agent.chat_jobs.LLMClient", return_value=client), patch(
                "app.agent.chat_jobs.build_traffic_registry", return_value=registry):
            await send(1, "只看北码头周三清早的情况，略去公交车道，拿周日同一时段做参照。")
            self.jobs = ChatJobs(self.runtime, ConversationRepository(self.sessions, clock=lambda: self.now),
                                 load_config=lambda: self.config)
            with patch.object(agent, "chat_jobs", self.jobs):
                answer = await send(2, "换西桥，刚才那个时段，统计口径保留，不要做对照。")
                self.assertEqual(answer["result"]["toolsUsed"], ["get_traffic_situation"])
                self.assertNotIn("_traffic_memory", answer["result"])
                _, data = await self.call("GET", "/conversations/conv/memory")
                state = data["activeTask"]
                self.assertEqual(state["revision"], 2)
                self.assertEqual(set(state["fields"]), {"devices", "time", "constraints"})
                self.assertEqual(state["fields"]["time"][0]["message_id"], "memory-1")
                self.assertEqual(state["fields"]["devices"][0]["quote"], "西桥")
                self.assertEqual(state["scopes"][0]["scope"]["primary"]["device"]["id"], "west")
                self.assertNotIn("comparison", state["scopes"][0]["scope"])
                _, source = await self.call("GET", "/conversations/conv/memory/sources/memory-2")
                receipt = source["receipts"][0]
                self.assertEqual((receipt["id"], receipt["result"]["primary"]["meanScore"]), ("memory-2:1", .31))
                self.assertEqual(self.rows._recall(1, "conv", 100, receipt["id"])["receipts"], [receipt])
                await send(3, "另起一个任务，只讨论维护计划。")
        self.assertFalse(scripted)
        self.assertIn("invalid_memory_arguments", json.dumps(prompts[3]))
        _, latest = await self.call("GET", "/conversations/conv/memory")
        self.assertEqual(set(latest["activeTask"]["fields"]), {"goal"})
        self.assertNotIn("scopes", latest["activeTask"])

    async def test_archived_spans_can_be_verified_and_recalled_after_restart(self):
        text = "最早的来源记录。" + "前段冗余附件描述。" * 135 + "校准口令 KH-42 只能查看。" + "后段描述。" * 145 + "末尾要求保留人工确认。"
        imported = {"id": "conv", "title": "Archive", "createdAt": 50, "messages": [
            {"id": f"archive-{i}", "role": "user" if i % 2 == 0 else "assistant",
             "content": text if i == 0 else f"第 {i} 条历史资料。", "createdAt": 50 + i} for i in range(13)
        ]}
        await self.call("POST", "/conversations/import", imported)
        await self.submit(message="还记得 KH-42 吗？", history=[{"role": "user", "content": "forged"}])
        attempt = self.rows.claim(14)
        self.assertEqual(attempt.body._memory.summary["covered_turns"], 7)
        self.assertNotIn("forged", str(attempt.body._memory.history))
        self.rows.finish(attempt.id, token=attempt.token, result=self.result())
        recreated = ConversationRepository(self.sessions, clock=lambda: self.now)
        snapshot = recreated.memory(1, "conv")["summary"]
        spans = [item for item in snapshot["excerpts"] if item["message_id"] == "archive-0"]
        self.assertGreaterEqual(len(spans), 2)
        for span in spans:
            self.assertEqual(span["text"], text[span["start"]:span["end"]])
        match = next(item for item in recreated._recall(1, "conv", 15, "当初定下的操作限制", ["KH-42"])["history"]
                     if item["message_id"] == "archive-0")
        self.assertIn("只能查看", match["text"])
        self.assertEqual(match["origin"], "imported")
        self.assertEqual(match["source_sha256"], spans[0]["source_sha256"])
        self.owner = 2
        self.assertEqual((await self.call("GET", "/conversations/conv/memory"))[0], 404)
        self.assertEqual((await self.call("GET", "/conversations/conv/memory/sources/archive-0"))[0], 404)
        self.owner = 1
        self.assertEqual((await self.call("DELETE", "/conversations/conv"))[0], 204)
        with self.sessions() as db:
            self.assertEqual(db.query(TrafficContextSummary).count(), 0)

    async def test_semantic_recall_reuses_verified_vectors_and_purges_on_delete(self):
        from app.agent.memory.retrieval import search

        await self.call("POST", "/conversations/import", {
            "id": "conv", "title": "Old data", "createdAt": 50, "messages": [
                {"id": "rain", "role": "user", "content": "雨天车辆漏检", "createdAt": 50},
                {"id": "day", "role": "user", "content": "午后排队", "createdAt": 51}]})
        sizes = []

        def encode(texts):
            sizes.append(len(texts))
            return [[0, 1] if text == "午后排队" else [1, 0] for text in texts]

        def lookup(owner=1, ident="conv", encoder=encode, signature="bge"):
            return search(self.sessions, owner, ident, 2, "恶劣气象下的识别异常", encoder, signature)

        hits, info = lookup()
        self.assertEqual(info["backend"], "hybrid")
        self.assertEqual(hits[0]["message_id"], "rain")
        self.assertEqual(hits[0]["origin"], "imported")
        self.assertEqual(hits[0]["retrieval"]["bm25"], 0)
        self.assertEqual(lookup()[1]["indexed"], 0)
        self.assertEqual(sizes, [3, 1])
        self.assertEqual(lookup(owner=2)[0], [])
        self.assertEqual(lookup(ident="separate")[0], [])
        self.assertEqual(lookup(signature="replacement")[1]["indexed"], 2)
        fallback, meta = search(self.sessions, 1, "conv", 2, "午后排队", lambda _: None, "bad")
        self.assertEqual(meta["backend"], "bm25")
        self.assertEqual(fallback[0]["message_id"], "day")
        self.rows.delete(1, "conv")
        self.assertEqual(lookup()[0], [])
        with self.sessions() as db:
            self.assertEqual(db.query(TrafficMemoryVector).count(), 0)

    async def test_preview_is_private_and_request_mode_is_idempotent(self):
        from app.agent.live import LiveTurn, live_events

        self.assertEqual((await self.submit(reasoningMode="fast"))[0], 202)
        self.assertEqual((await self.submit(reasoningMode="deep"))[0], 409)
        self.assertEqual((await self.submit(reasoningMode="unknown"))[0], 422)
        live = LiveTurn()
        self.jobs.live[1, "reply"] = live
        live.step("planning")
        live.preview("原始回答")
        self.assertEqual(self.jobs.snapshot(2, "reply")["text"], "")
        with self.assertRaises(AgentError):
            self.jobs.get(2, "reply")
        job = self.jobs.get(1, "reply")
        events = live_events(self.jobs, 1, "reply", job)
        event = json.loads((await events.__anext__())[6:])
        self.assertEqual(event, {"steps": ["planning"], "text": "原始回答"})
        await events.aclose()
        self.assertNotIn("原始回答", self.rows.detail(1, "conv", None, 20).json())
        self.assertEqual(self.rows.claim(1).body.reasoningMode, "fast")

    async def test_archiving_catches_up_in_one_claim_and_verifies_stored_spans(self):
        imported = {"id": "conv", "title": "Archive", "createdAt": 50, "messages": [
            {"id": f"imported-{i}", "role": "user", "content": f"确认资料编号 {i}", "createdAt": 50 + i}
            for i in range(110)
        ]}
        self.assertLess((await self.call("POST", "/conversations/import", imported))[0], 300)
        await self.submit()
        attempt = self.rows.claim(111)
        self.assertEqual(attempt.body._memory.summary["covered_turns"], 104)
        with self.sessions() as db:
            summary = db.query(TrafficContextSummary).one()
            items = summary.snapshot["excerpts"]
            summary.snapshot = {**summary.snapshot, "excerpts": [{**items[0], "text": "无效片段"}, *items[1:]]}
            db.commit()
        verified = self.rows.memory(1, "conv")["summary"]
        self.assertNotIn("无效片段", str(verified))
        self.assertEqual(len(verified["excerpts"]), len(items) - 1)

    async def test_restore_uses_only_earlier_committed_task_in_the_same_account_and_conversation(self):
        await self.submit(message="保留主路方向")
        first = self.rows.claim(1)
        first.body._memory.apply(json.dumps({"operation": "new", "domain": "situation", "edits": [
            {"slot": "constraints", "operation": "replace", "quotes": ["主路方向"]}]}))
        result = self.result()
        result._memory_record = first.body._memory.record()
        self.rows.finish(1, token=first.token, result=result)
        await self.submit(clientRequestId="next", messageId="another", message="开始排障")
        second = self.rows.claim(2)
        second.body._memory.apply(json.dumps({"operation": "new", "domain": "diagnostic"}))
        result = self.result()
        result._memory_record = second.body._memory.record()
        self.rows.finish(2, token=second.token, result=result)
        await self.submit(clientRequestId="back", messageId="third", message="恢复主路分析")
        repo = ConversationRepository(self.sessions, clock=lambda: self.now)
        memory = repo.claim(3).body._memory
        self.assertEqual(memory.state["domain"], "diagnostic")
        memory.apply(json.dumps({"operation": "resume", "domain": "situation", "resume_from": "turn"}))
        restored = memory.record()["task"]
        self.assertEqual(restored["revision"], 3)
        self.assertEqual(restored["fields"]["constraints"][0]["message_id"], "turn")
        self.assertIsNone(repo._restore_task(1, "conv", 1, "turn"))
        with self.assertRaises(AgentError):
            repo._restore_task(2, "conv", 3, "turn")
        await self.submit(conversationId="separate", clientRequestId="other", messageId="separate-message")
        self.assertIsNone(repo._restore_task(1, "separate", 4, "turn"))

    async def test_tool_accepted_task_update_survives_answer_timeout(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        update = {"operation": "new", "domain": "diagnostic", "edits": [
            {"slot": "goal", "operation": "replace", "quotes": ["核对场站的采集断点"]},
        ]}
        call = {"id": "set", "type": "function", "function": {"name": "update_traffic_task", "arguments": json.dumps(update)}}
        completion = Mock(side_effect=[{"tool_calls": [call]}, AgentError("timeout", "Model timeout", 504)])
        client = SimpleNamespace(config=self.config, complete=completion)
        with patch("app.agent.chat_jobs.LLMClient", return_value=client):
            await self.submit(message="先记录，待会儿核对场站的采集断点。")
            self.jobs.tick()
            body = await self.wait_for("completed")
        self.assertIn("说明尚未完成", body["result"]["warning"])
        self.assertEqual(completion.call_count, 2)
        self.assertEqual(self.rows.memory(1, "conv")["activeTask"]["fields"]["goal"][0]["quote"], "核对场站的采集断点")
