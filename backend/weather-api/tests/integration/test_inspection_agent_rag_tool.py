import copy
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.services.inspection_agent import orchestrator
from app.services.inspection_agent.query_context import (
    requires_alarm_query,
    requires_knowledge_search,
    resolve_query_context,
)
from app.services.inspection_agent.time_ranges import ToolInputError
from app.services.inspection_agent.token_budget import TokenBudgetManager
from app.services.inspection_agent.memory.config import TokenBudgetSettings
from app.services.inspection_agent.tool_registry import (
    ALARM_TOOL,
    KNOWLEDGE_TOOL,
    validate_arguments,
)
from app.services.inspection_agent.tools import knowledge
import tests.integration.test_inspection_agent_tools as alarm_fixtures


USER = SimpleNamespace(id=17, username="rag-user", role="admin")
NOW = alarm_fixtures.NOW


def tool_call(name, arguments, ident):
    return {"id": ident, "type": "function", "function": {
        "name": name, "arguments": arguments}}


def assistant_calls(*calls):
    return {"role": "assistant", "content": None, "tool_calls": list(calls)}


def final(content):
    return {"role": "assistant", "content": content}


def knowledge_result(found=True):
    chunks = [{
        "source_id": "fixture-doc#fixture-chunk",
        "chunk_id": "fixture-chunk",
        "document_id": "fixture-doc",
        "title": "合成测试资料（非官方文档）",
        "section": "测试章节",
        "page": None,
        "source": "synthetic-test-fixture.md",
        "document_version": "fixture-1",
        "knowledge_status": "verified",
        "approval_status": "已批准",
        "vector_score": 0.9,
        "rank": 1,
        "content": "仅用于自动化测试的知识内容。",
        "content_truncated": False,
    }] if found else []
    return {"success": True, "source": "inspection_knowledge", "query": "测试",
            "found": found, "code": "knowledge_found" if found else "knowledge_no_match",
            "returned_count": len(chunks), "chunks": chunks}


class PassBudget:
    def fit(self, messages, *_args, **_kwargs):
        return list(messages)


class AgentRagToolTest(unittest.TestCase):
    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        self.tool_runtime = install_runtime(self)

    def run_agent(self, question, replies, knowledge_handler=None, alarm_handler=None,
                  messages=None, trace=None):
        knowledge_handler = knowledge_handler or MagicMock(return_value=knowledge_result())
        alarm_handler = alarm_handler or MagicMock(return_value={
            "success": True, "source": "synthetic-alarm-fixture", "total": 2,
            "returned_count": 0, "records": [], "type": None,
            "start_time": "2026-10-27 12:30:00", "end_time": "2026-10-30 12:30:00"})
        tools = {
            ALARM_TOOL.name: replace(ALARM_TOOL, handler=alarm_handler),
            KNOWLEDGE_TOOL.name: replace(KNOWLEDGE_TOOL, handler=knowledge_handler, cache_ttl=0),
        }
        trace = trace if trace is not None else []
        with patch.object(orchestrator, "TOOLS", tools), \
                patch.object(orchestrator, "TokenBudgetManager", return_value=PassBudget()), \
                patch.object(orchestrator, "complete_turn", side_effect=[(item, "test-qwen") for item in replies]), \
                patch.object(orchestrator, "now_shanghai", return_value=NOW):
            result = orchestrator.run_legacy_agent(
                messages or [{"role": "user", "content": question}],
                "rag-request", USER, "token", trace)
        return result, trace, knowledge_handler, alarm_handler

    def test_a_greeting_does_not_require_knowledge(self):
        result, trace, knowledge_handler, alarm_handler = self.run_agent("你好", [final("你好")])
        self.assertEqual(result[0], "你好")
        knowledge_handler.assert_not_called()
        alarm_handler.assert_not_called()
        self.assertFalse(requires_knowledge_search("你好"))
        self.assertTrue(requires_knowledge_search("Go1的连接方式"))

    def test_b_c_d_document_questions_use_knowledge_tool(self):
        self.assertIn("knowledge_status", orchestrator.SYSTEM_PROMPT)
        self.assertIn("尚未正式批准", orchestrator.SYSTEM_PROMPT)
        examples = [
            "Go1 EDU怎么连接？",
            "裂缝识别的像素宽度是什么意思？",
            "机器狗巡检SOP有哪些步骤？",
        ]
        for index, question in enumerate(examples):
            with self.subTest(question=question):
                call = assistant_calls(tool_call(
                    "search_inspection_knowledge",
                    json.dumps({"query": question, "top_k": 3}, ensure_ascii=False),
                    f"knowledge-{index}"))
                result, trace, handler, alarm_handler = self.run_agent(
                    question, [call, final("依据检索内容回答。")])
                self.assertEqual(result[0], "依据检索内容回答。")
                handler.assert_called_once()
                alarm_handler.assert_not_called()
                event = next(item for item in trace if item["event"] == "tool")
                self.assertTrue(event["knowledge_search_completed"])
                self.assertTrue(event["knowledge_has_evidence"])

    def test_e_alarm_query_requires_only_real_alarm_success(self):
        question = "最近三天危险裂缝告警有多少？"
        call = assistant_calls(tool_call(
            "get_recent_alarms", '{"days":3,"type":"DANGER"}', "alarm-1"))
        result, _, knowledge_handler, alarm_handler = self.run_agent(
            question, [call, final("真实告警总数为2。")])
        self.assertEqual(result[0], "真实告警总数为2。")
        alarm_handler.assert_called_once()
        knowledge_handler.assert_not_called()

    def test_f_follow_up_inherits_time_and_requeries_alarm(self):
        messages = [
            {"role": "user", "content": "最近三天告警"},
            {"role": "assistant", "content": "上一轮结果"},
            {"role": "user", "content": "危险的呢"},
        ]
        resolution = resolve_query_context(messages, NOW)
        self.assertEqual(resolution.time_range, {"days": 3})
        self.assertEqual(resolution.alarm_type, "DANGER")
        call = assistant_calls(tool_call(
            "get_recent_alarms", '{"days":7,"type":"DANGER"}', "alarm-follow"))
        result, trace, _, alarm_handler = self.run_agent(
            "危险的呢", [call, final("危险裂缝筛选完成。")], messages=messages)
        self.assertEqual(result[0], "危险裂缝筛选完成。")
        args = alarm_handler.call_args.args[1]
        self.assertEqual((args["days"], args["type"]), (3, "DANGER"))

    def test_g_danger_handling_is_knowledge_not_realtime_data(self):
        question = "危险裂缝如何处理？"
        self.assertFalse(requires_alarm_query(question))
        self.assertTrue(requires_knowledge_search(question))
        call = assistant_calls(tool_call(
            "search_inspection_knowledge",
            json.dumps({"query": question}, ensure_ascii=False), "knowledge-danger"))
        _, _, knowledge_handler, alarm_handler = self.run_agent(
            question, [call, final("按检索到的流程处理。")])
        knowledge_handler.assert_called_once()
        alarm_handler.assert_not_called()

    def test_h_mixed_question_executes_both_tools(self):
        question = "最近一周危险裂缝告警有多少，巡检SOP如何处置？"
        calls = assistant_calls(
            tool_call("get_recent_alarms", '{"days":7,"type":"DANGER"}', "alarm-mixed"),
            tool_call("search_inspection_knowledge",
                      json.dumps({"query": "巡检SOP处置", "top_k": 3}, ensure_ascii=False),
                      "knowledge-mixed"),
        )
        alarm_handler = MagicMock(return_value={
            "success": True, "source": "synthetic-alarm-fixture", "total": 1,
            "returned_count": 1, "records": [{"id": 7, "type": "DANGER"}],
            "type": "DANGER", "start_time": "2026-10-28 12:30:00",
            "end_time": "2026-11-04 12:30:00"})
        pending_sop = knowledge_result()
        pending_sop["chunks"][0]["approval_status"] = "未审批 / 待审核"
        knowledge_handler = MagicMock(return_value=pending_sop)
        result, trace, knowledge_handler, alarm_handler = self.run_agent(
            question, [calls, final("最近一周查询到1条危险裂缝告警；处置建议来自待审核SOP，尚未正式批准。")],
            knowledge_handler=knowledge_handler, alarm_handler=alarm_handler)
        self.assertEqual(result[0], "最近一周查询到1条危险裂缝告警；处置建议来自待审核SOP，尚未正式批准。")
        knowledge_handler.assert_called_once()
        alarm_handler.assert_called_once()
        alarm_args = alarm_handler.call_args.args[1]
        self.assertEqual((alarm_args["days"], alarm_args["type"]), (7, "DANGER"))
        events = [item for item in trace if item["event"] == "tool"]
        alarm_event = next(item for item in events if item["name"] == "get_recent_alarms")
        knowledge_event = next(item for item in events if item["name"] == "search_inspection_knowledge")
        self.assertTrue(alarm_event["alarm_query_succeeded"])
        self.assertEqual(alarm_event["result"]["total"], 1)
        self.assertTrue(knowledge_event["knowledge_search_completed"])
        self.assertEqual(knowledge_event["result"]["chunks"][0]["knowledge_status"], "verified")
        self.assertIn("未审批", knowledge_event["result"]["chunks"][0]["approval_status"])
        self.assertNotIn("1处", result[0])

    def test_alarm_failure_is_not_hidden_by_knowledge_success(self):
        question = "最近三天告警有多少，巡检SOP如何处置？"
        calls = assistant_calls(
            tool_call("get_recent_alarms", '{"days":3}', "alarm-failed"),
            tool_call("search_inspection_knowledge", '{"query":"巡检SOP处置"}', "knowledge-ok"),
        )
        alarm_handler = MagicMock(return_value={"success": False, "code": "alarm_unavailable"})
        with self.assertRaises(HTTPException) as failure:
            self.run_agent(question, [calls, final("不能用知识结果掩盖告警失败。"), final("仍失败")],
                           alarm_handler=alarm_handler)
        self.assertEqual(failure.exception.detail["code"], "alarm_query_incomplete")

    def test_i_empty_knowledge_can_answer_no_basis_but_unavailable_cannot(self):
        question = "Go1 EDU怎么连接？"
        call = assistant_calls(tool_call(
            "search_inspection_knowledge", json.dumps({"query": question}, ensure_ascii=False), "empty"))
        empty = MagicMock(return_value=knowledge_result(found=False))
        result, trace, _, _ = self.run_agent(
            question, [call, final("当前知识库没有检索到相关依据。")], knowledge_handler=empty)
        self.assertIn("没有检索到", result[0])
        event = next(item for item in trace if item["event"] == "tool")
        self.assertTrue(event["knowledge_search_completed"])
        self.assertFalse(event["knowledge_has_evidence"])

        unavailable = MagicMock(side_effect=knowledge.KnowledgeToolError(
            "knowledge_unavailable", "知识库暂不可用。"))
        answer, failed_trace, _, _ = self.run_agent(
            question, [call, final("当前无法访问项目知识库，尚未核实项目连接配置。一般可检查 IP 与路由。")],
            knowledge_handler=unavailable)
        self.assertIn("一般可检查", answer[0])
        self.assertEqual(failed_trace[-1]["knowledge_execution"]["state"], "FAILED")

    def test_j_invalid_duplicate_unknown_and_third_round_are_closed(self):
        with self.assertRaises(ToolInputError):
            validate_arguments(KNOWLEDGE_TOOL, '{"query":"x","url":"http://evil"}', "x", NOW)
        for raw in ('{}', '{"query":""}', '{"query":"x","top_k":6}',
                    '{"query":"x","top_k":true}', '{"query":"x","query":"y"}'):
            with self.subTest(raw=raw), self.assertRaises(ToolInputError):
                validate_arguments(KNOWLEDGE_TOOL, raw, "x", NOW)

        duplicate = assistant_calls(
            tool_call("search_inspection_knowledge", '{"query":"Go1"}', "same"),
            tool_call("search_inspection_knowledge", '{"query":"Go1"}', "same"))
        with self.assertRaises(HTTPException) as failure:
            self.run_agent("Go1怎么使用？", [duplicate])
        self.assertEqual(failure.exception.detail["code"], "model_invalid_response")

        calls = [assistant_calls(tool_call(
            "search_inspection_knowledge", '{"query":"Go1"}', "first")), assistant_calls(tool_call(
            "search_inspection_knowledge", '{"query":"Go1使用"}', "second")), assistant_calls(
            tool_call("search_inspection_knowledge", '{"query":"Go1"}', "third"))]
        with self.assertRaises(HTTPException) as failure:
            self.run_agent("Go1怎么使用？", calls)
        self.assertEqual(failure.exception.detail["code"], "agent_round_limit")

    def test_registry_schema_is_separate_and_read_only(self):
        schema = KNOWLEDGE_TOOL.openai_schema()["function"]["parameters"]
        self.assertEqual(schema["required"], ["query"])
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["properties"]), {"query", "top_k"})
        self.assertEqual(validate_arguments(
            KNOWLEDGE_TOOL, '{"query":"  Go1连接  "}', "Go1连接", NOW),
            {"query": "Go1连接", "top_k": 3})


class KnowledgeToolHandlerTest(unittest.TestCase):
    def tearDown(self):
        knowledge.get_knowledge_retriever.cache_clear()

    def test_handler_bounds_chunks_and_preserves_stable_sources(self):
        retriever = MagicMock()
        retriever.search.return_value = [{
            "chunk_id": "chunk-1", "document_id": "doc-1", "title": "测试",
            "section": "章节", "page": 2, "content": "字" * 300,
            "source": "fixture.md", "document_version": "1",
            "knowledge_status": "experimental", "approval_status": "待审核",
            "vector_score": 0.8, "rank": 1,
        }]
        with patch.object(knowledge, "get_knowledge_retriever", return_value=retriever), \
                patch.dict("os.environ", {"INSPECTION_RAG_TOOL_CHUNK_CHARS": "200"}):
            result = knowledge.search_inspection_knowledge(None, {"query": "测试", "top_k": 3})
        self.assertTrue(result["success"])
        self.assertEqual(result["chunks"][0]["source_id"], "doc-1#chunk-1")
        self.assertEqual(result["chunks"][0]["knowledge_status"], "experimental")
        self.assertEqual(result["chunks"][0]["approval_status"], "待审核")
        self.assertEqual(len(result["chunks"][0]["content"]), 200)
        self.assertTrue(result["chunks"][0]["content_truncated"])


class ByteTokenizer:
    chat_template = "test"

    def apply_chat_template(self, messages, tools=None, **_kwargs):
        return list(json.dumps({"messages": messages, "tools": tools}, ensure_ascii=False))

    def encode(self, text, **_kwargs):
        return list(text)

    def decode(self, values, **_kwargs):
        return "".join(values)


class KnowledgeTokenBudgetTest(unittest.TestCase):
    def test_low_relevance_chunks_are_removed_whole_and_links_survive(self):
        settings = TokenBudgetSettings(
            model_window=4096, output_reserve=512, safety_margin=256,
            minimum_output=256, template_margin=128, summary_floor=96,
            maintenance_output=512)
        manager = TokenBudgetManager(ByteTokenizer(), settings)
        call = assistant_calls(tool_call(
            "search_inspection_knowledge", '{"query":"巡检SOP"}', "knowledge-budget"))
        chunks = [{"source_id": f"doc#chunk-{index}", "chunk_id": f"chunk-{index}",
                   "rank": index + 1, "content": "测试内容" * 260}
                  for index in range(5)]
        payload = {"success": True, "source": "inspection_knowledge", "found": True,
                   "returned_count": 5, "chunks": chunks}
        messages = [{"role": "user", "content": "巡检SOP是什么"}, call,
                    {"role": "tool", "tool_call_id": "knowledge-budget",
                     "content": json.dumps(payload, ensure_ascii=False)}]
        tools = [ALARM_TOOL.openai_schema(), KNOWLEDGE_TOOL.openai_schema()]
        result = manager.fit(messages, "系统提示", tools)
        manager.validate_tool_links(result)
        compact = json.loads(result[-1]["content"])
        self.assertGreater(len(compact["chunks"]), 0)
        self.assertLess(len(compact["chunks"]), 5)
        self.assertEqual([item["rank"] for item in compact["chunks"]],
                         list(range(1, len(compact["chunks"]) + 1)))
        self.assertTrue(all(item["source_id"].startswith("doc#chunk-")
                            for item in compact["chunks"]))
        self.assertTrue(compact["chunks_compacted_for_context"])
        self.assertEqual(result[-1]["tool_call_id"], "knowledge-budget")


if __name__ == "__main__":
    unittest.main()
