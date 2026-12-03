"""Real Qwen A-F smoke: synthetic business tools, unchanged production limits.

Run from weather-api: PYTHONPATH=. python -m evaluation.runners.response_structured --output FILE
Workflow and direct audited-handoff tests are recorded separately; no baseline,
retry, forced routing or additional production model call is used.
"""
import argparse
from dataclasses import asdict, replace
import json
from pathlib import Path
from unittest.mock import patch

QUESTIONS = [
    '查询最近三天危险裂缝告警。',
    '查询最近三天危险裂缝告警，并给出处置建议。',
    '检测图片并解释裂缝类别和宽度。',
    '检测图片并结合知识库给出建议。',
    '查询危险告警，同时检测当前图片。',
    '普通裂缝和危险裂缝有什么区别？',
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv('.env')
    from tests.fixtures.inspection_phase5_fixtures import FlowFixture, IMAGE
    from tests.integration.test_inspection_agent_tools import USER
    from tests.unit.test_inspection_routing import context_for
    from tests.integration.test_inspection_multi_agent import alarm_result
    from tests.integration.test_inspection_agent_rag_tool import knowledge_result
    from tests.unit.test_inspection_unified_facts import audited_inputs, METRICS
    from app.services import inspection_llm
    from app.services.inspection_agent import execution, orchestrator
    from app.services.inspection_agent.collaboration_resolver import CollaborationResolver
    from app.services.inspection_agent.business_agents import get_agent_registry
    from app.services.inspection_agent.response_composer import ResponseComposer, composer_json_schema, _json_whitespace
    from app.services.inspection_agent.answer_evidence import EvidenceLedger, FACT_DESCRIPTORS
    from app.services.inspection_agent.tool_registry import ALARM_TOOL, KNOWLEDGE_TOOL, SEGMENT_TOOL
    from app.services.inspection_agent.request_control import OrchestrationLimits, RequestControl

    rag = knowledge_result()
    rag['chunks'][0]['content'] = '建议对照原图核对分割边界，记录现场复测结果，确认变化后交专业人员评估。'
    records = []
    complete = inspection_llm._complete
    args.output.parent.mkdir(parents=True, exist_ok=True)
    schemas = {}
    for name, alarm, segment in [('alarm_only', True, False), ('image_only', False, True),
                                  ('both', True, True), ('no_business_result', False, False)]:
        data, _ = audited_inputs(alarm=alarm, segment=segment)
        schemas[name] = composer_json_schema(EvidenceLedger.build(data))
    (args.output.parent / 'composer-schemas.json').write_text(json.dumps(schemas, ensure_ascii=False, indent=2))
    (args.output.parent / 'fact-descriptors.json').write_text(json.dumps(
        {key: asdict(value) for key, value in FACT_DESCRIPTORS.items()}, ensure_ascii=False, indent=2))

    def save():
        args.output.write_text(json.dumps({'scope': 'Real configured Qwen; synthetic business tools/data',
            'timeout_seconds': 60, 'max_model_calls': 7, 'cases': records}, ensure_ascii=False, indent=2))

    def observed(messages, request_id, *positional, **kwargs):
        response, model = complete(messages, request_id, *positional, **kwargs)
        model_responses.append({'stage': request_id, 'model': model})
        if request_id == 'inspection-composer':
            composer_responses.append(response.get('content'))
        return response, model

    def record_composer():
        selections = []
        for text in composer_responses:
            try:
                value = json.loads(_json_whitespace(text))
                selections.append([{'facts_to_show': section.get('facts_to_show'),
                                    'comparisons': section.get('comparisons'), 'source_refs': section.get('source_refs')}
                                   for section in value.get('sections', [])])
            except (TypeError, ValueError, AttributeError):
                selections.append(None)
        return {'models': model_responses, 'composer_responses': composer_responses,
                'composer_calls': sum(item['stage'] == 'inspection-composer' for item in model_responses),
                'composer_selections': selections}

    missing_workflow = set()
    for index, question in enumerate(QUESTIONS):
        flow = FlowFixture(); flow.setUp()
        model_responses, composer_responses, tool_calls = [], [], []
        def alarm_tool(ctx, arguments):
            tool_calls.append(ALARM_TOOL.name)
            return alarm_result(arguments)
        def knowledge_tool(ctx, arguments):
            tool_calls.append(KNOWLEDGE_TOOL.name)
            return rag
        def segment_tool(ctx, arguments):
            tool_calls.append(SEGMENT_TOOL.name)
            return {'success': True, 'result_id': 'e' * 32, 'attachment_id': IMAGE['id'],
                    'overlay_attachment_id': 'f' * 32, 'metrics': dict(METRICS),
                    'result_url': '/api/v1/agent/inspection/perception-results/' + 'e' * 32}
        try:
            context = context_for(question)
            if index in (2, 3, 4): context.attachments = (IMAGE,)
            tools = {
                ALARM_TOOL.name: replace(ALARM_TOOL, handler=alarm_tool),
                KNOWLEDGE_TOOL.name: replace(KNOWLEDGE_TOOL, handler=knowledge_tool, cache_ttl=0),
                SEGMENT_TOOL.name: replace(SEGMENT_TOOL, handler=segment_tool)}
            registry = get_agent_registry()
            with patch.object(execution, 'TOOLS', tools), patch.object(execution, 'get_tool_runtime', return_value=flow.runtime), \
                    patch.object(inspection_llm, '_complete', side_effect=observed):
                result = orchestrator.AgentOrchestrator(scheduler=flow.scheduler,
                    resolver=CollaborationResolver(registry=registry, tools=tools),
                    composer=ResponseComposer(), limits=OrchestrationLimits()).run(
                        question, 'unified-business-facts-smoke', USER, 'synthetic-eval-token', context_loader=lambda: context)
            expected = ([ALARM_TOOL.name] if index in (0, 1) else [SEGMENT_TOOL.name] if index == 2
                        else [SEGMENT_TOOL.name, KNOWLEDGE_TOOL.name] if index == 3
                        else [ALARM_TOOL.name, SEGMENT_TOOL.name] if index == 4 else [])
            missing = sorted(set(expected) - set(tool_calls))
            if missing: missing_workflow.add(index)
            record = {'case': chr(65 + index), 'scope': 'workflow', 'question': question,
                'mode': result.composer_mode, 'status': result.status, 'fallback_reason': result.composer_fallback_reason,
                'answer': result.content, 'sources': result.sources, 'expected_business_tools': expected,
                'actual_tool_calls': tool_calls, 'missing_expected_tools': missing,
                'model_calls': result.trace[-1].get('model_calls'), **record_composer(),
                'composer_diagnostics': result.composer_diagnostics,
                'agents': [{'name': item.agent_name, 'status': item.status, 'error_code': item.error_code}
                           for item in result.agent_results]}
            records.append(record); save()
            print(json.dumps({k: record[k] for k in ('case', 'scope', 'mode', 'model_calls', 'fallback_reason', 'missing_expected_tools')}, ensure_ascii=False), flush=True)
        finally:
            flow.doCleanups()

    # Independent protocol tests for the three focus cases, plus any workflow
    # missing its intended tools. These do not replace or retry workflow cases.
    for index in sorted({0, 4, 5} | missing_workflow):
        data, base = audited_inputs(alarm=index in (0, 1, 4), segment=index in (2, 3, 4),
                                   sources=index in (1, 3), question=QUESTIONS[index])
        model_responses, composer_responses = [], []
        control = RequestControl(OrchestrationLimits())
        result = ResponseComposer(observed).compose(data, base, control)
        record = {'case': chr(65 + index) + '-composer', 'scope': 'direct_synthetic_audited_handoff',
            'question': QUESTIONS[index], 'mode': result.composer_mode, 'status': result.status,
            'fallback_reason': result.composer_fallback_reason, 'answer': result.content, 'sources': result.sources,
            'model_calls': control.model_calls, **record_composer(), 'composer_diagnostics': result.composer_diagnostics,
            'available_facts': EvidenceLedger.build(data).presentation_catalog()}
        records.append(record); save()
        print(json.dumps({k: record[k] for k in ('case', 'scope', 'mode', 'model_calls', 'fallback_reason')}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
