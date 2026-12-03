"""LLM owns ellipsis semantics; SQL state and current capabilities own execution."""
import io
import json
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app.services import inspection_llm
from app.services.inspection_agent.intent_recognizer import IntentRecognizer, INTENT_PROMPT
from app.services.inspection_agent.memory.conversations import ConversationRepository
from app.services.inspection_agent.routing import decide_routing, resolve_routing_query, TECHNICAL as PERCEPTION, KNOWLEDGE
from app.services.inspection_agent.task_context import PRIVATE_TASK_STATE
from app.models.inspection import InspectionPerceptionResult, InspectionTurn
from tests.unit.test_inspection_intent import server_context, model_data, reply, NOW
from tests.integration.test_inspection_attachments import image_bytes
import tests.integration.test_inspection_perception as fixtures

STATE = {'version': 1, 'status': 'success', 'tasks': [{'agent_name': PERCEPTION,
    'task_type': 'perception_query', 'status': 'success', 'tools': ['segment_crack_image']}]}
B = {'id': 'b' * 32, 'kind': 'image', 'mime': 'image/png', 'size': 100, 'metadata': {}}


class ContinuationRecognitionTest(unittest.TestCase):
    def recognize(self, message, primary, context, **fields):
        with patch.object(inspection_llm, '_complete', return_value=reply(model_data(primary, **fields))) as model:
            result = IntentRecognizer().recognize(message, context=context, now=NOW)
        return result, json.loads(model.call_args.args[0][0]['content']) if model.call_args else {}

    def context(self, message):
        context = server_context('检测图片 A', message)
        context.attachments = (B,)
        context.task_state = STATE
        return context

    def test_model_understands_continuation_and_receives_only_current_attachment(self):
        for message in ('还有这张', '这个也一样', '下一份也照刚才做'):
            context = self.context(message)
            result, payload = self.recognize(message, 'perception_query', context)
            decision = decide_routing(result, message, resolve_routing_query(context, message, NOW), context.attachments)
            self.assertEqual(decision.agent_names, (PERCEPTION,))
            self.assertTrue(decision.requires_perception)
            self.assertEqual(payload['server_task_state'], STATE)
            self.assertEqual(payload['attachments'], [{'kind': 'image', 'mime': 'image/png', 'size': 100}])
            self.assertNotIn(B['id'], json.dumps(payload))
            self.assertIn('检测图片 A', str(payload['history']))
        self.assertIn('不要求当前消息重复检测或分割关键词', INTENT_PROMPT)

    def test_current_explicit_new_intent_is_never_overridden_by_task_state(self):
        context = self.context('这次只解释原理')
        result, _ = self.recognize(context[-1]['content'], 'knowledge_query', context)
        decision = decide_routing(result, context[-1]['content'], context.query_resolution, context.attachments)
        self.assertEqual(decision.agent_names, (KNOWLEDGE,))
        self.assertFalse(decision.requires_perception)
        # Even a contradictory perception label must not bypass an explicit denial.
        wrong, _ = self.recognize(context[-1]['content'], 'perception_query', context)
        self.assertTrue(decide_routing(wrong, context[-1]['content'], context.query_resolution, (B,)).requires_perception)

    def test_unknown_does_not_inherit_operation_without_semantic_understanding(self):
        for context in (server_context('还有这张'),):
            context.attachments = (B,)
            result, _ = self.recognize('还有这张', 'unknown', context)
            self.assertEqual(result.primary_intent, 'unknown')
            self.assertEqual(decide_routing(result, '还有这张', context.query_resolution, (B,)).mode, 'clarify')
        context = server_context('这份呢'); context.attachments = ({**B, 'kind': 'text', 'mime': 'application/pdf'},)
        result, _ = self.recognize('这份呢', 'unknown', context)
        self.assertEqual(decide_routing(result, '这份呢', context.query_resolution, context.attachments).mode, 'clarify')

    def test_plain_browser_and_stale_context_cannot_supply_task_state_or_attachments(self):
        stale = self.context('上一条不是当前消息')
        for context in ({'history': list(stale), 'task_state': STATE, 'attachments': [B]}, stale):
            _, payload = self.recognize('还有这张', 'unknown', context)
            self.assertEqual(payload['history'], [])
            self.assertEqual(payload['attachments'], [])
            self.assertIsNone(payload['server_task_state'])

    def test_explicit_model_intent_does_not_require_prior_task_state(self):
        context = self.context('还有这张')
        result, _ = self.recognize('还有这张', 'perception_query', context)
        self.assertEqual(result.primary_intent, 'perception_query')
        # Historical identifiers cannot become current tool parameters/entities.
        result, _ = self.recognize('还有这张', 'perception_query', context, entities={'document_id': 'PDF A'})
        self.assertIsNone(result.entities.document_id)
        context.task_state = None
        result, _ = self.recognize('还有这张', 'perception_query', context)
        self.assertEqual(result.primary_intent, 'perception_query')

    def test_unknown_recovery_requires_unique_success_and_matching_file(self):
        context = self.context('还有这张')
        result, _ = self.recognize('还有这张', 'unknown', context)
        self.assertEqual(result.primary_intent, 'perception_query')
        self.assertEqual(result.recognition_source, 'context')
        for state in (None, {**STATE, 'status': 'failed'}, {**STATE, 'tasks': STATE['tasks'] * 2}):
            context.task_state = state
            result, _ = self.recognize('还有这张', 'unknown', context)
            self.assertEqual(result.primary_intent, 'unknown')
        context.task_state = STATE; context.attachments = ({**B, 'kind': 'text'},)
        result, _ = self.recognize('还有这张', 'unknown', context)
        self.assertEqual(result.primary_intent, 'unknown')
        context.attachments = (B,)
        result, _ = self.recognize('还有这张', 'unknown', context)
        self.assertEqual(result.primary_intent, 'perception_query')

    def test_one_model_call_understands_history_without_a_relation_output(self):
        context = self.context('这张呢')
        with patch.object(inspection_llm, '_complete', return_value=reply(model_data('perception_query', confidence=0.4))) as model:
            result = IntentRecognizer().recognize('这张呢', context=context, now=NOW)
        self.assertEqual(result.primary_intent, 'perception_query')
        self.assertEqual(result.recognition_source, 'llm')
        model.assert_called_once()
        schema = model.call_args.kwargs['response_format']['json_schema']['schema']
        self.assertNotIn('context_relation', schema['properties'])
        self.assertNotIn('context_relation', schema.get('required', []))
        self.assertNotIn('context_relation', INTENT_PROMPT)
        payload = json.loads(model.call_args.args[0][0]['content'])
        self.assertTrue(payload['history'])
        self.assertEqual(payload['server_task_state'], STATE)

    def test_upload_alone_and_old_image_id_do_not_trigger_unknown_recovery(self):
        for message in ('处理一下', '你好', '帮我解释Python', '不要检测'):
            context = self.context(message)
            result, payload = self.recognize(message, 'unknown', context)
            self.assertEqual(result.primary_intent, 'general_chat' if message == '你好' else 'unknown')
            if message == '你好':
                self.assertEqual(payload, {})
                self.assertEqual(result.secondary_intents, [])
                self.assertFalse(context.intent_diagnostics['task_inherited'])
        context = self.context('这张呢'); context.previous_image_ids = (B['id'],)
        result, _ = self.recognize('这张呢', 'unknown', context)
        self.assertEqual(result.primary_intent, 'unknown')

    def test_model_failure_can_recover_only_a_trusted_read_only_continuation(self):
        import requests
        for exception in (requests.Timeout(), ValueError('invalid output')):
            context = self.context('这张呢')
            with patch.object(inspection_llm, '_complete', side_effect=exception):
                result = IntentRecognizer().recognize('这张呢', context=context, now=NOW)
            self.assertEqual(result.primary_intent, 'perception_query')
            self.assertTrue(context.intent_diagnostics['task_inherited'])

    def test_only_current_single_available_original_image_can_execute(self):
        context = self.context('还有这张')
        result, _ = self.recognize('还有这张', 'perception_query', context)
        for attachments in ((), (B, {**B, 'id': 'c' * 32}), ({**B, 'available': False},),
                            ({**B, 'metadata': {'derived': True}},), ({**B, 'kind': 'video'},)):
            self.assertEqual(decide_routing(result, '还有这张', context.query_resolution, attachments).mode, 'clarify')


class ContinuationApiTest(unittest.TestCase):
    def setUp(self):
        self.env = fixtures.PerceptionApiTest(); self.env.setUp()
        self.addCleanup(self.env.doCleanups)

    def upload(self, name='next.png', data=None, cid=None):
        result = self.env.fixture.client.post(fixtures.fixtures.ROOT + '/attachments',
            headers={**self.env.fixture.headers['admin'], 'X-File-Name': name, 'Content-Type': 'application/octet-stream'},
            params={'conversationId': cid or self.env.cid}, content=data or image_bytes())
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()['id']

    def follow(self, primary='perception_query', *, confidence=0.94, **kwargs):
        with patch.object(inspection_llm, '_complete', return_value=reply(model_data(primary, confidence=confidence))) as model:
            response, session = self.env.detect(recognizer=IntentRecognizer(), **kwargs)
        return response, session, json.loads(model.call_args.args[0][0]['content']) if model.call_args else {}

    def test_image_a_then_ellipsis_image_b_runs_new_image_and_persists_private_state(self):
        first, _ = self.env.detect()
        self.assertEqual(first.status_code, 200, first.text)
        old = self.env.attachment; self.env.attachment = self.upload()
        response, upstream, payload = self.follow(message='还有这张', client_request_id='second-image')
        self.assertEqual(response.status_code, 200, response.text)
        upstream.post.assert_called_once()
        self.assertEqual(payload['server_task_state'], STATE)
        self.assertEqual(payload['attachments'][0]['kind'], 'image')
        self.assertNotIn(old, json.dumps(payload))
        self.assertNotIn(self.env.attachment, json.dumps(payload))
        with self.env.fixture.sessions() as db:
            results = db.query(InspectionPerceptionResult).all()
            self.assertEqual({r.attachment_id for r in results}, {old, self.env.attachment})
            turn = db.query(InspectionTurn).filter(InspectionTurn.client_request_id == 'second-image').one()
            self.assertEqual(turn.response[PRIVATE_TASK_STATE], STATE)
        # Private state is not exposed by either the normal reply or SQL replay.
        self.assertNotIn(PRIVATE_TASK_STATE, response.text)
        with self.env.fixture.sessions() as db:
            from app.models.inspection import InspectionConversation
            owner = db.query(InspectionConversation).filter_by(id=self.env.cid).one().user_id
            repo = ConversationRepository(db, owner)
            turn = repo.turn(self.env.cid, 'second-image')
            self.assertNotIn(PRIVATE_TASK_STATE, repo.replay(turn, turn.fingerprint))
        replay = self.env.fixture.chat(self.env.cid, user='admin', message='还有这张',
            request_id='second-image', attachmentIds=[self.env.attachment])
        self.assertEqual(replay.json(), {k:v for k,v in response.json().items() if k not in {'debug','diagnostics'}})
        self.assertNotIn(PRIVATE_TASK_STATE, replay.text)

    def test_previous_id_cannot_be_reused_by_model_on_new_upload(self):
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        old = self.env.attachment; self.env.attachment = self.upload()
        response, upstream, _ = self.follow(message='还有这张', client_request_id='forged-old-image', forged_id=old)
        self.assertEqual(response.status_code, 200, response.text)
        upstream.post.assert_called_once()
        with self.env.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionPerceptionResult).count(), 2)
            self.assertEqual({r.attachment_id for r in db.query(InspectionPerceptionResult).all()}, {old,self.env.attachment})

    def test_unknown_clarifies_even_with_previous_success_and_current_image(self):
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        self.env.attachment = self.upload()
        response, upstream, _ = self.follow('unknown', message='处理一下', client_request_id='uncertain')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('意图不明确', response.json()['message'])
        upstream.post.assert_not_called()
        with self.env.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionPerceptionResult).count(), 1)

    def test_explicit_principles_do_not_repeat_segmentation(self):
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        self.env.attachment = self.upload()
        response, upstream, payload = self.follow('knowledge_query', message='这次只解释原理', client_request_id='principles')
        self.assertEqual(response.status_code, 200, response.text)
        upstream.post.assert_not_called()
        self.assertEqual(payload['server_task_state'], STATE)

    def test_task_state_is_conversation_and_owner_scoped_and_survives_redis_loss(self):
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        other = self.env.fixture.create(user='admin')
        with self.env.fixture.sessions() as db:
            # Fixture identity IDs are read from the authenticated conversation.
            from app.models.inspection import InspectionConversation
            owner = db.query(InspectionConversation).filter_by(id=self.env.cid).one().user_id
            repo = ConversationRepository(db, owner)
            self.assertEqual(repo.latest_task_state(self.env.cid), STATE)
            self.assertIsNone(repo.latest_task_state(other))
            with self.assertRaises(HTTPException): ConversationRepository(db, 999999).latest_task_state(self.env.cid)
        self.env.fixture.memory_store.client.flushdb()
        self.env.attachment = self.upload()
        restored, _, restored_payload = self.follow(message='还有这张', client_request_id='after-redis-loss')
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored_payload['server_task_state'], STATE)
        forbidden = self.env.fixture.chat(self.env.cid, user='a', message='还有这张',
            request_id='wrong-owner', attachmentIds=[self.env.attachment])
        self.assertEqual(forbidden.status_code, 404)
        self.env.attachment = self.upload(cid=other)
        self.env.cid = other
        response, upstream, payload = self.follow('unknown', message='还有这张', client_request_id='other-conversation')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(payload['history'], [])
        self.assertIsNone(payload['server_task_state'])
        upstream.post.assert_not_called()

    def test_pre_upgrade_result_recovers_task_from_sql_evidence_only(self):
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        with self.env.fixture.sessions() as db:
            turn = db.query(InspectionTurn).filter_by(client_request_id='perception-id').one()
            turn.response = {k: v for k, v in turn.response.items() if k != PRIVATE_TASK_STATE}
            db.commit()
        self.env.attachment = self.upload()
        response, _, payload = self.follow(message='还有这张', client_request_id='old-history')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(payload['server_task_state'], {**STATE, 'tasks': [{**STATE['tasks'][0], 'agent_name': 'perception_agent'}]})

    def record_clarification(self, request_id='legacy-clarification'):
        from app.models.inspection import InspectionConversation
        with self.env.fixture.sessions() as db:
            owner = db.query(InspectionConversation).filter_by(id=self.env.cid).one().user_id
            repo = ConversationRepository(db, owner)
            turn_id, _ = repo.reserve(self.env.cid, request_id, '还有这张', [self.env.attachment])
            repo.complete(self.env.cid, turn_id, {'message': '意图不明确，需要补充需求。', 'model': 'old-classifier',
                'requestId': request_id, 'conversationId': self.env.cid, 'sources': []},
                task_state={'version': 1, 'status': 'clarification', 'tasks': []})

    def test_three_turns_use_distinct_current_images_and_results(self):
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        originals = [self.env.attachment]
        for index, message in enumerate(('还有这张', '这张呢')):
            self.env.attachment = self.upload(); originals.append(self.env.attachment)
            response, upstream, _ = self.follow('unknown', confidence=0.3,
                message=message, client_request_id='continue-' + str(index))
            self.assertEqual(response.status_code, 200, response.text)
            upstream.post.assert_called_once()
        with self.env.fixture.sessions() as db:
            results = db.query(InspectionPerceptionResult).all()
            self.assertEqual({row.attachment_id for row in results}, set(originals))
            self.assertEqual(len({row.id for row in results}), 3)
            self.assertEqual(len({row.overlay_attachment_id for row in results}), 3)

    def test_clarification_middle_turn_does_not_erase_successful_task(self):
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        self.env.attachment = self.upload(); self.record_clarification()
        unused = self.env.attachment; self.env.attachment = self.upload()
        response, upstream, payload = self.follow('unknown',
            message='这张呢', client_request_id='after-clarification')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(payload['server_task_state'], STATE)
        upstream.post.assert_called_once()
        with self.env.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionPerceptionResult).count(), 2)
            self.assertIsNone(db.query(InspectionPerceptionResult).filter_by(attachment_id=unused).first())

    def test_knowledge_switch_and_segman_failure_are_inheritance_barriers(self):
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        switched, _, _ = self.follow('knowledge_query', message='这次只解释原理', client_request_id='switch-topic')
        self.assertEqual(switched.status_code, 200)
        self.env.attachment = self.upload()
        unknown, upstream, _ = self.follow('unknown', message='这张呢', client_request_id='new-topic')
        self.assertEqual(unknown.status_code, 200)
        upstream.post.assert_not_called()
        failed, _ = self.env.detect(fail=True, client_request_id='segman-failed')
        self.assertEqual(failed.status_code, 502)
        self.env.attachment = self.upload()
        clarified, upstream, _ = self.follow('unknown', message='这张呢', client_request_id='after-failure')
        self.assertEqual(clarified.status_code, 200)
        upstream.post.assert_not_called()

    def test_cancel_is_not_a_clarification_to_skip(self):
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        cancelled, upstream, _ = self.follow('perception_query', message='不要检测', client_request_id='cancel')
        self.assertEqual(cancelled.status_code, 200)
        upstream.post.assert_not_called()
        self.env.attachment = self.upload()
        response, upstream, _ = self.follow('unknown', message='这张呢', client_request_id='after-cancel')
        self.assertEqual(response.status_code, 200)
        upstream.post.assert_not_called()

    def test_recent_history_is_bounded_by_time_and_turn_count(self):
        from datetime import datetime, timedelta
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        with self.env.fixture.sessions() as db:
            row = db.query(InspectionTurn).filter_by(client_request_id='perception-id').one()
            row.created_at = row.completed_at = datetime.utcnow() - timedelta(minutes=31)
            db.commit()
        self.env.attachment = self.upload()
        response, upstream, _ = self.follow('unknown', message='这张呢', client_request_id='expired')
        self.assertEqual(response.status_code, 200); upstream.post.assert_not_called()
        fresh, _ = self.env.detect(client_request_id='fresh-image'); self.assertEqual(fresh.status_code, 200)
        for index in range(6): self.record_clarification('clarification-' + str(index))
        self.env.attachment = self.upload()
        response, upstream, _ = self.follow('unknown', message='这张呢', client_request_id='too-many-turns')
        self.assertEqual(response.status_code, 200); upstream.post.assert_not_called()

    def test_server_diagnostics_are_structured_and_do_not_include_private_inputs(self):
        first, _ = self.env.detect(); self.assertEqual(first.status_code, 200)
        self.env.attachment = self.upload()
        with self.assertLogs('app.services.inspection_agent', level='INFO') as captured:
            response, _, _ = self.follow('unknown', message='这张呢', client_request_id='logged')
        self.assertEqual(response.status_code, 200)
        diagnostic = next(json.loads(line.split('inspection_routing ', 1)[1]) for line in captured.output
                          if 'inspection_routing ' in line)
        self.assertEqual(diagnostic['model_intent'], 'unknown')
        self.assertNotIn('context_relation', diagnostic)
        self.assertTrue(diagnostic['task_inherited'])
        self.assertEqual(diagnostic['inherited_task_type'], 'perception_query')
        self.assertEqual(diagnostic['final_agents'], [PERCEPTION])
        self.assertIsNone(diagnostic['clarification_reason'])
        self.assertNotIn(self.env.attachment, json.dumps(diagnostic))
        self.assertNotIn('这张呢', json.dumps(diagnostic, ensure_ascii=False))

    def test_pdf_a_then_new_pdf_b_continues_document_task(self):
        from pypdf import PdfWriter
        output = io.BytesIO(); writer = PdfWriter(); writer.add_blank_page(100, 100); writer.write(output)
        self.env.attachment = self.upload('a.pdf', output.getvalue())
        first, _, _ = self.follow('document_analysis', message='总结 PDF A', client_request_id='pdf-a')
        self.assertEqual(first.status_code, 200, first.text)
        self.env.attachment = self.upload('b.pdf', output.getvalue())
        second, upstream, payload = self.follow('document_analysis', message='这份也总结一下', client_request_id='pdf-b')
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(payload['server_task_state']['tasks'][0]['task_type'], 'document_analysis')
        self.assertEqual(payload['server_task_state']['tasks'][0]['agent_name'], KNOWLEDGE)
        self.assertEqual(payload['attachments'][0]['mime'], 'application/pdf')
        self.assertNotIn(self.env.attachment, json.dumps(payload))
        upstream.post.assert_not_called()
