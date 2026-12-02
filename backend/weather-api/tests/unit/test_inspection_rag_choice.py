"""RAG stays optional; diagnostics distinguish selection, validation and retrieval."""
import copy
import json
import logging
import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from app.services import inspection_llm
from app.services.inspection_agent import execution, token_budget
from app.services.inspection_agent.business_agents import KnowledgeAgent, InspectionAgent
from app.services.inspection_agent.knowledge_diagnostics import KnowledgeDiagnostics
from app.services.inspection_agent.tool_registry import KNOWLEDGE_TOOL
from app.services.inspection_agent.tools import knowledge
import tests.integration.test_inspection_business_agents as harness
from tests.integration.test_inspection_agent_rag_tool import knowledge_result
from tests.integration.test_inspection_agent_tools import final


class KnowledgeSelectionTest(unittest.TestCase):
    setUp = harness.BusinessAgentsTest.setUp
    run_agent = harness.BusinessAgentsTest.run_agent
    knowledge_call = staticmethod(harness.BusinessAgentsTest.knowledge_call)

    def events(self, stage):
        return [item for item in self.trace if item['event'] == 'knowledge_tool_selection' and item['stage'] == stage]

    def test_optional_rag_even_explicit_sop_is_not_python_forced(self):
        for question in ('裂缝分割是什么', '根据项目巡检 SOP，裂缝应该如何处理'):
            result = self.run_agent(KnowledgeAgent(), question,
                [final('项目 SOP 尚未核实。一般建议保留记录再复核。')])
            self.assertEqual(result.evidence['knowledge_execution']['state'], 'NOT_SEARCHED')
            self.knowledge_handler.assert_not_called()
            self.assertTrue(self.events('model_answered_without_tool'))
            self.assertTrue(self.events('final_answer')[0]['unverified_disclosure_detected'])
            self.assertEqual(self.events('model_request')[0]['visible_tools'], ['search_inspection_knowledge'])
            self.assertTrue(self.wire[0][1]['coalesce_system_messages'])

    def test_valid_call_is_executed_with_model_generated_query(self):
        result = self.run_agent(KnowledgeAgent(), '结合项目 SOP 建议',
            [self.knowledge_call(raw='{"query":"巡检复核记录报告","top_k":2}'), final('根据资料可解释其内容。')])
        self.assertEqual(result.evidence['knowledge_execution']['state'], 'FOUND')
        event = self.events('tool_result')[0]
        self.assertTrue(event['arguments_valid']); self.assertTrue(event['handler_executed'])
        self.assertEqual(event['chunk_count'], 1)
        self.assertEqual(event['source_support'], 'not_assessed')
        self.assertEqual(self.knowledge_handler.call_args.args[1], {'query': '巡检复核记录报告', 'top_k': 2})

    def test_invalid_arguments_differ_from_runtime_failure(self):
        result = self.run_agent(KnowledgeAgent(), '项目 SOP', [self.knowledge_call(raw='{"query":""}'),
            final('本轮未能核实项目资料。一般可以先复核。')])
        self.knowledge_handler.assert_not_called()
        event = self.events('tool_result')[0]
        self.assertFalse(event['arguments_valid']); self.assertFalse(event['handler_executed'])
        self.assertEqual(event['error_code'], 'invalid_tool_arguments')
        self.assertEqual(result.evidence['knowledge_execution']['state'], 'FAILED')

    def test_actual_adapter_empty_error_and_approved_are_distinct(self):
        # Use real knowledge adapter, mock only its external retrieval dependency.
        from dataclasses import replace
        self.registry[KNOWLEDGE_TOOL.name] = replace(KNOWLEDGE_TOOL, cache_ttl=0)
        for variant in ('empty', 'error', 'approved'):
            retriever = MagicMock()
            retriever.search.return_value = [] if variant == 'empty' else knowledge_result()['chunks']
            if variant == 'error': retriever.search.side_effect = knowledge.RetrievalUnavailable('PRIVATE backend error')
            with patch.object(knowledge, 'get_knowledge_retriever', return_value=retriever):
                result = self.run_agent(KnowledgeAgent(), '项目资料', [self.knowledge_call(),
                    final('本轮资料不足以核实项目具体要求。一般可保留记录。')])
            event = self.events('tool_result')[0]
            self.assertTrue(event['arguments_valid']); self.assertTrue(event['handler_executed'])
            self.assertEqual(result.evidence['knowledge_execution']['state'],
                {'empty': 'EMPTY', 'error': 'FAILED', 'approved': 'FOUND'}[variant])
            self.assertEqual(event['returned_chunk_count'], int(variant == 'approved'))
            self.assertNotIn('PRIVATE', json.dumps(self.events('tool_result')))

    def test_retained_counts_do_not_mislabel_later_attempt(self):
        from app.services.inspection_agent.tools.knowledge import KnowledgeToolError
        self.knowledge_handler.side_effect = [knowledge_result(), KnowledgeToolError('knowledge_unavailable', '故障')]
        result = self.run_agent(KnowledgeAgent(), '项目 SOP', [self.knowledge_call(), self.knowledge_call('k2'),
            final('仅解释已有资料，后次检索未成功。')])
        event = self.events('tool_result')[-1]
        self.assertEqual(event['knowledge_state'], 'FOUND')
        self.assertEqual(event['returned_chunk_count'], 0)
        self.assertEqual(event['chunk_count'], 1)
        self.assertEqual([v['state'] for v in result.evidence['knowledge_execution']['executions']], ['FOUND', 'FAILED'])

    def test_draft_or_irrelevant_found_is_not_semantic_support(self):
        for draft in (False, True):
            chunk = knowledge_result(); chunk['chunks'][0].update(title='项目 SOP', content='只有导入记录')
            if draft: chunk['chunks'][0]['approval_status'] = '待审批'
            self.knowledge_handler.return_value = chunk
            self.run_agent(KnowledgeAgent(), '项目 SOP', [self.knowledge_call(),
                final('资料未提供所需内容。一般建议先复核。')])
            event = self.events('tool_result')[0]
            self.assertEqual(event['knowledge_state'], 'FOUND')
            self.assertEqual(event['source_support'], 'not_assessed')
            self.assertEqual(event['approved_sop_candidate_count'], int(not draft))

    def test_tools_unavailable_is_visible_not_silent(self):
        error = HTTPException(503, detail={'code': 'model_tools_unavailable'})
        self.run_agent(KnowledgeAgent(), '项目知识', [error, final('未能核实项目资料。以下是一般知识。')])
        self.assertEqual(self.events('model_error')[0]['error_code'], 'model_tools_unavailable')
        self.assertEqual(self.events('model_request')[-1]['visible_tools'], [])
        self.knowledge_handler.assert_not_called()

    def test_model_failure_diagnosed(self):
        result = self.run_agent(KnowledgeAgent(), '资料', [HTTPException(504, detail={'code': 'model_timeout'})])
        self.assertEqual(result.status, 'failed')
        self.assertEqual(self.events('model_error')[0]['error_code'], 'model_timeout')
        self.assertFalse(self.events('model_error')[0]['model_success'])

    def test_diagnostics_are_knowledge_only(self):
        self.run_agent(InspectionAgent(), '你好', [final('你好')])
        self.assertFalse(self.events('model_request'))
        self.assertNotIn('coalesce_system_messages', self.wire[0][1])

    def test_production_logging_is_opt_in_redacted_and_bounded(self):
        trace = []
        diagnostic = KnowledgeDiagnostics(KnowledgeAgent.policy, SimpleNamespace(task_type='PRIVATE TASK'), trace)
        diagnostic.result(knowledge_result())
        logger = logging.getLogger('app.services.inspection_agent.knowledge_diagnostics')
        with patch.dict(os.environ, {'INSPECTION_KNOWLEDGE_DIAGNOSTICS': 'false'}), patch.object(logger, 'info') as log:
            diagnostic.emit('tool_result', requested_tool='SECRET', code='PRIVATE traceback')
            log.assert_not_called()
        with patch.dict(os.environ, {'INSPECTION_KNOWLEDGE_DIAGNOSTICS': 'true'}), patch.object(logger, 'info') as log:
            diagnostic.emit('tool_result', requested_tool='SECRET', code='PRIVATE traceback')
            serialized = str(log.call_args)
            for value in ('PRIVATE', 'SECRET', 'fixture-doc', '仅用于自动化测试', 'token', 'password'):
                self.assertNotIn(value, serialized)
            self.assertEqual(trace[-1]['requested_tool'], 'unregistered_tool')
            self.assertEqual(trace[-1]['task_type'], 'other')


class KnowledgeWireTest(unittest.TestCase):
    def complete(self, coalesce, response):
        # Budget fake records both fits, ensuring the serialized prompt is fit.
        class BudgetList(list):
            output_tokens = 500
        fits = []
        def fit(messages, prompt, tools, **kwargs):
            fits.append((copy.deepcopy(messages), prompt)); return BudgetList(messages)
        session = MagicMock(); session.__enter__.return_value = session
        session.post.return_value.status_code = 200
        session.post.return_value.json.return_value = {'choices': [{'message': response}]}
        messages = [{'role': 'system', 'content': '真实状态 NOT_SEARCHED'},
            {'role': 'system', 'content': '审计依赖 metrics=真实数据'}, {'role': 'user', 'content': '完整原问题'},
            {'role': 'assistant', 'content': None, 'tool_calls': [self.call()]},
            {'role': 'tool', 'tool_call_id': 'wire1', 'content': '{"success":true}'}]
        original = copy.deepcopy(messages)
        with patch.object(inspection_llm, 'load_settings', return_value=('http://local/v1', 'qwen', 'PRIVATE')), \
                patch.object(token_budget.TokenBudgetManager, 'fit', side_effect=fit), \
                patch.object(inspection_llm.requests, 'Session', return_value=session):
            result = inspection_llm.complete_turn(messages, 'wire', system_prompt='ROLE',
                tools=[KNOWLEDGE_TOOL.openai_schema()], coalesce_system_messages=coalesce)
        self.assertEqual(messages, original)
        return result, session.post.call_args.kwargs['json'], fits

    @staticmethod
    def call():
        return {'id': 'wire1', 'type': 'function', 'function': {'name': 'search_inspection_knowledge', 'arguments': '{"query":"项目复核 SOP"}'}}

    def test_single_system_preserves_user_dependencies_and_tool_pairs(self):
        result, payload, fits = self.complete(True, {'content': None, 'tool_calls': [self.call()]})
        self.assertEqual(len(fits), 2)
        self.assertEqual(sum(v['role'] == 'system' for v in payload['messages']), 1)
        self.assertIn('真实状态 NOT_SEARCHED', payload['messages'][0]['content'])
        self.assertIn('审计依赖 metrics=真实数据', payload['messages'][0]['content'])
        self.assertEqual(payload['messages'][1]['content'], '完整原问题')
        self.assertEqual([v['role'] for v in payload['messages'][-2:]], ['assistant', 'tool'])
        self.assertEqual(payload['tool_choice'], 'auto')
        self.assertEqual(payload['tools'][0]['function']['parameters']['required'], ['query'])
        self.assertEqual(payload['messages'][0]['content'], fits[-1][1])
        self.assertEqual(result[0]['tool_calls'], [self.call()])

    def test_other_callers_keep_existing_serialization(self):
        _, payload, fits = self.complete(False, {'content': '普通回答'})
        self.assertEqual(len(fits), 1)
        self.assertEqual(sum(v['role'] == 'system' for v in payload['messages']), 3)

    def test_malformed_native_call_is_not_silently_final_text(self):
        call = self.call(); call['function']['arguments'] = {'query': '不是字符串'}
        with self.assertRaises(HTTPException) as error:
            self.complete(True, {'content': '没有正确调用', 'tool_calls': [call]})
        self.assertEqual(error.exception.detail['code'], 'model_invalid_response')
