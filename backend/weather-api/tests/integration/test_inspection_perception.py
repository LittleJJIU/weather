"""Mock SegMAN contract and actual ToolRuntime/API integration; no GPU claims."""
import base64
import copy
import io
import json
import os
import tempfile
import unittest
from collections import deque
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image
from app.api.v1 import inspection_agent as api
from app.models.inspection import InspectionPerceptionResult, InspectionAlarmWrite, InspectionMessage
from app.services.inspection_agent import execution, orchestrator
from app.services.inspection_agent.business_agents import PerceptionAgent
from app.services.inspection_agent.routing import decide_routing, resolve_routing_query, GENERAL, TECHNICAL as PERCEPTION, TECHNICAL as INSPECTION, KNOWLEDGE
from app.services.inspection_agent.segmentation_client import SegmentationClient, SegmentationError, segman_origin
from app.services.inspection_agent.tool_registry import SEGMENT_TOOL, TOOLS, ALARM_TOOL, validate_arguments
from app.services.inspection_agent.prompts import INSPECTION_SYSTEM_PROMPT, KNOWLEDGE_SYSTEM_PROMPT
from app.services.inspection_agent.time_ranges import ToolInputError
from tests.integration.test_inspection_agent_rag_tool import PassBudget
from tests.integration.test_inspection_agent_tools import call, final, NOW
from tests.unit.test_inspection_routing import intent, context_for
from tests.integration.test_inspection_attachments import image_bytes
import tests.integration.test_inspection_conversations as fixtures


def segman_result(kind='普通裂缝'):
    return {'segmented_image': 'data:image/png;base64,' + base64.b64encode(image_bytes()).decode(),
            'min_width': 2.0, 'max_width': 4.0, 'average_width': 3.0, 'width_unit': 'px',
            'type': kind, 'crack_pixels': 10}


class SegmentationContractTest(unittest.TestCase):
    def test_valid_metrics_and_overlay_are_separated_from_model_payload(self):
        metrics, image = SegmentationClient.validate(segman_result(), (16, 12))
        self.assertEqual(metrics['width_unit'], 'px')
        self.assertEqual(metrics['crack_pixels'], 10)
        self.assertTrue(image.startswith(b'\x89PNG'))
        self.assertNotIn('base64', json.dumps(metrics))
        empty = segman_result('无裂缝'); empty.update(min_width=0, max_width=0, average_width=0, crack_pixels=0)
        self.assertFalse(SegmentationClient.validate(empty, (16, 12))[0]['detected'])

    def test_invalid_types_widths_pixels_and_overlay_are_rejected(self):
        for changes in ({'type': 'unknown'}, {'width_unit': 'mm'}, {'max_width': float('nan')},
                        {'min_width': True}, {'min_width': -1}, {'average_width': 90},
                        {'crack_pixels': True}, {'crack_pixels': 10000}, {'crack_pixels': 0},
                        {'segmented_image': 'http://evil.invalid/a.png'},
                        {'segmented_image': 'data:image/png;base64,invalid'},
                        {'segmented_image': 'data:image/svg+xml;base64,PHN2Zz4='}):
            with self.subTest(changes=changes), self.assertRaises((ValueError, TypeError)):
                SegmentationClient.validate({**segman_result(), **changes}, (16, 12))
        with self.assertRaises(ValueError): SegmentationClient.validate(segman_result(), (10, 10))

    def test_fixed_server_origin_and_no_model_url_or_path_arguments(self):
        for origin in ('http://user:password@host', 'http://host/path', 'file:///etc/passwd', 'http://host?x=1'):
            with patch.dict(os.environ, {'INSPECTION_SEGMAN_BASE_URL': origin}), self.assertRaises(SegmentationError):
                segman_origin()
        with self.assertRaises(ToolInputError):
            validate_arguments(SEGMENT_TOOL, '{"attachment_id":"' + 'a' * 32 + '","url":"http://evil"}', '', NOW)
        self.assertEqual(SEGMENT_TOOL.cache_ttl, 0)

    def test_routing_uses_authorized_image_metadata_and_supports_agent_pairs(self):
        image = {'id': 'a' * 32, 'kind': 'image', 'mime': 'image/png', 'size': 100, 'metadata': {'width': 16, 'height': 12}}
        for question, result, expected in [
            ('检测这张图片的裂缝', intent('perception_query'), (PERCEPTION,)),
            ('检测图片裂缝，按照SOP怎么处理', intent('perception_query', ['knowledge_query'], grounded_knowledge=True), (PERCEPTION, KNOWLEDGE)),
            ('检测图片裂缝，查询最近三天告警有多少', intent('perception_query', ['alarm_query']), (INSPECTION,))]:
            context = context_for(question)
            decision = decide_routing(result, question, resolve_routing_query(context, question, NOW), [image])
            self.assertEqual(decision.agent_names, expected)
            self.assertTrue(decision.requires_perception)
            self.assertEqual(decision.attachment_metadata[0]['id'], image['id'])
        # A malicious filename cannot itself create a visual task.
        decision = decide_routing(intent('general_chat'), '你好', context_for('你好').query_resolution, [image])
        self.assertEqual(decision.agent_names, (GENERAL,))

    def test_private_document_counts_do_not_become_live_alarm_queries(self):
        document = {'id': 'a' * 32, 'kind': 'text', 'mime': 'text/csv', 'size': 100, 'metadata': {}}
        question = '统计附件CSV中的危险告警数量'
        context = context_for(question); context.attachments = (document,)
        resolution = resolve_routing_query(context, question, NOW)
        decision = decide_routing(intent('alarm_query'), question, resolution, [document])
        self.assertEqual(decision.agent_names, (KNOWLEDGE,))
        self.assertFalse(decision.requires_alarm)
        question = '分析附件CSV并查询最近三天告警有多少'
        context = context_for(question); context.attachments = (document,)
        resolution = resolve_routing_query(context, question, NOW)
        decision = decide_routing(intent('alarm_query', ['document_analysis']), question, resolution, [document])
        self.assertEqual(decision.agent_names, (INSPECTION, KNOWLEDGE))
        self.assertTrue(decision.requires_alarm)


class PerceptionApiTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.InspectionConversationsTest(); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, {'INSPECTION_ATTACHMENT_ROOT': self.temp.name,
            'INSPECTION_SEGMAN_BASE_URL': 'http://segman.internal:5001', 'INSPECTION_ALARM_WRITE_ALLOWED_ROLES': 'admin'})
        env.start(); self.addCleanup(env.stop)
        self.cid = self.fixture.create(user='admin')
        uploaded = self.fixture.client.post(fixtures.ROOT + '/attachments', headers={**self.fixture.headers['admin'],
            'X-File-Name': 'crack.png', 'Content-Type': 'application/octet-stream'},
            params={'conversationId': self.cid}, content=image_bytes())
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        self.attachment = uploaded.json()['id']

    def detect(self, *, fail=False, forged_id=None, client_request_id='perception-id', message='检测这张图片的裂缝', recognized=None, payload=None, explanation_content=None, recognizer=None):
        reply = call(json.dumps({'attachment_id': forged_id or self.attachment}), SEGMENT_TOOL.name)
        scripts = deque([reply, final(explanation_content or '真实工具返回普通裂缝，像素宽度为2到4px。'), final('不应编造9999毫米')])
        recognition = recognizer or MagicMock()
        if recognizer is None: recognition.recognize.return_value = recognized or intent('perception_query')
        from app.services.inspection_agent.response_composer import ResponseComposer
        def no_live_composer(*_args, **_kwargs): raise ValueError('fixture composer unavailable')
        coordinator = orchestrator.AgentOrchestrator(recognizer=recognition, composer=ResponseComposer(no_live_composer))
        self.model_messages = []
        def model(messages, *args, **kwargs):
            self.model_messages.append(copy.deepcopy(list(messages)))
            if any(t['function']['name']=='search_inspection_knowledge' for t in kwargs.get('tools', [])):
                body = explanation_content or '一般建议人工复核。项目SOP尚未核实。'
                if explanation_content:
                    try:
                        parts=json.loads(explanation_content);body='\n'.join(parts.values())
                        body=body.replace('{{width_comparison}}，','').replace('{{area_summary}}，','')
                    except ValueError: pass
                return final(body), 'mock-qwen'
            if kwargs.get('system_prompt') == INSPECTION_SYSTEM_PROMPT:
                return (final('告警数量0。') if any(item.get('role') == 'tool' for item in messages) else call()), 'mock-qwen'
            return scripts.popleft(), 'mock-qwen'
        upstream = MagicMock(status_code=200)
        upstream.iter_content.return_value = [json.dumps(payload or segman_result()).encode()]
        upstream.__enter__.return_value = upstream
        session = MagicMock(); session.__enter__.return_value = session
        session.post.return_value = upstream
        if fail: session.post.side_effect = __import__('requests').ConnectionError('private-secret')
        with patch.object(api, 'routing_enabled', return_value=True), patch.object(api, 'AgentOrchestrator', return_value=coordinator), \
                patch.object(execution, 'TOOLS', {**execution.TOOLS, ALARM_TOOL.name: replace(ALARM_TOOL,
                    handler=lambda _context, args: {'success': True, **args, 'total': 0, 'records': [], 'returned_count': 0})}), \
                patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()), \
                patch.object(execution, 'complete_turn', side_effect=model), \
                patch.object(execution, 'get_tool_runtime', return_value=self.fixture.tool_runtime), \
                patch('app.services.inspection_agent.segmentation_client.requests.Session', return_value=session):
            response = self.fixture.chat(self.cid, user='admin', message=message,
                request_id=client_request_id, attachmentIds=[self.attachment])
        return response, session

    def test_perception_knowledge_and_perception_inspection_execute_through_real_shared_loop(self):
        knowledge, _ = self.detect(client_request_id='with-knowledge', message='检测图片裂缝，按照SOP怎么处理',
            recognized=intent('perception_query', ['knowledge_query']))
        self.assertEqual(knowledge.status_code, 200, knowledge.text)
        self.assertIn('人工复核', knowledge.json()['message'])
        inspection, _ = self.detect(client_request_id='with-inspection', message='检测图片裂缝，查询最近三天告警有多少',
            recognized=intent('perception_query', ['alarm_query']))
        self.assertEqual(inspection.status_code, 200, inspection.text)
        self.assertIn('0条裂缝告警', inspection.json()['message'])
        self.assertIn('普通裂缝', inspection.json()['message'])

    def test_mock_segman_full_chain_persists_protected_overlay_without_alarm_write(self):
        response, session = self.detect()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('最小宽度：2.00 px', response.json()['message'])
        self.assertIn('最大宽度：4.00 px', response.json()['message'])
        self.assertIn('平均宽度：3.00 px', response.json()['message'])
        self.assertIn('10', response.json()['message'])
        self.assertNotIn('9999', response.text)
        self.assertNotIn('base64', json.dumps(self.model_messages))
        session.post.assert_called_once()
        self.assertEqual(session.post.call_args.args[0], 'http://segman.internal:5001/upload_image')
        self.assertFalse(session.trust_env)
        with self.fixture.sessions() as db:
            result = db.query(InspectionPerceptionResult).one()
            self.result_id = result.id
            self.assertEqual(db.query(InspectionAlarmWrite).count(), 0)
            self.assertEqual(db.query(InspectionMessage).count(), 2)
        detail = self.fixture.client.get(fixtures.ROOT + '/conversations/' + self.cid, headers=self.fixture.headers['admin']).json()
        overlay = detail['messages'][1]['attachments'][0]
        self.assertTrue(overlay['metadata']['derived'])
        self.assertEqual(overlay['metadata']['sourceAttachment']['id'], self.attachment)
        self.assertTrue(overlay['metadata']['sourceAttachment']['available'])
        self.assertEqual(overlay['metadata']['resultId'], self.result_id)
        good = self.fixture.client.get(fixtures.ROOT + '/attachments/' + overlay['id'] + '/content', headers=self.fixture.headers['admin'])
        bad = self.fixture.client.get(fixtures.ROOT + '/attachments/' + overlay['id'] + '/content', headers=self.fixture.headers['a'])
        self.assertEqual(good.status_code, 200); self.assertEqual(bad.status_code, 404)

    def test_valid_qwen_commentary_survives_full_audited_api_chain(self):
        from tests.unit.test_inspection_perception_report import ANALYSIS, ADVICE
        selected = {'analysis': ANALYSIS, 'recommendations': ADVICE}
        response, _ = self.detect(message='检测图片并解释结果',
            recognized=intent('perception_query', ['knowledge_query'], knowledge_dependencies=('segmentation_result',)),
            explanation_content=json.dumps(selected, ensure_ascii=False))
        self.assertEqual(response.status_code, 200, response.text)
        text = response.json()['message']
        self.assertIn('以排除局部误分割对宽度统计的影响', text)
        self.assertIn(ADVICE, text)
        self.assertIn('最大宽度：4.00 px', text)
        self.assertIn('裂缝像素数量：10', text)
        self.assertNotIn('"analysis"', text)

    def test_detailed_natural_report_is_preserved_through_api(self):
        from tests.unit.test_inspection_perception_report import ANALYSIS, ADVICE, EXPANDED
        response, _ = self.detect(message='检测图片裂缝，请提供详细分析报告',
            recognized=intent('perception_query', ['knowledge_query'], knowledge_dependencies=('segmentation_result',)),
            explanation_content=json.dumps({'analysis': ANALYSIS + EXPANDED, 'recommendations': ADVICE}, ensure_ascii=False))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(EXPANDED, response.json()['message'])
        self.assertIn('最大宽度：4.00 px', response.json()['message'])

    def test_inline_source_reference_tracks_deleted_original_on_history_reload(self):
        response, _ = self.detect()
        self.assertEqual(response.status_code, 200, response.text)
        deleted = self.fixture.client.delete(fixtures.ROOT + '/attachments/' + self.attachment,
            headers=self.fixture.headers['admin'])
        self.assertEqual(deleted.status_code, 204)
        detail = self.fixture.client.get(fixtures.ROOT + '/conversations/' + self.cid,
            headers=self.fixture.headers['admin']).json()
        overlay = detail['messages'][1]['attachments'][0]
        self.assertTrue(overlay['available'])
        self.assertFalse(overlay['metadata']['sourceAttachment']['available'])
        self.assertEqual(overlay['metadata']['sourceAttachment']['id'], self.attachment)

    def test_unavailable_segman_cannot_return_old_or_invented_detection(self):
        response, session = self.detect(fail=True)
        self.assertEqual(response.status_code, 502, response.text)
        self.assertEqual(response.json()['detail']['code'], 'segmentation_unavailable')
        self.assertNotIn('9999', response.text)
        self.assertNotIn('private-secret', response.text)
        with self.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionPerceptionResult).count(), 0)
            self.assertEqual(db.query(InspectionMessage).count(), 0)

    def test_segman_failure_uses_existing_shared_breaker_and_does_not_reset_on_new_agent(self):
        with patch.object(execution, 'TOOLS', {**TOOLS, SEGMENT_TOOL.name: replace(SEGMENT_TOOL, failure_threshold=1)}):
            first, session = self.detect(fail=True, client_request_id='breaker-one')
            self.assertEqual(first.status_code, 502)
            session.post.assert_called_once()
            second, next_session = self.detect(client_request_id='breaker-two')
            self.assertEqual(second.status_code, 502)
            next_session.post.assert_not_called()
        stats = self.fixture.tool_runtime.stats(SEGMENT_TOOL.name)
        self.assertGreaterEqual(stats['rejected'], 1)

    def test_no_crack_result_cannot_create_alarm(self):
        payload = segman_result('无裂缝'); payload.update(min_width=0, max_width=0, average_width=0, crack_pixels=0)
        response, _ = self.detect(payload=payload)
        self.assertEqual(response.status_code, 200, response.text)
        with self.fixture.sessions() as db: result_id = db.query(InspectionPerceptionResult).one().id
        prepared = self.fixture.client.post(fixtures.ROOT + '/perception-results/' + result_id + '/alarm/prepare',
            headers=self.fixture.headers['admin'], json={'clientRequestId': 'no-crack'})
        self.assertEqual(prepared.status_code, 422)

    def test_model_suggested_image_id_is_ignored_and_current_authorized_image_is_used(self):
        response, session = self.detect(forged_id='b' * 32)
        self.assertEqual(response.status_code, 200, response.text)
        session.post.assert_called_once()
        self.assertEqual(self.model_messages, [])
        with self.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionPerceptionResult).one().attachment_id, self.attachment)

    def test_segmentation_replay_never_runs_inference_twice(self):
        response, session = self.detect()
        with patch('app.services.inspection_agent.segmentation_client.requests.Session') as upstream:
            replay = self.fixture.chat(self.cid, user='admin', message='检测这张图片的裂缝',
                request_id='perception-id', attachmentIds=[self.attachment])
        self.assertEqual(replay.json(), {key:value for key,value in response.json().items() if key not in {'debug','diagnostics'}})
        upstream.assert_not_called()

    def test_confirmed_alarm_write_permissions_confirmation_and_idempotency(self):
        response, _ = self.detect(); self.assertEqual(response.status_code, 200, response.text)
        with self.fixture.sessions() as db: result_id = db.query(InspectionPerceptionResult).one().id
        root = fixtures.ROOT + '/perception-results/' + result_id + '/alarm'
        headers = self.fixture.headers['admin']
        self.assertEqual(self.fixture.client.post(root + '/prepare', headers=self.fixture.headers['a'],
            json={'clientRequestId': 'write-id'}).status_code, 403)
        premature = self.fixture.client.post(root + '/confirm', headers=headers, json={
            'clientRequestId': 'write-id', 'confirmationToken': 'x' * 40, 'confirmed': True})
        self.assertEqual(premature.status_code, 409)
        prepared = self.fixture.client.post(root + '/prepare', headers=headers, json={'clientRequestId': 'write-id'})
        self.assertEqual(prepared.status_code, 200, prepared.text)
        upstream = MagicMock(); upstream.__enter__.return_value = upstream
        upstream.post.return_value.status_code = 200; upstream.post.return_value.text = '文件已保存: result.png'
        def spring(url, *, headers, files, data, **kwargs):
            import hashlib
            from concurrent.futures import ThreadPoolExecutor
            grant = headers.get('X-Alarm-Grant')
            self.assertTrue(grant)
            self.assertNotEqual(grant, prepared.json()['confirmationToken'])
            payload = dict(data, sha256=hashlib.sha256(files['file'][1].read()).hexdigest())

            def consume(values):
                return self.fixture.client.post(fixtures.ROOT + '/internal/alarm-consume',
                    headers={**self.fixture.headers['admin'], 'X-Alarm-Grant': grant}, json=values).status_code

            for invalid in [dict(payload, sha256='0'*64), dict(payload, max_width=999),
                            dict(payload, clientRequestId='other')]:
                self.assertEqual(consume(invalid), 403)
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sorted(pool.map(consume, [payload, payload])), [200, 403])
            return upstream.post.return_value

        upstream.post.side_effect = spring
        body = {'clientRequestId': 'write-id', 'confirmationToken': prepared.json()['confirmationToken'], 'confirmed': True}
        with patch('app.services.inspection_agent.alarm_write.requests.Session', return_value=upstream), \
                patch('app.services.inspection_agent.alarm_write.business_access_token', return_value='current-user-token'):
            first = self.fixture.client.post(root + '/confirm', headers=headers, json=body)
            second = self.fixture.client.post(root + '/confirm', headers=headers, json=body)
            third = self.fixture.client.post(root + '/prepare', headers=headers, json={'clientRequestId': 'new-id'})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(third.json()['status'], 'completed')
        upstream.post.assert_called_once()
        self.assertTrue(upstream.post.call_args.args[0].endswith('/api/agent/alarms/image'))
        self.assertEqual(upstream.post.call_args.kwargs['headers']['Authorization'], 'Bearer current-user-token')

    def test_expired_confirmation_never_contacts_spring(self):
        from datetime import datetime, timedelta
        self.detect()
        with self.fixture.sessions() as db:
            ident = db.query(InspectionPerceptionResult).one().id
        root = fixtures.ROOT + '/perception-results/' + ident + '/alarm'
        headers = self.fixture.headers['admin']
        body = {'clientRequestId': 'expired'}
        receipt = self.fixture.client.post(root + '/prepare', headers=headers, json=body).json()
        with self.fixture.sessions() as db:
            db.query(InspectionAlarmWrite).one().expires_at = datetime.utcnow() - timedelta(seconds=1)
            db.commit()
        with patch('app.services.inspection_agent.alarm_write.requests.Session') as upstream:
            response = self.fixture.client.post(root + '/confirm', headers=headers, json=dict(
                body, confirmationToken=receipt['confirmationToken'], confirmed=True))
            self.assertEqual(response.status_code, 403)
            upstream.assert_not_called()

    def test_unknown_write_outcome_is_fenced_without_automatic_retry(self):
        self.detect()
        with self.fixture.sessions() as db: result_id = db.query(InspectionPerceptionResult).one().id
        root = fixtures.ROOT + '/perception-results/' + result_id + '/alarm'
        headers = self.fixture.headers['admin']
        prepared = self.fixture.client.post(root + '/prepare', headers=headers, json={'clientRequestId': 'uncertain-id'}).json()
        upstream = MagicMock(); upstream.__enter__.return_value = upstream
        upstream.post.side_effect = __import__('requests').Timeout('secret')
        body = {'clientRequestId': 'uncertain-id', 'confirmationToken': prepared['confirmationToken'], 'confirmed': True}
        with patch('app.services.inspection_agent.alarm_write.requests.Session', return_value=upstream), \
                patch('app.services.inspection_agent.alarm_write.business_access_token', return_value='current-user-token'):
            first = self.fixture.client.post(root + '/confirm', headers=headers, json=body)
            retry = self.fixture.client.post(root + '/confirm', headers=headers, json=body)
        self.assertEqual(first.status_code, 502)
        self.assertEqual(retry.status_code, 409)
        upstream.post.assert_called_once()


if __name__ == '__main__': unittest.main()
