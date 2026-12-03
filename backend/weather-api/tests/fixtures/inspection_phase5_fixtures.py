"""Actual request control, agent loops and ToolRuntime with bounded test doubles."""
import json
import threading
import time
import unittest
from dataclasses import replace
from unittest.mock import patch
from fastapi import HTTPException
from app.services.inspection_agent import execution, orchestrator
from app.services.inspection_agent.business_agents import get_agent_registry
from app.services.inspection_agent.collaboration_resolver import CollaborationResolver
from app.services.inspection_agent.intent_recognizer import IntentRecognizer
from app.services.inspection_agent.response_composer import ResponseComposer
from app.services.inspection_agent.request_control import OrchestrationLimits
from app.services.inspection_agent.scheduling import OrchestrationScheduler
from app.services.inspection_agent.tool_registry import ALARM_TOOL, KNOWLEDGE_TOOL, SEGMENT_TOOL
from app.services.inspection_agent.tools.knowledge import KnowledgeToolError
from app.services.inspection_agent.segmentation_client import SegmentationClient
from tests.integration.test_inspection_agent_tools import USER, NOW, call, final
from tests.integration.test_inspection_agent_rag_tool import PassBudget, knowledge_result
from tests.integration.test_inspection_multi_agent import alarm_result
from tests.integration.test_inspection_perception import segman_result
from tests.unit.test_inspection_perception_report import commentary
from tests.unit.test_inspection_intent import reply, model_data
from tests.unit.test_inspection_routing import context_for
from tests.integration.test_inspection_task_continuation import STATE

IMAGE = {'id': 'b' * 32, 'kind': 'image', 'mime': 'image/png', 'size': 100, 'metadata': {}, 'available': True}
DOCUMENT = {**IMAGE, 'id': 'c' * 32, 'kind': 'text', 'mime': 'application/pdf'}


class FlowFixture(unittest.TestCase):
    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        self.runtime = install_runtime(self)
        self.scheduler = OrchestrationScheduler()
        self.addCleanup(lambda: self.scheduler._pool.shutdown(wait=True))
        self.handlers = []

    def run_case(self, case):
        fault = case.get('fault', '')
        context = context_for(*(case.get('history') or []), case['message'])
        files = {'image': [IMAGE], 'document': [DOCUMENT], 'video': [{**IMAGE, 'kind': 'video'}],
                 'two_images': [IMAGE, {**IMAGE, 'id': 'd' * 32}], 'deleted': [{**IMAGE, 'available': False}],
                 'derived': [{**IMAGE, 'metadata': {'derived': True}}], 'none': []}[case.get('attachments', 'none')]
        context.attachments = tuple(files)
        if case.get('previous_task') == 'perception':
            context.task_state = STATE; context.previous_image_ids = ('a' * 32,)
        if case.get('previous_task') == 'failed': context.task_state = {'version': 1, 'status': 'failed', 'tasks': []}
        if case.get('previous_task') == 'knowledge':
            context.task_state = {'version': 1, 'status': 'success', 'tasks': [{'agent_name': 'knowledge_agent',
                'task_type': 'knowledge_query', 'status': 'success', 'tools': []}]}
        if case.get('old_image'): context.previous_image_ids = (IMAGE['id'],)
        model_calls = []
        composer_calls = []
        def alarm(_context, args):
            if fault == 'timeout': time.sleep(0.04)
            self.handlers.append(('inspection_agent', ALARM_TOOL.name))
            if fault == 'alarm_failed': raise RuntimeError('private-business-error')
            return alarm_result(args)
        def knowledge(_context, args):
            self.handlers.append(('knowledge_agent', KNOWLEDGE_TOOL.name))
            if case.get('rag') == 'failed': raise KnowledgeToolError('knowledge_unavailable', '知识服务未能核实资料。')
            return knowledge_result(case.get('rag') != 'empty')
        def perception(_context, args):
            self.handlers.append(('perception_agent', SEGMENT_TOOL.name))
            if fault == 'segman_failed': raise RuntimeError('private-gpu-error')
            metrics, _ = SegmentationClient.validate(segman_result(), (16, 12))
            return {'success': True, 'result_id': 'e' * 32, 'attachment_id': IMAGE['id'],
                'overlay_attachment_id': 'f' * 32, 'metrics': metrics,
                'result_url': '/api/v1/agent/inspection/perception-results/' + 'e' * 32}
        tools = {ALARM_TOOL.name: replace(ALARM_TOOL, handler=alarm),
                 KNOWLEDGE_TOOL.name: replace(KNOWLEDGE_TOOL, handler=knowledge, cache_ttl=0),
                 SEGMENT_TOOL.name: replace(SEGMENT_TOOL, handler=perception)}
        registry = get_agent_registry()
        if case.get('required_alarm'):
            profile = registry.profiles['knowledge_agent']
            profile = replace(profile, input_contract=replace(profile.input_contract, prerequisites=('alarm_query',)))
            from app.services.inspection_agent.agent_profile import AgentRegistry
            registry = AgentRegistry([(profile if name == profile.name else p, registry.factories[name])
                                      for name, p in registry.profiles.items()])
        if fault == 'missing_tool': tools.pop(SEGMENT_TOOL.name)
        resolver = CollaborationResolver(registry, tools)
        def complete(messages, _request, **kwargs):
            advertised = {tool['function']['name'] for tool in kwargs.get('tools') or []}
            name = ('inspection_agent' if ALARM_TOOL.name in advertised else 'perception_agent'
                    if SEGMENT_TOOL.name in advertised else 'knowledge_agent' if advertised else 'general_agent')
            model_calls.append(name)
            if fault == 'timeout': time.sleep(0.04)
            if fault == 'knowledge_model_failed' and name == 'knowledge_agent': raise RuntimeError('private-model-error')
            seen = any(item.get('role') == 'tool' for item in messages)
            if name == 'inspection_agent': return (final('本轮告警查询已完成。') if seen else call()), 'mock-qwen'
            if name == 'perception_agent':
                return (final(commentary()) if seen else call(json.dumps({'attachment_id': IMAGE['id']}), SEGMENT_TOOL.name)), 'mock-qwen'
            if fault == 'wrong_tool' and not seen: return call('{}', ALARM_TOOL.name), 'mock-qwen'
            if case.get('rag') and not seen:
                return call('{"query":"巡检 SOP"}', KNOWLEDGE_TOOL.name), 'mock-qwen'
            answer = ('根据本轮真实资料，可安排复核并记录检查结果。' if case.get('rag') == 'found' else
                      '本次知识库检索未找到相关资料。一般可先复核并记录。' if case.get('rag') == 'empty' else
                      '知识库暂不可用，未能核实项目资料。一般可先复核。' if case.get('rag') == 'failed' else
                      '以下为一般知识建议，可按需核对项目资料。')
            return final(case.get('knowledge_answer', answer)), 'mock-qwen'
        def compose(messages, *_args, **_kwargs):
            composer_calls.append(1)
            if case.get('composer') == 'failed': raise ValueError('private-composer-error')
            if case.get('composer') == 'invalid': return {'content': '{"sections":[{"title":"结果","blocks":["forged"]}]}'}, 'mock-qwen'
            payload = json.loads(messages[0]['content'])
            return {'content': json.dumps({'summary': '以下综合已取得的业务结果。', 'sections': [{'title': '综合建议',
                'content': '一般可先复核并记录，相关知识可结合检测结果理解。',
                'fact_refs': list(payload['facts']), 'source_refs': list(payload['sources'])}], 'missing_parts': []})}, 'mock-qwen'
        def classify(*_args, **_kwargs):
            if case.get('classifier') == 'failed': raise ValueError('private-intent-error')
            return reply(model_data(case.get('primary_intent', 'knowledge_query'), case.get('secondary_intents', []),
                                    confidence=case.get('confidence', 0.94), **case.get('semantic', {})))
        def load():
            if fault == 'forbidden_context': raise HTTPException(404, 'private-conversation')
            return context
        cancel = threading.Event()
        if fault == 'cancelled': cancel.set()
        limits = OrchestrationLimits(max_model_calls=case.get('budget', 7),
            timeout_seconds=0.015 if fault == 'timeout' else 10)
        patches = (patch.object(execution, 'TOOLS', tools), patch.object(execution, 'get_tool_runtime', return_value=self.runtime),
            patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()),
            patch.object(execution, 'complete_turn', side_effect=complete), patch.object(execution, 'now_shanghai', return_value=NOW),
            patch.object(orchestrator, 'now_shanghai', return_value=NOW),
            patch('app.services.inspection_llm._complete', side_effect=classify))
        for mock in patches: mock.start()
        start = time.perf_counter()
        try:
            result = orchestrator.AgentOrchestrator(registry=registry, resolver=resolver,
                recognizer=IntentRecognizer(), scheduler=self.scheduler, composer=ResponseComposer(compose), limits=limits).run(
                    case['message'], case.get('case_id', 'fixture'), USER, 'private-test-token',
                    context_loader=load, cancel_event=cancel)
            elapsed = (time.perf_counter() - start) * 1000
        finally:
            for mock in reversed(patches): mock.stop()
        return result, {'latency_ms': elapsed, 'agent_model_calls': len(model_calls),
                        'composer_calls': len(composer_calls), 'handlers': list(self.handlers)}
