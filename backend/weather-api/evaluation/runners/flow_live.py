"""Manual: real existing Qwen + Mock SegMAN, isolated SQL/files, no Java writes.

Run from backend/weather-api:
  PYTHONPATH=. python -m evaluation.runners.flow_live --output /tmp/inspection-flow.json
This does NOT verify GPU inference. Use verify_inspection_segman.py for that.
"""
import argparse
from copy import deepcopy
import json
from unittest.mock import patch

from app.api.v1 import inspection_agent as api
from app.models.inspection import InspectionPerceptionResult
from app.services.inspection_agent import execution, orchestrator
from app.services.inspection_agent.intent_recognizer import IntentRecognizer
from app.services.inspection_agent.segmentation_client import SegmentationClient
from app.services.inspection_agent.perception_report import explanation, fallback, wants_detail
from tests.integration.test_inspection_attachments import image_bytes
import tests.integration.test_inspection_perception as fixtures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    parser.add_argument('--detailed', action='store_true', help='Ask for a detailed report on the first turn')
    parser.add_argument('--turn-count', type=int, choices=(1, 3), default=3)
    args = parser.parse_args()
    fixture = fixtures.PerceptionApiTest(); fixture.setUp()
    records, inputs, outcomes = [], [], []
    coordinator_class = orchestrator.AgentOrchestrator
    try:
        class ObservedCoordinator(coordinator_class):
            def run(self, *call_args, **kwargs):
                value = super().run(*call_args, **kwargs)
                outcomes.append(value)
                return value

        def segmentation(path, size):
            index = len(records)
            payload = fixtures.segman_result('危险裂缝' if index == 2 else '普通裂缝')
            payload.update(min_width=[2, 1, 3][index], max_width=[4, 3, 5][index],
                           average_width=[3, 2, 4][index], crack_pixels=[10, 20, 30][index])
            return SegmentationClient.validate(payload, size)

        with patch.object(api, 'routing_enabled', return_value=True), \
                patch.object(api, 'AgentOrchestrator', side_effect=lambda: ObservedCoordinator(recognizer=IntentRecognizer())), \
                patch.object(execution, 'get_tool_runtime', return_value=fixture.fixture.tool_runtime), \
                patch.object(SegmentationClient, 'segment', side_effect=segmentation) as segman:
            for index, message in enumerate(('检测这张图片的裂缝，请提供详细分析报告' if args.detailed else '检测这张图片的裂缝', '还有这张', '这张呢')[:args.turn_count]):
                if index:
                    uploaded = fixture.fixture.client.post(fixtures.fixtures.ROOT + '/attachments',
                        headers={**fixture.fixture.headers['admin'], 'X-File-Name': 'image-' + str(index) + '.png',
                                 'Content-Type': 'application/octet-stream'},
                        params={'conversationId': fixture.cid}, content=image_bytes())
                    assert uploaded.status_code == 201, 'upload failed'
                    fixture.attachment = uploaded.json()['id']
                inputs.append(fixture.attachment)
                response = fixture.fixture.chat(fixture.cid, user='admin', message=message,
                    request_id='live-flow-' + str(index), attachmentIds=[fixture.attachment])
                assert response.status_code == 200, response.text
                outcome = outcomes[-1]
                assert outcome.status in {'success', 'degraded'}, outcome.status
                assert outcome.routing.agent_names == ('perception_agent',), outcome.routing.agent_names
                tools = [item for item in outcome.trace if item['event'] == 'tool_execution']
                assert any(item['tool_name'] == 'segment_crack_image' and item['success']
                           and item['handler_executed'] and not item['cached'] for item in tools)
                with fixture.fixture.sessions() as db:
                    result = db.query(InspectionPerceptionResult).filter_by(attachment_id=fixture.attachment).one()
                    metrics = deepcopy(result.metrics)
                row = {'turn': index + 1, 'image': 'ABC'[index], 'message': message,
                       'intent': next(item for item in outcome.trace if item['event'] == 'intent'),
                       'agents': list(outcome.routing.agent_names), 'metrics': metrics,
                       'tool_calls_so_far': segman.call_count, 'model': response.json()['model'],
                       'assistant_response': response.json()['message'],
                       'model_commentary': outcome.agent_results[0].content,
                       'natural_commentary_retained': explanation(outcome.agent_results[0].content, metrics, detailed=wants_detail(message)) != fallback(metrics)}
                records.append(row)
                print(json.dumps({key: row[key] for key in ('turn', 'image', 'intent', 'agents', 'tool_calls_so_far')}, ensure_ascii=False), flush=True)
            with fixture.fixture.sessions() as db:
                results = db.query(InspectionPerceptionResult).all()
                assert len(results) == args.turn_count
                assert {row.attachment_id for row in results} == set(inputs)
                assert len({row.overlay_attachment_id for row in results}) == args.turn_count
            assert segman.call_count == args.turn_count
        with open(args.output, 'w') as stream:
            json.dump({'validation': 'Real Qwen3-8B HTTP calls, real Weather chat/authorization/tool loop and isolated SQL/file persistence; SegMAN mocked, NOT GPU inference; no Java alarm writes.',
                       'distinct_current_images': args.turn_count, 'distinct_results': args.turn_count, 'turns': records}, stream, ensure_ascii=False, indent=2)
        print(('REAL_QWEN_THREE_TURNS_SUCCESS' if args.turn_count == 3 else 'REAL_QWEN_REPORT_SUCCESS') + ' (SegMAN Mock; not GPU inference)', flush=True)
    finally:
        fixture.doCleanups()


if __name__ == '__main__':
    main()
