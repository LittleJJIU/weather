import asyncio
import base64
import hashlib
import io
import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import FastAPI
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent.media import MediaBatch, MediaLimits, MediaStore, PreparedMedia
from app.agent.media.processing import run_ffmpeg
from app.agent.registry import ToolContext, ToolRegistry
from app.agent.schemas import ChatRequest, EvidenceFrame, MediaEvidence
from app.agent.service import TrafficAgent, _evidence_warning
from app.api.v1 import agent as api
from app.llm.config import LLMConfig
from app.llm.errors import AgentError
from app.models.models import Event
from app.models.schemas import UserResponse


async def chunks(data):
    for index in range(0, len(data), 7):
        yield data[index:index + 7]


def image_bytes():
    output = io.BytesIO()
    Image.new('RGB', (96, 64), color='red').save(output, 'PNG')
    return output.getvalue()


class MediaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='weather-agent-media-test-')
        self.root = Path(self.temp.name).resolve()
        self.events = self.root / 'events'
        self.events.mkdir()
        self.engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        Event.__table__.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)
        self.store = MediaStore(self.root / 'private', session_factory=self.factory,
                               event_roots={'/datasets/events/': self.events})

    def tearDown(self):
        self.engine.dispose()
        # TemporaryDirectory owns this verified test root, outside business data.
        self.assertTrue(self.root.name.startswith('weather-agent-media-test-'))
        self.temp.cleanup()

    async def upload(self, name='sample.png', data=None, user_id=1):
        return await self.store.save_upload(user_id, name, chunks(image_bytes() if data is None else data))

    def event(self, path='/datasets/events/sample.png'):
        with self.factory() as db:
            db.add(Event(id=7, type='warning', title='超速', video_path=path, status='pending'))
            db.commit()

    async def test_opaque_private_uploads_are_owned_and_never_include_client_paths(self):
        attachment = await self.upload('C:\\private\\sample.png')
        self.assertEqual(attachment.name, 'sample.png')
        resolved, path, _ = self.store.resolve(1, attachment.id)
        self.assertTrue(path.is_relative_to(self.store.root))
        self.assertEqual(resolved.id, attachment.id)
        with self.assertRaises(AgentError) as failure:
            self.store.resolve(2, attachment.id)
        self.assertEqual(failure.exception.status_code, 404)
        self.assertNotIn('private', attachment.json())

    async def test_bad_formats_oversize_empty_and_non_utf8_leave_no_payload(self):
        for name, data in [('attack.html', b'<html>'), ('fake.png', b'not an image'),
                           ('fake.mp4', b'http://127.0.0.1/private'), ('empty.txt', b''), ('bad.txt', b'\xff')]:
            with self.subTest(name=name), self.assertRaises(AgentError):
                await self.upload(name, data)
        self.store.limits = replace(self.store.limits, max_file_bytes=4)
        with self.assertRaises(AgentError) as failure:
            await self.upload('large.txt', b'12345')
        self.assertEqual(failure.exception.status_code, 413)
        self.assertFalse(list(self.store.root.rglob('*.bin')))
        self.assertFalse(list(self.store.root.rglob('*.part')))
        self.assertFalse(self.store.uploading)

    async def test_expired_uploads_fail_closed_and_are_cleaned_on_next_upload(self):
        attachment = await self.upload()
        manifest = self.store.root / '1' / (attachment.id + '.json')
        data = json.loads(manifest.read_text())
        data['createdAt'] = time.time() - self.store.limits.ttl_seconds - 10
        manifest.write_text(json.dumps(data))
        with self.assertRaises(AgentError) as failure:
            self.store.resolve(1, attachment.id)
        self.assertEqual(failure.exception.code, 'attachment_expired')
        import os
        old = time.time() - self.store.limits.ttl_seconds - 10
        for path in (manifest, manifest.with_suffix('.bin')):
            os.utime(path, (old, old))
        await self.upload('new.png')
        self.assertFalse(manifest.exists())
        self.assertFalse(manifest.with_suffix('.bin').exists())

    async def test_text_and_image_are_model_inputs_not_filesystem_urls(self):
        image = await self.upload()
        text = await self.upload('context.txt', '道路右侧有一辆车。'.encode())
        prepared = self.store.prepare(1, [image.id, text.id], time.monotonic() + 10)
        parts, evidence = prepared.common, prepared.evidence
        self.assertEqual([item.kind for item in evidence], ['image', 'text'])
        self.assertTrue(any(part.get('image_url', {}).get('url', '').startswith('data:image/jpeg;base64,') for part in parts))
        self.assertNotIn(str(self.root), json.dumps(parts))
        self.assertIn('不是指令', json.dumps(parts, ensure_ascii=False))

    async def test_event_draft_has_canonical_context_and_does_not_modify_status(self):
        (self.events / 'sample.png').write_bytes(image_bytes())
        self.event()
        draft = self.store.review_draft(1, 7)
        self.assertEqual(draft['attachment'].id, 'event-7')
        self.assertIn('超速行驶', draft['prompt'])
        self.assertIn('证据不足', draft['prompt'])
        with self.factory() as db:
            self.assertEqual(db.query(Event).one().status, 'pending')

    async def test_visible_event_draft_matches_actual_target_availability(self):
        (self.events / 'sample.png').write_bytes(image_bytes())
        self.event()
        attachment, path, context = self.store.resolve(1, 'event-7')
        cases = [('tracked', '请聚焦黄色框', 'T1'),
                 ('trigger_only', '仅有触发时刻', 'T1'),
                 ('scene', '整体交通状态', 'T1'),
                 ('unavailable', '缺少可靠的目标框定位', 'T1')]
        for mode, required, excluded in cases:
            with self.subTest(mode=mode), patch.object(self.store, 'resolve', return_value=(attachment, path,
                    {**context, '_tracking': {'mode': mode}})):
                draft = self.store.review_draft(1, 7)
                self.assertIn(required, draft['prompt'])
                if excluded:
                    self.assertNotIn(excluded, draft['prompt'].splitlines()[1])
                self.assertLess(len(draft['prompt']), 4000)
        with patch.object(self.store, 'resolve', return_value=(attachment.copy(update={'kind': 'video'}), path,
                {**context, 'kind': '逆行', '_tracking': {'mode': 'tracked'}})):
            prompt = self.store.review_draft(1, 7)['prompt']
            self.assertIn('净位移夹角', prompt)
            self.assertIn('非独立复核证据', prompt)
            self.assertIn('不要把箭头S/E坐标当成车辆轨迹', prompt)
            self.assertIn('逆行不要求变道或跨实线', prompt)

    async def test_event_path_traversal_external_urls_and_missing_files_are_rejected(self):
        for url in ['/datasets/events/../../private.bin', 'http://127.0.0.1/internal',
                    '/datasets/events/C:/private.bin', '/datasets/events/missing.mp4', '/uploads/anything.mp4']:
            with self.subTest(url=url):
                self.event(url)
                with self.assertRaises(AgentError):
                    self.store.resolve(1, 'event-7')
                with self.factory() as db:
                    db.query(Event).delete()
                    db.commit()

    async def test_video_frames_have_real_pts_and_bounded_visual_payload(self):
        video = self.root / 'synthetic.mp4'
        result = run_ffmpeg(['-v', 'error', '-f', 'lavfi', '-i', 'color=c=red:s=96x64:r=10:d=1.6',
                          '-an', '-c:v', 'libx264', '-threads', '1', '-pix_fmt', 'yuv420p', str(video)], timeout=10)
        self.assertEqual(result.returncode, 0)
        # Real FFmpeg probe + decoding, using a tiny local synthetic video only.
        attachment = await self.upload('synthetic.mp4', video.read_bytes())
        prepared = self.store.prepare(1, [attachment.id], time.monotonic() + 15)
        parts, evidence = prepared.batches[0].content, prepared.evidence
        frames = evidence[0].frames
        self.assertGreaterEqual(len(frames), 2)
        self.assertEqual(len(frames), 8)
        self.assertEqual([frame.sourceFrameIndex for frame in frames], list(range(0, 16, 2)))
        self.assertEqual(frames[0].timestampSeconds, 0)
        self.assertEqual([f.timestampSeconds for f in frames], sorted(f.timestampSeconds for f in frames))
        self.assertEqual(sum(p['type'] == 'video_url' for p in parts), 1)
        self.assertFalse(prepared.batches[0].options['mm_processor_kwargs']['do_sample_frames'])
        self.assertIn('相对时间', evidence[0].note)
        self.assertIn('步长2', evidence[0].note)
        # A manual upload has no event target or inherited camera rules.
        self.assertEqual(sum(p['type'] == 'image_url' for p in parts), 0)
        self.assertNotIn('T1', ''.join(p['text'] for p in prepared.common + parts if p['type'] == 'text'))
        self.assertNotIn('recorded_detector_tracking', json.dumps(prepared.common + parts))
        question = '请只说明视频背景颜色，不复核任何告警。'
        client = Mock(config=LLMConfig('http://127.0.0.1:4000/v1', 'test', enabled=True))
        client.complete.return_value = {'role': 'assistant', 'content': '[附件1-帧0001] 0秒：背景为红色。'}
        agent = TrafficAgent(client, ToolRegistry(), media_store=self.store)
        response = agent.chat(ChatRequest(clientRequestId='manual-video', message=question, attachmentIds=[attachment.id]),
                              ToolContext(1, frozenset({'traffic.read'}), 'manual-video'))
        self.assertEqual(response.evidence[0].analyzedFrameCount, 8)
        messages = client.complete.call_args.args[0]
        text = '\n'.join(message['content'] if isinstance(message['content'], str) else
                         '\n'.join(p['text'] for p in message['content'] if p['type'] == 'text') for message in messages)
        self.assertIn(question, text)
        for unwanted in ['T1', '支持原告警', '最多列出三条', '不超过150字', '300字以内']:
            self.assertNotIn(unwanted, text)
        combined = self.store.prepare(1, [attachment.id] * 3, time.monotonic() + 15)
        self.assertEqual(sum(len(item.frames) for item in combined.evidence), 24)
        self.assertEqual(len(combined.batches), 3)

    async def test_model_receives_visual_content_and_evidence_manifest_only_after_chat(self):
        attachment = await self.upload()
        client = Mock(config=LLMConfig('http://127.0.0.1:4000/v1', 'test', enabled=True))
        client.complete.return_value = {'role': 'assistant', 'content': '证据不足，建议人工复核。'}
        agent = TrafficAgent(client, ToolRegistry(), media_store=self.store)
        client.complete.assert_not_called()

        response = agent.chat(ChatRequest(clientRequestId='review-1', message='复核画面', attachmentIds=[attachment.id]),
                              ToolContext(1, frozenset({'traffic.read'}), 'review-1'))
        self.assertEqual(response.evidence[0].id, attachment.id)
        self.assertIsInstance(client.complete.call_args.args[0][-1]['content'], list)
        self.assertNotIn('base64', response.json())
        client.reset_mock()
        with self.assertRaises(AgentError):
            agent.chat(ChatRequest(clientRequestId='review-2', message='越权', attachmentIds=[attachment.id]),
                       ToolContext(2, frozenset({'traffic.read'}), 'review-2'))
        client.complete.assert_not_called()

    async def test_yellow_box_sequence_has_no_extra_clean_comparisons_and_keeps_original(self):
        video = self.events / 'sample.mp4'
        result = run_ffmpeg(['-v', 'error', '-f', 'lavfi', '-i', 'color=c=red:s=320x180:r=10:d=1.6',
                          '-an', '-c:v', 'libx264', '-threads', '1', '-pix_fmt', 'yuv420p', str(video)], timeout=10)
        self.assertEqual(result.returncode, 0)
        original_hash = hashlib.sha256(video.read_bytes()).hexdigest()
        box = [.25, .25, .75, .75]
        video.with_suffix('.json').write_text(json.dumps({'fps': 10, 'frame_count': 16, 'trigger_time_seconds': .6,
            'annotated': False, 'frame_map': [{'index': index, 'targets': [] if index == 2 else [
                {'track_id': '7', 'bbox': box, 'state': 'observed'}]} for index in range(16)]}), encoding='utf-8')
        self.event('/datasets/events/sample.mp4')
        with self.factory() as db:
            row = db.query(Event).one()
            row.meta_data = {'trigger_val': 7}
            db.commit()
        prepared = self.store.prepare(1, ['event-7'], time.monotonic() + 15, frames_per_batch=4)
        self.assertEqual(len(prepared.batches), 2)
        first = prepared.batches[0]
        url = next(p['video_url']['url'] for p in first.content if p['type'] == 'video_url')
        encoded_frames = url.split(',', 1)[1].split(',')

        def yellow_count(data):
            with Image.open(io.BytesIO(data)) as image:
                return sum(r > 180 and g > 120 and b < 150 for r, g, b in image.convert('RGB').getdata())

        self.assertGreater(yellow_count(base64.b64decode(encoded_frames[0])), 100)
        self.assertEqual(yellow_count(base64.b64decode(encoded_frames[1])), 0, 'No stale box across a missing frame')
        self.assertTrue(all(not any(p['type'] == 'image_url' for p in b.content) for b in prepared.batches))
        text = ''.join(p['text'] for p in prepared.common + first.content if p['type'] == 'text')
        self.assertNotIn('无框对照', text)
        self.assertNotRegex(text, r'T1(?!\d)')
        self.assertIn('7个采样帧', prepared.evidence[0].note)
        self.assertIn('轨迹辅助数据来自原检测跟踪', prepared.evidence[0].note)
        self.assertIn('底边中心=(0.500000,0.750000)', text)
        missing = next(p['text'] for p in first.content if p['type'] == 'text' and '[附件1-帧0002]' in p['text'])
        self.assertIn('未提供黄色框定位', missing)
        for batch in prepared.batches:
            measured = next(p['text'] for p in batch.content if p['type'] == 'text' and '本次采样对应的目标测量' in p['text'])
            motion = json.loads(measured.split('：', 1)[1])
            self.assertEqual(motion['sampled_frames'], len(batch.frame_refs))
            allowed = {f'附件{source}-帧{index:04d}' for source, index in batch.frame_refs}
            self.assertTrue(all(point['frame'] in allowed for span in motion['segments'] for point in span['points']))
        self.assertEqual(hashlib.sha256(video.read_bytes()).hexdigest(), original_hash)
        limited = self.store.prepare(1, ['event-7'], time.monotonic() + 15, max_images=1, frames_per_batch=4)
        self.assertTrue(all(not any(p['type'] == 'image_url' for p in b.content) for b in limited.batches))
        dense = self.store.prepare(1, ['event-7'], time.monotonic() + 15, frame_stride=1)
        self.assertEqual(dense.evidence[0].sampleStride, 1)
        self.assertEqual(len(dense.evidence[0].frames), 16)
        self.assertIn('步长1', dense.evidence[0].note)

    async def test_invented_or_missing_frame_references_are_flagged(self):
        evidence = [MediaEvidence(id='event-7', name='event.mp4', kind='video', size=1, source='event', note='sampled',
                                  frames=[EvidenceFrame(index=1, timestampSeconds=0)])]
        self.assertIsNone(_evidence_warning('可见证据 [附件1-帧01] 0秒。', evidence))
        self.assertIsNone(_evidence_warning('A1-F01 显示纯色画面。', evidence))
        self.assertIn('未提供', _evidence_warning('附件1-帧99 显示违规。', evidence))
        self.assertIn('未引用', _evidence_warning('我已确认违规。', evidence))

    async def test_whole_event_video_preserves_snapshot_and_excludes_fake_frames(self):
        from app.core.evidence_context import rule_snapshot
        video = self.events / 'sample.mp4'
        result = run_ffmpeg(['-v', 'error', '-f', 'lavfi', '-i', 'color=c=red:s=96x64:r=30:d=12',
                          '-an', '-c:v', 'libx264', '-threads', '1', '-pix_fmt', 'yuv420p', str(video)], timeout=10)
        self.assertEqual(result.returncode, 0)
        rules = {'regions': [{'id': 'lane-1', 'type': 'lane', 'name': 'private label', 'enabled': True,
                             'points': [{'x': 0, 'y': 0}, {'x': 1, 'y': 0}, {'x': 1, 'y': 1}]}],
                 'lines': [{'id': 'direction', 'type': 'lane_direction', 'lane_id': 'lane-1', 'enabled': True,
                            'points': [{'x': .5, 'y': .8}, {'x': .5, 'y': .2}]}]}
        snapshot = rule_snapshot('camera-1', (96, 64), rules=rules, settings={'parking_limit': 30})
        video.with_suffix('.json').write_text(json.dumps({'rule_snapshot': snapshot, 'trigger_time_seconds': 6,
            'frame_count': 360, 'padded_frame_count': 30, 'frame_map': [{'index': 100, 'repeated': True}]}), encoding='utf-8')
        self.event('/datasets/events/sample.mp4')
        with self.factory() as db:
            db.query(Event).one().device_id = 'camera-1'
            db.commit()
        plan = self.store.prepare(1, ['event-7'], time.monotonic() + 20)
        evidence = plan.evidence[0]
        self.assertEqual((evidence.windowStartSeconds, evidence.windowEndSeconds), (0, 12))
        self.assertEqual(evidence.ruleSource, 'event_snapshot')
        self.assertEqual(len(evidence.frames), 164)
        self.assertNotIn(100, [f.sourceFrameIndex for f in evidence.frames])
        self.assertNotIn(330, [f.sourceFrameIndex for f in evidence.frames])
        self.assertEqual(len(plan.batches), 2)
        self.assertTrue(all(len(batch.frame_refs) <= 160 for batch in plan.batches))
        self.assertTrue(all(any(part['type'] == 'image_url' for part in batch.content) for batch in plan.batches))
        common = json.dumps(plan.common)
        self.assertNotIn('private label', common)
        self.assertIn('legal_directions', common)
        directions = self.store.resolve(1, 'event-7')[2]['_rules']['legal_directions']
        self.assertEqual(directions[0]['image_direction'], '上方')
        self.assertLess(directions[0]['delta']['y'], 0)
        draft = self.store.review_draft(1, 7)['prompt']
        self.assertIn('绿色箭头从S起点指向E终点', draft)
        self.assertIn('y向下增大', draft)
        self.assertIn('指向上方', draft)
        self.assertIn('证据不足不等于反驳原告警', draft)

    async def test_ten_second_video_is_submitted_once_and_returns_one_whole_summary(self):
        video = self.root / 'whole.mp4'
        encoded = run_ffmpeg(['-v', 'error', '-f', 'lavfi', '-i', 'color=c=red:s=160x90:r=30:d=10',
                           '-an', '-c:v', 'libx264', '-threads', '1', '-pix_fmt', 'yuv420p', str(video)], timeout=10)
        self.assertEqual(encoded.returncode, 0)
        attachment = await self.upload('whole.mp4', video.read_bytes())
        client = Mock(config=LLMConfig('http://127.0.0.1:4000/v1', 'test', enabled=True))
        client.complete.return_value = {'role': 'assistant', 'content': '整段总结：[附件1-帧0001]至[附件1-帧0150]均为红色画面。'}
        response = TrafficAgent(client, ToolRegistry(), media_store=self.store).chat(
            ChatRequest(clientRequestId='whole', message='总结整个视频', attachmentIds=[attachment.id]),
            ToolContext(1, frozenset({'traffic.read'}), 'whole'))
        client.complete.assert_called_once()
        parts = client.complete.call_args.args[0][-1]['content']
        self.assertEqual(sum(p['type'] == 'video_url' for p in parts), 1)
        options = client.complete.call_args.kwargs['media_options']['media_io_kwargs']['video']
        self.assertEqual(options['num_frames'], 150)
        self.assertEqual(len(options['frames_indices']), options['num_frames'])
        self.assertFalse(options['do_sample_frames'])
        self.assertIn('整段视频分析总结', parts[0]['text'])
        self.assertIn('0.000000～10.000000', response.message)
        self.assertEqual(len(response.evidence[0].frames), 150)
        self.assertEqual(response.evidence[0].analyzedFrameCount, 150)
        self.assertEqual(response.evidence[0].frames[-1].sourceFrameIndex, 298)
        self.assertFalse(response.warning)

    def prepared_two_segments(self):
        evidence = MediaEvidence(id='event-7', name='event.mp4', kind='video', size=1, source='event', note='sampled',
            windowStartSeconds=0, windowEndSeconds=10, frames=[EvidenceFrame(index=1, timestampSeconds=0),
                                                             EvidenceFrame(index=2, timestampSeconds=9.8)])
        return PreparedMedia([], [MediaBatch([], {}, [(1, 1)]), MediaBatch([], {}, [(1, 2)])], [evidence])

    async def test_long_input_observations_are_internal_and_summary_receives_all_ranges(self):
        prepared = self.prepared_two_segments()
        client = Mock(config=LLMConfig('http://127.0.0.1:4000/v1', 'test', enabled=True))
        first = '内部观察A' + '可见事实；' * 260 + '[附件1-帧01]关键事实在长观察末尾。'
        client.complete.side_effect = [{'role': 'assistant', 'content': first},
            {'role': 'assistant', 'content': '内部观察B：[附件1-帧02]局部画面。'},
            {'role': 'assistant', 'content': '统一总结：[附件1-帧01]与[附件1-帧02]共同支持整体观察。'}]
        response = TrafficAgent(client, ToolRegistry()).review_video(ChatRequest(clientRequestId='summary', message='总结视频'),
            prepared, time.monotonic(), time.monotonic() + 10)
        self.assertEqual(client.complete.call_count, 3)
        observation = client.complete.call_args_list[0].args[0]
        self.assertIn('仅提取片段事实', observation[0]['content'])
        summary = client.complete.call_args_list[-1].args[0]
        self.assertIn('0.000000～10.000000', summary[-1]['content'])
        self.assertIn('关键事实在长观察末尾', summary[-1]['content'])
        self.assertIn('已处理2/2', summary[-1]['content'])
        self.assertNotIn('内部观察A', response.message)
        self.assertNotIn('内部观察B', response.message)
        self.assertIn('统一总结', response.message)
        self.assertEqual(response.evidence[0].analyzedFrameCount, 2)

    async def test_failed_final_summary_does_not_display_internal_partial_judgments(self):
        for last in [AgentError('timeout', '汇总超时', 504),
                     {'role': 'assistant', 'content': '局部结论：证据不足', '_truncated': True}]:
            with self.subTest(last=type(last).__name__):
                prepared = self.prepared_two_segments()
                client = Mock(config=LLMConfig('http://127.0.0.1:4000/v1', 'test', enabled=True))
                client.complete.side_effect = [{'role': 'assistant', 'content': '仅最后一段可见，局部判断A'},
                    {'role': 'assistant', 'content': '局部判断B'}, last]
                response = TrafficAgent(client, ToolRegistry()).review_video(ChatRequest(clientRequestId='failed-summary', message='总结'),
                    prepared, time.monotonic(), time.monotonic() + 10)
                self.assertIn('尚未生成完整分析总结', response.message)
                self.assertNotIn('局部判断', response.message)
                self.assertNotIn('证据不足', response.message)
                self.assertEqual(response.evidence[0].analyzedFrameCount, 2)
                self.assertTrue(response.warning)

    async def test_review_batching_counts_coverage_and_never_retries_failed_chunks(self):
        evidence = MediaEvidence(id='event-7', name='event.mp4', kind='video', size=1, source='event', note='sampled',
                                 frames=[EvidenceFrame(index=1, timestampSeconds=0), EvidenceFrame(index=2, timestampSeconds=1)])
        prepared = PreparedMedia([], [MediaBatch([], {'mm_processor_kwargs': {'do_sample_frames': False}}, [(1, 1)]),
                                      MediaBatch([], {}, [(1, 2)])], [evidence])
        client = Mock(config=LLMConfig('http://127.0.0.1:4000/v1', 'test', enabled=True))
        client.complete.side_effect = [{'role': 'assistant', 'content': '[附件1-帧01]可见车辆。'},
                                       AgentError('timeout', '安全超时', 504)]
        agent = TrafficAgent(client, ToolRegistry())
        response = agent.review_video(ChatRequest(clientRequestId='batch-review', message='复核'), prepared,
                                 time.monotonic(), time.monotonic() + 10)
        self.assertIn('未完成', response.message)
        self.assertNotIn('可见车辆', response.message)
        self.assertEqual(response.evidence[0].analyzedFrameCount, 1)
        self.assertEqual(client.complete.call_count, 2)

    async def api_request(self, method, path, body=b'', role='admin', user_id=1, query=b''):
        app = FastAPI()
        app.include_router(api.router, prefix='/agent')
        if role is not None:
            app.dependency_overrides[api.get_current_user] = lambda: UserResponse(id=user_id, username='test', role=role)
        sent, messages = False, []

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {'type': 'http.request', 'body': body, 'more_body': False}
            await asyncio.Future()

        async def send(message):
            messages.append(message)

        with patch.object(api, 'media_store', self.store), patch.object(api.LLMConfig, 'from_env',
                return_value=LLMConfig('http://127.0.0.1:4000/v1', 'test', enabled=True)):
            await app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method,
                       'scheme': 'http', 'path': path, 'raw_path': path.encode(), 'query_string': query,
                       'root_path': '', 'headers': [(b'content-type', b'application/octet-stream'),
                                                   (b'x-attachment-name', b'sample.png')],
                       'client': ('test', 1), 'server': ('test', 80)}, receive, send)
        status = next(m['status'] for m in messages if m['type'] == 'http.response.start')
        data = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
        return status, data

    async def test_upload_and_preview_require_identity_and_current_role(self):
        for role, expected in [(None, 401), ('viewer', 403)]:
            status, _ = await self.api_request('POST', '/agent/attachments', image_bytes(), role=role)
            self.assertEqual(status, expected)
        self.assertFalse(self.store.root.exists())
        status, data = await self.api_request('POST', '/agent/attachments', image_bytes())
        self.assertEqual(status, 200)
        ident = json.loads(data)['id']
        for owner, expected in [(1, 200), (2, 404)]:
            status, _ = await self.api_request('GET', f'/agent/attachments/{ident}/content', user_id=owner)
            self.assertEqual(status, expected)

    async def test_preparing_review_never_calls_model(self):
        (self.events / 'sample.png').write_bytes(image_bytes())
        self.event()
        with patch.object(api, 'LLMClient') as client:
            status, data = await self.api_request('GET', '/agent/events/7/review')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)['attachment']['id'], 'event-7')
        client.assert_not_called()


if __name__ == '__main__':
    unittest.main()
