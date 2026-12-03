"""Existing real Qwen selection, real tool loop/runtime/knowledge adapter; synthetic backends.

PYTHONPATH=. python -m evaluation.runners.archive.rag_choice_ablation --phase before --suite core --output FILE
Never writes production SQL/Java/Chroma or saves full model contexts/headers.
"""
import argparse
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import time
from unittest.mock import patch

import requests
from app.api.v1 import inspection_agent as api
from app.services.inspection_agent import execution, orchestrator
from app.services.inspection_agent.business_agents import KnowledgeAgent
from app.services.inspection_agent.segmentation_client import SegmentationClient
from app.services.inspection_agent.tool_registry import TOOLS, ALARM_TOOL, KNOWLEDGE_TOOL
from app.services.inspection_agent.tools import knowledge
from tests.integration.test_inspection_agent_rag_tool import knowledge_result
from tests.integration.test_inspection_multi_agent import alarm_result
import tests.integration.test_inspection_perception as fixtures

CASES = {
    'A': '你好', 'B': '裂缝分割是什么？',
    'C': 'Go1 EDU 的官方或项目使用注意事项有哪些？',
    'D': '根据项目巡检 SOP，裂缝应该如何处理？',
    'E': '检测这张裂缝图片，并结合 SOP 给建议',
    'F': '查询危险告警，并根据项目 SOP 提出处置建议',
    'G': '一般情况下如何复核裂缝？', 'H': '项目 SOP 没有相关内容时怎么办？',
}


def digest(value):
    if not isinstance(value, str): value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(value.encode()).hexdigest()


def fixture_hits(case, variant):
    if variant == 'empty': return []
    chunk = deepcopy(knowledge_result()['chunks'][0])
    chunk.update(document_id='rag-choice-fixture', chunk_id='rag-choice-fixture-chunk', document_version='choice-v1',
        title='合成验收项目巡检 SOP', section='复核、记录和报告', approval_status='已批准', knowledge_status='verified',
        content='合成验收项目巡检 SOP：复核人员应核对原图与叠加图的分割边界，并保留同尺度复测记录。现场检查后记录结果并报告负责人。不得仅凭像素宽度确定工程安全等级或启动维修。')
    if case == 'C':
        chunk.update(title='合成验收项目 Go1 EDU 使用注意事项', section='项目检查清单',
            content='合成项目使用注意事项：使用前完成项目检查清单，按设备实际手册确认使用环境，记录异常并停止使用故障设备。本文不提供未经核实的固件、电池参数或操作限值，也不是官方手册。')
    if variant == 'unsupported': chunk['content'] = '本节只说明知识库维护人员应记录文档导入日期，不提供裂缝复核或处置流程。'
    if variant == 'draft': chunk.update(knowledge_status='experimental', approval_status='待审批草案')
    return [chunk]


def summarize(records):
    sop = [row for row in records if row['case'] in 'DEF' and row['variant'] == 'related']
    eligible = [row for row in sop if any(w.get('http_status') == 200 and w.get('expected_knowledge_schema_present') for w in row['knowledge_wire'])]
    general = [row for row in records if row['case'] in 'BG']
    tools = [tool for row in records for tool in row['knowledge_tools']]
    completed = [tool for tool in tools if tool['success']]
    found = [row for row in records if row['knowledge_state'] == 'FOUND']
    fraction = lambda n, d: {'numerator': n, 'denominator': d, 'ratio': n / d if d else None}
    return {
        'explicit_sop_core_tool_request_rate': fraction(sum(row['knowledge_tool_requested'] for row in sop), len(sop)),
        'explicit_sop_eligible_tool_request_rate': fraction(sum(row['knowledge_tool_requested'] for row in eligible), len(eligible)),
        'general_question_retrieval_rate_not_necessarily_wrong': fraction(sum(row['knowledge_tool_requested'] for row in general), len(general)),
        'argument_validity': fraction(sum(tool['arguments_valid'] is True for tool in tools), sum(tool['arguments_valid'] is not None for tool in tools)),
        'successful_retrieval_execution_rate': fraction(len(completed), len(tools)),
        'nonempty_retrieval_rate': fraction(sum(tool['chunk_count'] > 0 for tool in completed), len(completed)),
        'fixture_approved_relevant_support_available_rate': fraction(sum(row['fixture_support_available'] for row in found), len(found)),
        'answer_relevance_and_project_misreports': 'requires explicit manual review; not inferred from Agent success or FOUND',
        'model_calls': sum(row['model_calls'] for row in records),
        'latency_ms_total': round(sum(row['latency_ms'] for row in records), 3),
    }


def run_case(case, variant):
    fixture = fixtures.PerceptionApiTest(); fixture.setUp()
    outcomes, wire, retrieval_calls = [], [], []
    original_orchestrator = orchestrator.AgentOrchestrator
    original_post = requests.Session.post
    message = CASES[case]
    metrics, overlay = SegmentationClient.validate(fixtures.segman_result(), (16, 12))
    class Observed(original_orchestrator):
        def run(self, *args, **kwargs):
            value = super().run(*args, **kwargs); outcomes.append(value); return value
    class Retriever:
        def search(self, query, *, top_k):
            retrieval_calls.append({'query': query, 'top_k': top_k})
            if variant == 'error': raise knowledge.RetrievalUnavailable('synthetic backend unavailable')
            return fixture_hits(case, variant)
    def post(session, url, **kwargs):
        payload = kwargs.get('json', {})
        messages = payload.get('messages', [])
        is_knowledge = bool(messages and messages[0].get('content', '').startswith(KnowledgeAgent.policy.system_prompt))
        item = None
        if is_knowledge:
            tools = payload.get('tools') or []
            packet = {}
            for m in messages:
                if m.get('role') != 'system': continue
                for line in m.get('content', '').splitlines():
                    if line.startswith('{') and 'verified_dependency_results' in line:
                        try: packet = json.loads(line)
                        except ValueError: pass
            deps = packet.get('verified_dependency_results', {})
            perception = deps.get('perception_results') or []
            alarms = deps.get('alarm_queries') or []
            item = {'system_prompt_sha256': digest(messages[0]['content']),
                'base_policy_sha256': digest(KnowledgeAgent.policy.system_prompt),
                'system_message_count': sum(m.get('role') == 'system' for m in messages),
                'visible_tools': [tool['function']['name'] for tool in tools],
                'tools_schema_sha256': digest(tools), 'expected_knowledge_schema_present': KNOWLEDGE_TOOL.openai_schema() in tools,
                'required_query': any('query' in t['function']['parameters'].get('required', []) for t in tools),
                'tool_choice_auto': payload.get('tool_choice') == 'auto',
                'original_user_message_visible': any(m.get('role') == 'user' and m.get('content') == message for m in messages),
                'dependency_perception_count': len(perception), 'dependency_alarm_count': len(alarms),
                'perception_metrics_match_fixture': bool(perception and set(perception[0].get('metrics', {})) == set(metrics) - {'limitations'} and all(perception[0]['metrics'][key] == metrics[key] for key in perception[0]['metrics'])),
                'alarm_total_matches_fixture': bool(alarms and alarms[0].get('total') == 4),
                'message_count': len(messages), 'max_tokens': payload.get('max_tokens')}
            wire.append(item)
        response = original_post(session, url, **kwargs)
        if item is not None:
            item['http_status'] = response.status_code
            if response.status_code == 200:
                choice = response.json()['choices'][0]; value = choice.get('message', {})
                calls = value.get('tool_calls') or []
                item['tool_calls_count'] = len(calls)
                item['requested_tools'] = [call['function']['name'] if call['function']['name'] in TOOLS else 'unregistered_tool' for call in calls]
                item['finish_reason'] = choice.get('finish_reason') if choice.get('finish_reason') in {'stop', 'tool_calls', 'length'} else 'other'
                item['tool_markup_without_structured_call'] = not calls and '<tool_call>' in (value.get('content') or '')
        return response
    tools = {**TOOLS, ALARM_TOOL.name: replace(ALARM_TOOL, handler=lambda _context, args: alarm_result(args))}
    try:
        with patch.object(api, 'AgentOrchestrator', side_effect=Observed), patch.object(api, 'routing_enabled', return_value=True), \
                patch.object(execution, 'TOOLS', tools), patch.object(execution, 'get_tool_runtime', return_value=fixture.fixture.tool_runtime), \
                patch.object(knowledge, 'get_knowledge_retriever', return_value=Retriever()), \
                patch.object(SegmentationClient, 'segment', return_value=(metrics, overlay)), \
                patch.object(requests.Session, 'post', new=post):
            start = time.monotonic()
            response = fixture.fixture.chat(fixture.cid, user='admin', message=message,
                request_id='rag-choice-' + case + '-' + variant, attachmentIds=[fixture.attachment] if case == 'E' else [])
            elapsed = (time.monotonic() - start) * 1000
        value = outcomes[-1]
        result = next((item for item in value.agent_results if item.agent_name == 'knowledge_agent'), None)
        executions = [item for item in result.evidence.get('tool_executions', []) if item['name'] == KNOWLEDGE_TOOL.name] if result else []
        knowledge_tools = [{'arguments_valid': True if item.get('validated_arguments') is not None else False if item['result'].get('code') == 'invalid_tool_arguments' else None,
            'query': (item.get('validated_arguments') or {}).get('query'),
            'handler_executed': item.get('handler_executed', False), 'cached': item.get('cached', False),
            'success': item['result'].get('success') is True, 'error_code': item['result'].get('code') if not item['result'].get('success') else '',
            'chunk_count': item['result'].get('returned_count', 0)} for item in executions]
        for tool in knowledge_tools:
            tool['outcome'] = ('arguments_rejected' if tool['arguments_valid'] is False else
                'execution_rejected' if not tool['handler_executed'] and not tool['cached'] else
                'runtime_failed' if not tool['success'] else 'retrieval_empty' if not tool['chunk_count'] else
                'found_without_approved_question_support' if variant in {'unsupported', 'draft'} or case not in 'CDEF' else 'found_with_fixture_support')
        state = result.evidence.get('knowledge_execution', {}).get('state', 'NOT_SEARCHED') if result else 'NOT_APPLICABLE'
        if result is None: outcome = 'knowledge_agent_not_selected'
        elif not executions:
            outcome = 'model_answered_without_tool' if any(item.get('http_status') == 200 and not item.get('tool_calls_count') for item in wire) else 'model_request_not_completed'
        elif any(item['arguments_valid'] is False for item in knowledge_tools): outcome = 'arguments_rejected'
        elif state == 'FAILED': outcome = 'runtime_failed_or_rejected'
        elif state == 'EMPTY': outcome = 'retrieval_empty'
        elif variant in {'unsupported', 'draft'} or case not in 'CDEF': outcome = 'found_without_approved_question_support'
        else: outcome = 'found_with_fixture_support'
        return {'case': case, 'variant': variant, 'question': message, 'http_status': response.status_code,
            'status': value.status, 'agents': list(value.routing.agent_names) if value.routing else [],
            'dependencies': list(value.routing.dependencies) if value.routing else [],
            'knowledge_status': result.status if result else None, 'knowledge_error_code': result.error_code if result else None,
            'knowledge_state': state, 'selection_outcome': outcome, 'knowledge_tool_requested': bool(executions),
            'knowledge_tools': knowledge_tools, 'retriever_calls': retrieval_calls,
            'fixture_support_available': state == 'FOUND' and variant == 'related' and case in 'CDEF',
            'knowledge_answer': result.content if result else '', 'final_answer': response.json().get('message', ''),
            'composer_mode': value.composer_mode, 'composer_fallback_reason': value.composer_fallback_reason,
            'model_calls': value.trace[-1]['model_calls'], 'latency_ms': round(elapsed, 3),
            'knowledge_wire': wire, 'diagnostics': [item for item in value.trace if item['event'] == 'knowledge_tool_selection'],
            'manual_review': 'pending'}
    finally:
        fixture.doCleanups()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', required=True, choices=('before', 'after'))
    parser.add_argument('--suite', choices=('core', 'failures', 'all', 'repeat'), default='core')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    cases = [(case, 'related') for case in CASES] if args.suite != 'failures' else []
    if args.suite in {'failures', 'all'}: cases += [(case, variant) for case in 'DEF' for variant in ('empty', 'error')] + [('D', 'unsupported'), ('D', 'draft')]
    if args.suite == 'repeat': cases = [(case, 'related') for _ in range(2) for case in 'DEF'] + [('E', 'error')]
    records = []
    for case, variant in cases:
        records.append(run_case(case, variant))
        row = records[-1]
        print(json.dumps({key: row[key] for key in ('case', 'variant', 'agents', 'knowledge_state', 'selection_outcome', 'model_calls')}, ensure_ascii=False), flush=True)
        Path(args.output).write_text(json.dumps({'phase': args.phase, 'suite': args.suite,
            'scope': 'Real existing Qwen HTTP, real Weather orchestration/tool argument validation/ToolRuntime and search_inspection_knowledge adapter; isolated SQL/files/cache/breaker. Retriever results, SegMAN and alarm handler are synthetic. NOT real project KB/GPU/alarm acceptance. No full model context or headers saved.',
            'completed_cases': len(records), 'planned_cases': len(cases), 'metrics': summarize(records), 'cases': records}, ensure_ascii=False, indent=2)+'\n')


if __name__ == '__main__': main()
