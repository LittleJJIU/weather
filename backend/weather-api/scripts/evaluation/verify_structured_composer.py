"""Real Qwen A-D smoke with synthetic, audited business tools (no comparison run).

Run from weather-api: PYTHONPATH=.:tests python scripts/evaluation/verify_structured_composer.py --output FILE
Keeps the production 60-second deadline and model-call budget. Never calls real
alarm, segmentation or RAG services; all model stages use the configured Qwen.
"""
import argparse
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

QUESTIONS = [
    '查询最近三天危险裂缝告警。',
    '查询最近三天危险裂缝告警，并给出人工复核建议。',
    '检测裂缝图像，解释最大宽度、平均宽度以及二者差值。',
    '检测裂缝图像，并结合知识库内容给出建议。',
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv('.env')
    from inspection_phase5_fixtures import FlowFixture, IMAGE
    from test_inspection_agent_tools import USER
    from test_inspection_routing import context_for
    from test_inspection_multi_agent import alarm_result
    from test_inspection_agent_rag_tool import knowledge_result
    from app.services import inspection_llm
    from app.services.inspection_agent import execution, orchestrator
    from app.services.inspection_agent.collaboration_resolver import CollaborationResolver
    from app.services.inspection_agent.business_agents import get_agent_registry
    from app.services.inspection_agent.response_composer import ResponseComposer, composer_json_schema
    from app.services.inspection_agent.answer_evidence import EvidenceLedger
    from app.services.inspection_agent.tool_registry import ALARM_TOOL, KNOWLEDGE_TOOL, SEGMENT_TOOL
    from app.services.inspection_agent.request_control import OrchestrationLimits, RequestControl
    import test_inspection_phase5 as phase5

    metrics = dict(detected=True, type='普通裂缝', min_width_px=2.0, max_width_px=4.0,
                   avg_width_px=3.0, crack_pixels=10, width_unit='px', image_width=16, image_height=12)
    rag = knowledge_result()
    rag['chunks'][0]['content'] = '建议对照原图核对分割边界，记录现场复测结果，确认变化后交专业人员评估。'
    records = []
    complete = inspection_llm._complete
    def save():
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps({'scope': 'Real configured Qwen; synthetic business tools/data',
            'timeout_seconds': 60, 'max_model_calls': 7, 'cases': records}, ensure_ascii=False, indent=2))
    for index, question in enumerate(QUESTIONS):
        flow = FlowFixture(); flow.setUp()
        model_responses, composer_responses = [], []
        def observed(messages, request_id, *positional, **kwargs):
            response, model = complete(messages, request_id, *positional, **kwargs)
            model_responses.append({'stage': request_id, 'model': model})
            if request_id == 'inspection-composer':
                composer_responses.append(response.get('content'))
            return response, model
        try:
            context = context_for(question)
            if index >= 2: context.attachments = (IMAGE,)
            tools = {
                ALARM_TOOL.name: replace(ALARM_TOOL, handler=lambda ctx, a: alarm_result(a)),
                KNOWLEDGE_TOOL.name: replace(KNOWLEDGE_TOOL, handler=lambda ctx, a: rag, cache_ttl=0),
                SEGMENT_TOOL.name: replace(SEGMENT_TOOL, handler=lambda ctx, a: {
                    'success': True, 'result_id': 'e' * 32, 'attachment_id': IMAGE['id'],
                    'overlay_attachment_id': 'f' * 32, 'metrics': metrics,
                    'result_url': '/api/v1/agent/inspection/perception-results/' + 'e' * 32})}
            registry = get_agent_registry()
            with patch.object(execution, 'TOOLS', tools), patch.object(execution, 'get_tool_runtime', return_value=flow.runtime), \
                    patch.object(inspection_llm, '_complete', side_effect=observed):
                result = orchestrator.AgentOrchestrator(scheduler=flow.scheduler,
                    resolver=CollaborationResolver(registry=registry, tools=tools),
                    composer=ResponseComposer(), limits=OrchestrationLimits()).run(
                        question, 'structured-composer-smoke', USER, 'synthetic-eval-token', context_loader=lambda: context)
            record = {'case': chr(65 + index), 'question': question, 'mode': result.composer_mode,
                'status': result.status, 'fallback_reason': result.composer_fallback_reason,
                'answer': result.content, 'sources': result.sources,
                'model_calls': result.trace[-1].get('model_calls'), 'models': model_responses,
                'composer_responses': composer_responses,
                'composer_diagnostics': result.composer_diagnostics,
                'agents': [{'name': item.agent_name, 'status': item.status, 'error_code': item.error_code}
                           for item in result.agent_results]}
            records.append(record); save()
            print(json.dumps({k: record[k] for k in ('case', 'mode', 'status', 'model_calls', 'fallback_reason')}, ensure_ascii=False), flush=True)
        finally:
            flow.doCleanups()

    # Direct Composer C/D coverage in addition to actual routing, which may
    # choose a single-Agent path. These are separate synthetic handoff smoke
    # cases, not additional production calls or retries.
    for index in (2, 3):
        data, base = phase5.ComposerContractTest().inputs()
        data = replace(data, user_request=QUESTIONS[index],
            verified_facts=({**data.verified_facts[0], 'metrics': metrics},),
            verified_sources=tuple(rag['chunks']) if index == 3 else ())
        model_responses, composer_responses = [], []
        control = RequestControl(OrchestrationLimits())
        result = ResponseComposer(observed).compose(data, base, control)
        record = {'case': chr(65 + index) + '-composer', 'scope': 'direct Composer with audited synthetic input',
            'question': QUESTIONS[index], 'mode': result.composer_mode, 'status': result.status,
            'fallback_reason': result.composer_fallback_reason, 'answer': result.content,
            'model_calls': control.model_calls, 'models': model_responses,
            'composer_responses': composer_responses, 'composer_diagnostics': result.composer_diagnostics}
        records.append(record); save()
        print(json.dumps({k: record[k] for k in ('case', 'mode', 'status', 'model_calls', 'fallback_reason')}, ensure_ascii=False), flush=True)
    (args.output.parent / 'composer-schema.json').write_text(
        json.dumps(composer_json_schema(EvidenceLedger.build(data)), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
