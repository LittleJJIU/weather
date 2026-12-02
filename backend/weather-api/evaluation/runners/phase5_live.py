"""Real Qwen classification/agents/composer with isolated SQL and Mock business tools.
No production alarm/RAG/GPU/Java writes. Run with PYTHONPATH=.:tests.
"""
import argparse
import json
import time
from dataclasses import replace
from unittest.mock import patch
from app.api.v1 import inspection_agent as api
from app.models.inspection import InspectionAlarmWrite, InspectionMessage
from app.services.inspection_agent import execution, orchestrator
from app.services.inspection_agent.segmentation_client import SegmentationClient
from app.services.inspection_agent.response_composer import ResponseComposer
from app.services import inspection_llm
from app.services.inspection_agent.tool_registry import TOOLS, ALARM_TOOL, KNOWLEDGE_TOOL
from tests.integration.test_inspection_multi_agent import alarm_result
from tests.integration.test_inspection_agent_rag_tool import knowledge_result
import tests.integration.test_inspection_perception as fixtures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    parser.add_argument('--allow-degraded', action='store_true', help='Diagnostic runs only; retain partial results without treating them as complete acceptance')
    parser.add_argument('--cases', nargs='+', choices=('single', 'parallel', 'sequential', 'triple'), default=['single', 'parallel', 'sequential', 'triple'])
    args = parser.parse_args()
    fixture = fixtures.PerceptionApiTest(); fixture.setUp()
    records, outcomes = [], []
    original = orchestrator.AgentOrchestrator
    composer_diagnostics = []
    def composer_call(*args, **kwargs):
        started = time.perf_counter()
        try:
            response, model = inspection_llm._complete(*args, **kwargs)
            composer_diagnostics.append({'content': response.get('content'), 'tool_calls': bool(response.get('tool_calls')),
                                         'latency_ms': round((time.perf_counter() - started) * 1000, 3)})
            return response, model
        except Exception as error:
            code = getattr(error, 'detail', {})
            composer_diagnostics.append({'error_class': type(error).__name__,
                'error_code': code.get('code') if isinstance(code, dict) else None})
            raise
    class Observed(original):
        def run(self, *args, **kwargs):
            result = super().run(*args, **kwargs); outcomes.append(result); return result
    def synthetic_sop(_context, _args):
        result = knowledge_result()
        result['chunks'][0]['content'] = ('合成验收 SOP：复核人员应核对原图与叠加图的分割边界，并保留同尺度复测记录。'
            '对于像素宽度分级提示的较宽区域，应优先复核局部分割边界。未经标定不得换算毫米。')
        return result
    tools = {**TOOLS, ALARM_TOOL.name: replace(ALARM_TOOL, handler=lambda _context, args: alarm_result(args)),
             KNOWLEDGE_TOOL.name: replace(KNOWLEDGE_TOOL, handler=synthetic_sop)}
    try:
        metrics, overlay = SegmentationClient.validate(fixtures.segman_result(), (16, 12))
        with patch.object(api, 'AgentOrchestrator', side_effect=lambda: Observed(composer=ResponseComposer(composer_call))), \
                patch.object(api, 'routing_enabled', return_value=True), \
                patch.object(execution, 'TOOLS', tools), \
                patch.object(execution, 'get_tool_runtime', return_value=fixture.fixture.tool_runtime), \
                patch.object(SegmentationClient, 'segment', return_value=(metrics, overlay)):
            for label, message, image, expected in [
                    ('single', '查询最近三天危险告警有多少', False, ('inspection_agent',)),
                    ('parallel', '查询最近三天危险告警，同时解释裂缝分割的一般原理', False, ('inspection_agent', 'knowledge_agent')),
                    ('sequential', '检测这张图片的裂缝，然后根据本次检测结果结合SOP提出建议', True, ('perception_agent', 'knowledge_agent')),
                    ('triple', '检测这张裂缝图片，查询最近三天危险告警，并结合本次检测和告警结果根据SOP给出建议', True,
                     ('perception_agent', 'inspection_agent', 'knowledge_agent'))]:
                if label not in args.cases: continue
                # Each acceptance scenario starts with clean trusted history.
                fixture.cid = fixture.fixture.create(user='admin')
                if image:
                    uploaded = fixture.fixture.client.post(fixtures.fixtures.ROOT + '/attachments',
                        headers={**fixture.fixture.headers['admin'], 'X-File-Name': label + '.png', 'Content-Type': 'application/octet-stream'},
                        params={'conversationId': fixture.cid}, content=fixtures.image_bytes())
                    assert uploaded.status_code == 201
                    fixture.attachment = uploaded.json()['id']
                composer_start = len(composer_diagnostics)
                start = time.perf_counter()
                response = fixture.fixture.chat(fixture.cid, user='admin', message=message,
                    request_id='phase5-live-' + label, attachmentIds=[fixture.attachment] if image else [])
                result = outcomes[-1]
                record = {'case': label, 'message': message, 'http_status': response.status_code,
                    'latency_ms': round((time.perf_counter() - start) * 1000, 3), 'status': result.status,
                    'primary_agent': result.routing.primary_agent if result.routing else None,
                    'supporting_agents': list(result.routing.supporting_agents) if result.routing else [],
                    'mode': result.routing.mode if result.routing else None,
                    'dependencies': list(result.routing.dependencies) if result.routing else [],
                    'composer_mode': result.composer_mode, 'composer_fallback_reason': result.composer_fallback_reason,
                    'model_calls': result.trace[-1]['model_calls'], 'trace': result.trace,
                    'response': response.json().get('message', ''),
                    'agent_responses': [{'agent': item.agent_name, 'status': item.status, 'content': item.content,
                        'knowledge_state': item.evidence.get('knowledge_execution', {}).get('state')} for item in result.agent_results],
                    'composer_diagnostics': list(composer_diagnostics[composer_start:]),
                    'route_pass': bool(result.routing and set(result.routing.agent_names) == set(expected)),
                    'completion': result.completion_diagnostics}
                records.append(record)
                print(json.dumps({key: record[key] for key in ('case', 'http_status', 'status', 'mode', 'composer_mode', 'model_calls', 'route_pass')}, ensure_ascii=False), flush=True)
            with fixture.fixture.sessions() as db:
                assert db.query(InspectionAlarmWrite).count() == 0
                count = db.query(InspectionMessage).count()
        output = {'scope': 'Real existing Qwen3-8B HTTP classification, business Agent calls and Composer. Isolated SQL/files and Mock alarm/RAG/SegMAN tools; NOT production project knowledge, live alarms, or real GPU inference. No Java writes.',
                  'message_count': count, 'cases': records, 'metrics': {
                    'successful_composite_status_ratio': sum(row['status'] == 'success' for row in records if row['case'] != 'single') / max(1, sum(row['case'] != 'single' for row in records)),
                    'composer_normal_ratio': sum(row['composer_mode'] == 'llm' for row in records if row['case'] != 'single') / max(1, sum(row['case'] != 'single' for row in records)),
                    'composer_fallback_ratio': sum(row['composer_mode'] == 'fallback' for row in records if row['case'] != 'single') / max(1, sum(row['case'] != 'single' for row in records))}}
        with open(args.output, 'w') as stream: json.dump(output, stream, ensure_ascii=False, indent=2)
        if any(not row['route_pass'] or row['http_status'] != 200 for row in records): raise SystemExit(1)
        if any(row['status'] != 'success' for row in records):
            print('REAL_QWEN_SEMANTIC_ACCEPTANCE_INCOMPLETE (see statuses and evidence gaps; Mock business tools, not GPU)', flush=True)
            if not args.allow_degraded: raise SystemExit(1)
    finally:
        fixture.doCleanups()


if __name__ == '__main__': main()
