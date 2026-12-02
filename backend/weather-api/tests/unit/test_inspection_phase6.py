"""Offline phase-six contracts: profile revision barriers and token trimming."""
import copy
import json
import tempfile
import threading
import multiprocessing
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from app.services.inspection_agent.memory.chroma_memory import (
    InspectionChromaArchive, PROFILE_COLLECTION, ProfileVersionConflict)
from app.services.inspection_agent.memory.profile import ProfileGenerator
from app.services.inspection_agent.token_budget import (
    TokenBudgetManager, TokenBudgetError, MemoryMessage)
from app.services.inspection_agent.memory.config import TokenBudgetSettings
from tests.integration.test_inspection_summary import FakeChromaClient
from tests.integration.test_inspection_summary import FakeGenerator
import tests.integration.test_inspection_summary as summary_tests
from tests.fixtures.inspection_memory_fixtures import FakeArchive


class ByteTokenizer:
    """Deterministic injected test tokenizer; production always uses Qwen."""
    def encode(self, text, **_):
        return list(text.encode('utf-8'))

    def decode(self, ids, **_):
        return bytes(ids).decode('utf-8', errors='ignore')

    def apply_chat_template(self, messages, tools=None, **_):
        return self.encode(json.dumps({'messages': messages, 'tools': tools}, ensure_ascii=False))


class ProfileRevisionTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix='phase6-profiles-')
        self.addCleanup(self.folder.cleanup)
        self.archive = InspectionChromaArchive(
            client=FakeChromaClient(), embedding_function=lambda input: [[0.0] for _ in input])
        self.archive.profile_lock_path = Path(self.folder.name)

    def add(self, category='project_context', content='负责北桥巡检项目', user=1):
        return self.archive.update_profile(user, {category: [content]})

    def op(self, action, current=None, category='project_context', content='', status='active'):
        return {'action': action, 'target_id': current.entries[0]['id'] if current else '',
                'category': category, 'content': content, 'status': status}

    def test_duplicate_and_keep_do_not_accumulate_and_unmentioned_survives(self):
        current = self.add()
        same = self.add()
        self.assertEqual(same.version, current.version)
        updated = self.archive.reconcile_profile(1, [self.op('KEEP', current)], 'c', 1, 8,
                                                   expected_version=current.version)
        self.assertEqual(updated.data['project_context'], ['负责北桥巡检项目'])
        replay = self.archive.reconcile_profile(1, [self.op('ADD', content='其他内容')], 'c', 1, 8)
        self.assertEqual(updated, replay)

    def test_explicit_project_update_and_cancel_preserve_history_and_other_items(self):
        current = self.add()
        current = self.add('preferences', '偏好中文回答')
        target = next(entry for entry in current.entries if entry['category'] == 'project_context')
        updated = self.archive.reconcile_profile(1, [{
            'action': 'UPDATE', 'target_id': target['id'], 'category': 'project_context',
            'content': '目前负责隧道裂缝巡检'}], 'c', 1, 8, expected_version=current.version)
        self.assertEqual(updated.data['project_context'], ['目前负责隧道裂缝巡检'])
        self.assertEqual(updated.data['preferences'], ['偏好中文回答'])
        old = next(entry for entry in updated.entries if entry['id'] == target['id'])
        self.assertEqual(old['status'], 'superseded')
        self.assertTrue(old['superseded_by'])
        current = self.add('long_term_needs', '每周生成巡检趋势报告')
        target = next(entry for entry in current.entries if entry['category'] == 'long_term_needs')
        canceled = self.archive.reconcile_profile(1, [{
            'action': 'SUPERSEDE', 'target_id': target['id']}], 'c', 9, 16,
            expected_version=current.version)
        self.assertEqual(canceled.data['long_term_needs'], [])
        self.assertEqual(canceled.data['preferences'], ['偏好中文回答'])

    def test_uncertain_information_does_not_replace_known_fact(self):
        current = self.add()
        uncertain = self.archive.reconcile_profile(1, [self.op(
            'ADD', category='project_context', content='可能参与南桥巡检', status='uncertain')],
            'c', 1, 8, expected_version=current.version)
        self.assertEqual(uncertain.data['project_context'], ['负责北桥巡检项目'])
        self.assertIn('uncertain', [entry['status'] for entry in uncertain.entries])

    def test_manual_patch_wins_over_late_automatic_and_delete_cannot_revive(self):
        current = self.add()
        started, finish = threading.Event(), threading.Event()

        def late_task():
            expected = self.archive.profile_state(1).version
            started.set()
            self.assertTrue(finish.wait(5))
            return self.archive.reconcile_profile(1, [self.op('ADD', content='旧任务内容')],
                                                  'c', 1, 8, expected_version=expected)

        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(late_task)
            self.assertTrue(started.wait(3))
            manual = self.add('preferences', '手动偏好中文')
            finish.set()
            with self.assertRaises(ProfileVersionConflict):
                pending.result(timeout=5)
        self.assertEqual(self.archive.profile(1).version, manual.version)
        self.archive.delete_profile(1)
        with self.assertRaises(ProfileVersionConflict):
            self.archive.reconcile_profile(1, [self.op('ADD', content='迟到任务')], 'c', 1, 8,
                                           expected_version=manual.version)
        self.archive.reconcile_profile(1, [self.op('ADD', content='删除后任务')], 'c', 1, 8)
        self.assertIsNone(self.archive.profile(1))
        self.assertTrue(self.archive.profile_state(1).deleted)

    def test_old_source_time_and_foreign_user_cannot_change_profile(self):
        current = self.add()
        self.archive.reconcile_profile(1, [self.op('ADD', content='旧摘要')], 'old', 1, 8,
                                       expected_version=current.version,
                                       source_event_at='2000-01-01T00:00:00+00:00')
        self.assertEqual(self.archive.profile(1).data, current.data)
        self.add(content='用户二项目', user=2)
        self.archive.delete_profile(1)
        self.assertEqual(self.archive.profile(2).data['project_context'], ['用户二项目'])

    def test_v1_arrays_remain_readable_and_upgrade_on_write(self):
        metadata = {'kind': 'profile', 'user_id': '1', 'version': 7,
                    'updated_at': '2026-01-01T00:00:00+00:00',
                    'source_conversation_id': 'legacy', 'source_end_sequence': 8}
        self.archive._collection(PROFILE_COLLECTION).upsert(
            ids=[self.archive._profile_id(1)], documents=[json.dumps({
                'preferences': ['偏好中文'], 'project_context': [], 'long_term_needs': []})],
            metadatas=[metadata])
        before = self.archive.profile(1)
        self.assertEqual(before.version, 7)
        self.assertEqual(before.entries[0]['source_conversation_id'], 'legacy')
        after = self.add(content='新项目')
        self.assertEqual(after.version, 8)
        self.assertEqual(after.data['preferences'], ['偏好中文'])

    def test_semantic_equivalent_model_keep_and_grounded_cancellation(self):
        current = self.add(content='正在开发机器狗巡检系统')
        ident = current.entries[0]['id']
        messages = [{'role': 'user', 'content': '目前仍然在开发机器狗巡检平台。', 'sequence': 1}]
        answer = json.dumps({'operations': [{'action': 'KEEP', 'target_id': ident}]})
        with patch('app.services.inspection_agent.memory.profile.complete_summary', return_value=(answer, 'mock')):
            operations = ProfileGenerator().reconcile(current, {}, messages, 'r')
        after = self.archive.reconcile_profile(1, operations, 'c', 1, 8)
        self.assertEqual(len(after.data['project_context']), 1)
        # Destructive model guesses without an exact explicit user quote fail closed.
        answer = json.dumps({'operations': [{'action': 'SUPERSEDE', 'target_id': ident,
                                              'explicit': True, 'evidence': '结束了'}]})
        with patch('app.services.inspection_agent.memory.profile.complete_summary', return_value=(answer, 'mock')):
            self.assertEqual(ProfileGenerator().reconcile(after, {}, messages, 'r'), [])

    def test_file_lock_serializes_independent_processes(self):
        ctx = multiprocessing.get_context('fork')
        entered = ctx.Event()

        def child():
            with self.archive.profile_guard(1):
                entered.set()

        with self.archive.profile_guard(1):
            process = ctx.Process(target=child)
            process.start()
            self.assertFalse(entered.wait(0.15))
        self.assertTrue(entered.wait(3))
        process.join(3)
        self.assertEqual(process.exitcode, 0)


class ProfileFailureContainmentTest(unittest.TestCase):
    setUp = summary_tests.SummaryMaintenanceTest.setUp
    make_engine = summary_tests.SummaryMaintenanceTest.make_engine
    make_app = summary_tests.SummaryMaintenanceTest.make_app
    create = summary_tests.SummaryMaintenanceTest.create
    chat = summary_tests.SummaryMaintenanceTest.chat
    detail = summary_tests.SummaryMaintenanceTest.detail
    seed = summary_tests.SummaryMaintenanceTest.seed

    def test_profile_failure_preserves_completed_chat_summary_and_sql(self):
        from app.services.inspection_agent.memory.maintenance import maintain_conversation
        from app.services.inspection_agent.memory.profile import ProfileGenerationError
        ident, archive = self.create(), FakeArchive()
        self.seed(ident, 8)
        with patch.object(ProfileGenerator, 'extract', side_effect=ProfileGenerationError()):
            maintain_conversation(self.sessions, 1, ident, self.memory_store, archive,
                                  FakeGenerator(), ProfileGenerator())
        self.assertEqual(archive.latest_checkpoint(1, ident).end_sequence, 8)
        self.assertEqual(self.detail(ident, limit=100).json()['messageCount'], 16)
        self.assertIsNone(archive.profile(1))


class TokenBudgetTest(unittest.TestCase):
    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        self.tool_runtime = install_runtime(self)
        self.manager = TokenBudgetManager(ByteTokenizer(), TokenBudgetSettings(
            model_window=4096, output_reserve=512, safety_margin=256, minimum_output=512))
        self.system = '固定系统指令'

    def fit(self, messages, tools=None):
        return self.manager.fit(messages, self.system, tools)

    def test_small_context_unchanged_and_tools_counted(self):
        messages = [MemoryMessage('system', '历史资料', 'history'), {'role': 'user', 'content': '你好'}]
        result = self.fit(messages)
        self.assertEqual(list(result), messages)
        self.assertEqual(result.report.trimmed_items, 0)
        tools = [{'type': 'function', 'function': {'name': 'query', 'description': '只读查询'}}]
        with_tools = self.fit(messages, tools)
        self.assertGreater(with_tools.report.input_tokens, result.report.input_tokens)
        self.assertGreater(with_tools.report.system_tools_tokens, result.report.system_tools_tokens)

    def test_lower_relevance_history_dropped_first_and_profile_first(self):
        messages = [MemoryMessage('system', '无关画像' * 100, 'profile', 1.0),
                    MemoryMessage('system', '强相关' * 80, 'history', 0.1),
                    MemoryMessage('system', '低相关' * 400, 'history', 0.6),
                    {'role': 'user', 'content': '当前问题'}]
        before = copy.deepcopy(messages)
        result = self.fit(messages)
        self.assertEqual(messages, before)
        self.assertFalse(any('无关画像' in item['content'] for item in result))
        self.assertTrue(any('强相关' in item['content'] for item in result))
        self.assertFalse(any('低相关' in item['content'] for item in result))

    def test_summary_shortens_and_recent_pairs_trim_without_current_question(self):
        messages = [MemoryMessage('system', '原始事实。' * 500, 'summary')]
        for index in range(4):
            messages.extend([MemoryMessage('user', f'旧问题{index}' * 40, 'recent'),
                             MemoryMessage('assistant', f'旧回答{index}' * 40, 'recent')])
        messages.append({'role': 'system', 'content': '已确认条件 days=3,type=DANGER'})
        messages.append({'role': 'user', 'content': '那最近三天危险的呢'})
        result = self.fit(messages)
        self.assertEqual(result[-1], messages[-1])
        self.assertIn(messages[-2], result)
        self.assertIn('[摘要已精简]', result[0]['content'])
        self.assertEqual(sum(item['role'] == 'user' for item in result) - 1,
                         sum(item['role'] == 'assistant' for item in result))
        self.assertLessEqual(result.report.input_tokens + result.output_tokens + 256, 4096)

    def test_second_and_third_round_compact_json_and_preserve_links_and_total(self):
        call = {'role': 'assistant', 'content': None, 'tool_calls': [{
            'id': 'call-1', 'type': 'function', 'function': {'name': 'get_recent_alarms', 'arguments': '{}'}}]}
        payload = {'success': True, 'source': 'live-api', 'total': 100, 'type': 'DANGER',
                   'start_time': '2026-11-01', 'end_time': '2026-11-03',
                   'returned_count': 20, 'records': [{'id': i, 'location_desc': '位置' * 200} for i in range(20)]}
        messages = [{'role': 'user', 'content': '查询危险告警'}, call,
                    {'role': 'tool', 'tool_call_id': 'call-1', 'content': json.dumps(payload, ensure_ascii=False)}]
        second = self.fit(messages)
        compact = json.loads(second[-1]['content'])
        self.assertEqual(compact['total'], 100)
        self.assertEqual(compact['source'], 'live-api')
        self.assertEqual(compact['type'], 'DANGER')
        self.assertLess(len(compact['records']), 20)
        third = self.fit([*second, {'role': 'assistant', 'content': '正在查询'},
                          {'role': 'system', 'content': '根据已有实时结果回答'}])
        self.manager.validate_tool_links(third)
        self.assertLessEqual(third.report.input_tokens + third.output_tokens + 128, 4096)

    def test_protected_minimum_overflow_and_orphan_tool_are_explicit(self):
        with self.assertRaises(TokenBudgetError):
            self.fit([{'role': 'user', 'content': '不能截断当前问题' * 1000}])
        with self.assertRaises(TokenBudgetError):
            self.fit([{'role': 'tool', 'tool_call_id': 'orphan', 'content': '{}'}])

    def test_logs_only_aggregate_numbers_and_protects_resolution(self):
        from app.services.inspection_agent.query_context import resolve_query_context
        from app.services.inspection_agent.time_ranges import now_shanghai
        resolution = resolve_query_context([{'role': 'user', 'content': '最近三天危险裂缝告警'}], now_shanghai())
        before = asdict(resolution)
        with self.assertLogs('uvicorn.error.inspection_budget', level='INFO') as captured:
            result = self.fit([MemoryMessage('system', '私有画像' * 500, 'profile'),
                               {'role': 'user', 'content': resolution.effective_query}])
        self.assertEqual(before, asdict(resolution))
        self.assertNotIn('私有画像', '\n'.join(captured.output))
        self.assertIn('window=4096', captured.output[0])
        self.assertEqual(result[-1]['content'], resolution.effective_query)

    def test_orchestrator_recounts_each_of_three_calls_with_tool_results(self):
        from types import SimpleNamespace
        from dataclasses import replace
        from app.services.inspection_agent import orchestrator
        import tests.integration.test_inspection_agent_tools as fixtures
        manager = TokenBudgetManager(ByteTokenizer(), TokenBudgetSettings())
        payload = {'success': True, 'source': 'synthetic-live', 'total': 123, 'type': None,
                   'start_time': '2026-11-01', 'end_time': '2026-11-03',
                   'returned_count': 20, 'records': [{'id': i, 'location_desc': '位置' * 200} for i in range(20)]}
        tools = {name: replace(spec, handler=lambda *_: payload)
                 for name, spec in orchestrator.TOOLS.items()}
        captured = []
        replies = [fixtures.call('{}'), fixtures.final('正在查询裂缝告警'), fixtures.final('查询总数为123')]

        def model(messages, *_args, **_kwargs):
            captured.append(copy.deepcopy(messages))
            return replies[len(captured) - 1], 'mock-qwen'

        # ByteTokenizer counts UTF-8 bytes, not real Qwen tokens. Keep this
        # trimming/recount test independent of production prompt wording/size.
        with patch.object(orchestrator, 'TokenBudgetManager', return_value=manager), \
                patch.object(orchestrator, 'SYSTEM_PROMPT', '测试系统：按工具结果回答，RAG 可选。'), \
                patch.object(orchestrator, 'TOOLS', tools), \
                patch.object(orchestrator, 'complete_turn', side_effect=model):
            answer, _ = orchestrator.run_legacy_agent([{'role': 'user', 'content': '裂缝告警'}],
                                               'three-budget', SimpleNamespace(role='user'), 'test-token')
        self.assertEqual(answer, '查询总数为123')
        self.assertEqual(len(captured), 3)
        for messages in captured:
            self.assertLessEqual(messages.report.input_tokens + messages.output_tokens, 8192)
            manager.validate_tool_links(messages)
        self.assertEqual(json.loads(next(item['content'] for item in captured[2]
                                        if item['role'] == 'tool'))['total'], 123)


if __name__ == '__main__':
    unittest.main()
