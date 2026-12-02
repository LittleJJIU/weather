"""Compare Mock or real Qwen orchestration with synthetic business tools.

Run: PYTHONPATH=. python -m evaluation.runners.response_comparison --output FILE
--live uses actual Qwen classification, domain Agents and Composer. No live business data.
--baseline-dir loads saved pre-change composer/prompts in a separate process.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
from dataclasses import replace
from unittest.mock import patch

QUESTIONS = ['最近三天有多少危险裂缝告警？',
 '查询最近三天的危险裂缝告警，并结合项目巡检 SOP 给出处置建议。',
 '危险裂缝需要进行哪些人工复核？', '根据这次裂缝检测结果，给出复核与处理建议。']


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--baseline-dir', type=Path)
    p.add_argument('--live', action='store_true')
    args = p.parse_args()
    if args.baseline_dir:
        for name in ('prompts', 'response_composer'):
            full = 'app.services.inspection_agent.' + name
            spec = importlib.util.spec_from_file_location(full, args.baseline_dir / (name + '.py'))
            module = importlib.util.module_from_spec(spec)
            sys.modules[full] = module
            spec.loader.exec_module(module)
    from tests.fixtures.inspection_phase5_fixtures import FlowFixture, IMAGE
    from tests.integration.test_inspection_agent_tools import USER
    from tests.unit.test_inspection_routing import context_for
    from tests.integration.test_inspection_multi_agent import alarm_result
    from tests.integration.test_inspection_agent_rag_tool import knowledge_result
    from tests.unit.test_inspection_perception_report import METRICS
    from app.services.inspection_agent import execution, orchestrator
    from app.services.inspection_agent.response_composer import ResponseComposer
    from app.services.inspection_agent.tool_registry import ALARM_TOOL, KNOWLEDGE_TOOL, SEGMENT_TOOL
    from app.services.inspection_agent.request_control import OrchestrationLimits
    from dotenv import load_dotenv
    load_dotenv('.env')
    rag = knowledge_result()
    rag['chunks'][0]['content'] = ('巡检人员应对照原图核对边界，记录现场复测结果，确认变化后交专业人员评估。' * 8
        + '\n|复核项目|方法|\n|---|---|\n|宽度|同尺度复测|')
    records = []
    for index, question in enumerate(QUESTIONS):
        for variant in (['live'] if args.live else ['normal', 'invalid']):
            flow = FlowFixture(); flow.setUp()
            try:
                if not args.live:
                    case = {'message': question, 'primary_intent': ['alarm_query','alarm_query','knowledge_query','perception_query'][index]}
                    if index in (1,3): case['secondary_intents'] = ['knowledge_query']
                    if index in (1,2): case['rag'] = 'found'
                    if index == 3: case['attachments'] = 'image'
                    if variant == 'invalid': case['composer'] = 'invalid'
                    with patch('tests.fixtures.inspection_phase5_fixtures.knowledge_result', return_value=rag):
                        result, actual = flow.run_case(case)
                else:
                    context = context_for(question)
                    if index == 3: context.attachments = (IMAGE,)
                    tools = {
                        ALARM_TOOL.name: replace(ALARM_TOOL, handler=lambda ctx,a: alarm_result(a)),
                        KNOWLEDGE_TOOL.name: replace(KNOWLEDGE_TOOL, handler=lambda ctx,a: rag, cache_ttl=0),
                        SEGMENT_TOOL.name: replace(SEGMENT_TOOL, handler=lambda ctx,a: {'success': True,
                            'result_id': 'e'*32, 'attachment_id': IMAGE['id'], 'overlay_attachment_id': 'f'*32,
                            'metrics': METRICS, 'result_url': '/api/v1/agent/inspection/perception-results/'+'e'*32})}
                    from app.services.inspection_agent.collaboration_resolver import CollaborationResolver
                    from app.services.inspection_agent.business_agents import get_agent_registry
                    flow_registry = get_agent_registry()
                    with patch.object(execution, 'TOOLS', tools), patch.object(execution, 'get_tool_runtime', return_value=flow.runtime):
                        result = orchestrator.AgentOrchestrator(scheduler=flow.scheduler,
                            resolver=CollaborationResolver(registry=flow_registry, tools=tools), composer=ResponseComposer(),
                            limits=OrchestrationLimits(timeout_seconds=120)).run(question, 'composer-eval', USER,
                            'synthetic-eval-token', context_loader=lambda: context)
                    actual = {'model_calls': result.trace[-1].get('model_calls')}
                text = result.content
                records.append({'question': question, 'variant': variant, 'mode': result.composer_mode,
                    'status': result.status, 'model': result.model, 'fallback_reason': result.composer_fallback_reason,
                    'answer': text, 'length': len(text), 'sources': result.sources,
                    'raw_excerpt': '> 原文：' in text, 'raw_table': '|复核项目|' in text,
                    'exact_duplicate_sentences': len(text.split('。'))-len(set(text.split('。'))),
                    'agents': [{'name': r.agent_name,'status': r.status,'error_code': r.error_code,
                      'knowledge_state': r.evidence.get('knowledge_execution',{}).get('state')} for r in result.agent_results],
                    'execution': actual})
                print(json.dumps({k: records[-1][k] for k in ('question','mode','status','length','fallback_reason')}, ensure_ascii=False), flush=True)
            finally: flow.doCleanups()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({'scope': 'Real Qwen with synthetic tools/data' if args.live else 'Mock models/tools; real orchestration/runtime',
        'baseline': bool(args.baseline_dir), 'cases': records}, ensure_ascii=False, indent=2))

if __name__ == '__main__': main()
