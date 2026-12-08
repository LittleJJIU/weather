import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.api.v1 import inspection_agent as api
from app.models.inspection import InspectionTurn
from app.services.inspection_agent import orchestrator
from app.services.inspection_agent.tool_registry import ALARM_TOOL, KNOWLEDGE_TOOL
import tests.integration.test_inspection_agent_tools as alarm_fixtures
import tests.integration.test_inspection_conversations as conversation_tests
from tests.integration.test_inspection_agent_rag_tool import PassBudget, assistant_calls, final, tool_call


USER = SimpleNamespace(id=1, username="citation-user", role="admin")


def chunk(number):
    return {
        "source_id": f"doc-{number}#chunk-{number}",
        "chunk_id": f"chunk-{number}",
        "document_id": f"doc-{number}",
        "title": f"合成引用测试文档{number}（非官方资料）",
        "section": f"测试章节{number}",
        "page": number,
        "source": f"fixture/document-{number}.md",
        "document_version": "fixture-1",
        "knowledge_status": "verified",
        "approval_status": "已批准测试资料",
        "vector_score": 0.9 - number / 100,
        "rank": number,
        "content": f"第{number}条合成证据，仅用于测试。",
        "content_truncated": False,
    }


def result(count):
    chunks = [chunk(index) for index in range(1, count + 1)]
    return {"success": True, "source": "inspection_knowledge", "query": "测试",
            "found": bool(chunks), "code": "knowledge_found" if chunks else "knowledge_no_match",
            "returned_count": len(chunks), "chunks": chunks}


class CitationOrchestratorTest(unittest.TestCase):
    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        self.tool_runtime = install_runtime(self)

    def execute(self, replies, knowledge_result=None, question="Go1怎么使用？"):
        handler = MagicMock(return_value=knowledge_result if knowledge_result is not None else result(1))
        alarm = MagicMock(return_value={"success": True, "source": "alarm", "total": 0,
                                       "returned_count": 0, "records": []})
        tools = {ALARM_TOOL.name: replace(ALARM_TOOL, handler=alarm),
                 KNOWLEDGE_TOOL.name: replace(KNOWLEDGE_TOOL, handler=handler, cache_ttl=0)}
        sources, trace = [], []
        with patch.object(orchestrator, "TOOLS", tools), \
                patch.object(orchestrator, "TokenBudgetManager", return_value=PassBudget()), \
                patch.object(orchestrator, "complete_turn",
                             side_effect=[(reply, "qwen-test") for reply in replies]), \
                patch.object(orchestrator, "now_shanghai", return_value=alarm_fixtures.NOW):
            answer, model = orchestrator.run_legacy_agent(
                [{"role": "user", "content": question}], "citation-request",
                USER, "token", trace, sources)
        return answer, sources, trace, handler, alarm

    def knowledge_call(self, ident="knowledge-1"):
        return assistant_calls(tool_call(
            "search_inspection_knowledge", '{"query":"Go1使用","top_k":3}', ident))

    def test_single_source_is_server_bound(self):
        answer, sources, trace, _, _ = self.execute([
            self.knowledge_call(), final("根据测试证据回答。")])
        self.assertEqual(answer, "根据测试证据回答。")
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0], {
            "document_id": "doc-1", "chunk_id": "chunk-1",
            "title": "合成引用测试文档1（非官方资料）", "section": "测试章节1"})
        tool_payload = next(item["result"] for item in trace if item["event"] == "tool")
        self.assertNotIn("citation_id", tool_payload["chunks"][0])
        self.assertEqual(sources[0]["chunk_id"], tool_payload["chunks"][0]["chunk_id"])

    def test_multiple_sources_follow_actual_retrieval_order(self):
        answer, sources, *_ = self.execute([
            self.knowledge_call(), final("根据检索资料给出两项说明。")], result(2))
        self.assertEqual([item["chunk_id"] for item in sources], ["chunk-1", "chunk-2"])

    def test_answer_does_not_require_visible_citation_numbers(self):
        answer, sources, trace, *_ = self.execute([
            self.knowledge_call(), final("依据本轮检索内容回答，不附加来源编号。")])
        self.assertEqual(answer, "依据本轮检索内容回答，不附加来源编号。")
        self.assertEqual([item["chunk_id"] for item in sources], ["chunk-1"])
        self.assertEqual(sum(item["event"] == "model" for item in trace), 2)

    def test_no_match_and_alarm_answer_have_no_sources(self):
        answer, sources, *_ = self.execute([
            self.knowledge_call(), final("当前没有可靠的知识文档依据。")], result(0))
        self.assertEqual(sources, [])
        alarm_call = assistant_calls(tool_call("get_recent_alarms", '{}', "alarm-1"))
        answer, sources, _, knowledge_handler, alarm = self.execute(
            [alarm_call, final("当前告警总数为0。")], question="查询裂缝告警")
        self.assertEqual(sources, [])
        knowledge_handler.assert_not_called()
        alarm.assert_called_once()


class CitationPersistenceTest(unittest.TestCase):
    setUp = conversation_tests.InspectionConversationsTest.setUp
    make_engine = conversation_tests.InspectionConversationsTest.make_engine
    make_app = conversation_tests.InspectionConversationsTest.make_app
    create = conversation_tests.InspectionConversationsTest.create
    chat = conversation_tests.InspectionConversationsTest.chat
    detail = conversation_tests.InspectionConversationsTest.detail

    def test_sources_persist_replay_restore_and_remain_user_scoped(self):
        ident = self.create()
        source = {"document_id": "doc-real", "chunk_id": "chunk-real",
                  "title": "已验证测试文档", "section": "连接说明"}
        legacy = {"id": "[1]", "documentId": "doc-real", "chunkId": "chunk-real",
                  "title": "已验证测试文档", "section": "连接说明", "page": None,
                  "version": "1.0", "excerpt": "旧版摘录"}
        self.assertEqual(api.KnowledgeSource(**legacy).dict(), source)

        def cited(_messages, _request_id, _user, _token, _trace, sources, **_kwargs):
            sources.append(dict(source))
            return "依据检索内容回答。", "qwen-test"

        with patch.object(api, "run_agent", side_effect=cited) as model:
            first = self.chat(ident, message="Go1连接", request_id="citation-idempotent")
            replay = self.chat(ident, message="Go1连接", request_id="citation-idempotent")
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json(), replay.json())
        self.assertEqual(first.json()["sources"], [source])
        model.assert_called_once()
        with self.sessions() as db:
            self.assertEqual(db.query(InspectionTurn).one().response["sources"], [source])

        detail = self.detail(ident).json()
        self.assertEqual(detail["messages"][0]["sources"], [])
        self.assertEqual(detail["messages"][1]["sources"], [source])
        other = self.create(title="另一个会话")
        self.assertEqual(self.detail(other).json()["messages"], [])
        self.assertEqual(self.detail(ident).json()["messages"][1]["sources"], [source])

        denied = self.client.get(
            conversation_tests.ROOT + "/conversations/" + ident,
            headers=self.headers["b"])
        self.assertEqual(denied.status_code, 404)
        self.assertNotIn("doc-real", denied.text)


if __name__ == "__main__":
    unittest.main()
