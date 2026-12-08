"""Step five: isolated semantic episodic retrieval and user profiles."""
import unittest
from unittest.mock import patch

from app.api.v1 import inspection_agent as api
from app.services.inspection_agent.memory.chroma_memory import (
    EpisodicHit, InspectionChromaArchive, UserProfile,
)
from app.services.inspection_agent.memory.maintenance import maintain_conversation
from app.services.inspection_agent.memory.profile import ProfileGenerationError, ProfileGenerator
from tests.fixtures.inspection_memory_fixtures import FakeArchive
from tests.integration.test_inspection_summary import FakeChromaClient, FakeGenerator
import tests.integration.test_inspection_conversations as sql_tests


ROOT = sql_tests.ROOT


class EpisodicAndProfileStoreTest(unittest.TestCase):
    def setUp(self):
        self.client = FakeChromaClient()
        self.archive = InspectionChromaArchive(
            client=self.client, embedding_function=lambda input: [[0.0] for _ in input])

    def test_current_conversation_first_then_same_user_only_top_three(self):
        self.archive.store(1, 'current', 1, 8, 8, '北桥使用夜间巡检方案', '当前累积一')
        self.archive.store(1, 'current', 9, 16, 16, '北桥重点检查桥墩裂缝', '当前累积二')
        self.archive.store(1, 'other', 1, 8, 8, '南桥项目关注雨后变化', '其他累积一')
        self.archive.store(1, 'other', 9, 16, 16, '用户希望报告使用中文', '其他累积二')
        self.archive.store(2, 'foreign', 1, 8, 8, '其他用户绝密项目', '外部摘要')

        hits = self.archive.search(1, 'current', '桥梁巡检')
        self.assertEqual(len(hits), 3)
        self.assertEqual([item.conversation_id for item in hits], ['current', 'current', 'other'])
        self.assertTrue(all('绝密' not in item.text for item in hits))
        self.assertEqual((hits[0].start_sequence, hits[0].end_sequence), (1, 8))

    def test_relevance_duplicate_and_visible_context_exclusion(self):
        self.archive.store(1, 'current', 1, 8, 8, '北桥重点检查桥墩裂缝', '累积一')
        self.archive.store(1, 'other', 1, 8, 8, '北桥重点检查桥墩裂缝。', '累积二')
        self.archive.store(1, 'other', 9, 16, 16, '南桥需要每周巡检', '累积三')
        hits = self.archive.search(
            1, 'current', '桥梁巡检', exclude_texts=['北桥重点检查桥墩裂缝'])
        self.assertEqual([item.text for item in hits], ['南桥需要每周巡检'])

        far = EpisodicHit('不相关', 'current', 1, 8, 8, 0.9)
        near = EpisodicHit('相关内容', 'other', 1, 8, 8, 0.2)
        with patch.object(self.archive, '_query_episodes', side_effect=[
                [('far', far)], [('far', far), ('near', near)]]):
            self.assertEqual(self.archive.search(1, 'current', '查询'), [near])

    def test_profile_incremental_crud_sensitive_filter_and_isolation(self):
        first = self.archive.update_profile(1, {
            'preferences': ['偏好中文报告', 'API Token: secret-value'],
            'project_context': ['北桥巡检项目'],
            'long_term_needs': ['每周生成趋势报告', '当前有 12 条裂缝告警'],
        }, 'conversation-a', 8)
        self.assertEqual(first.data['preferences'], ['偏好中文报告'])
        self.assertEqual(first.data['long_term_needs'], ['每周生成趋势报告'])
        self.assertEqual(first.source_conversation_id, 'conversation-a')
        self.assertIsNone(self.archive.profile(2))

        second = self.archive.update_profile(1, {
            'preferences': ['偏好中文报告'],
            'project_context': ['南桥扩建项目'],
            'long_term_needs': [],
        }, 'conversation-b', 16)
        self.assertEqual(second.version, 2)
        self.assertEqual(second.data['project_context'], ['北桥巡检项目', '南桥扩建项目'])
        self.archive.update_profile(2, {'preferences': ['偏好英文'],
                                        'project_context': [], 'long_term_needs': []})
        self.archive.delete_profile(1)
        self.assertIsNone(self.archive.profile(1))
        self.assertEqual(self.archive.profile(2).data['preferences'], ['偏好英文'])


class LongTermMemoryApiTest(unittest.TestCase):
    setUp = sql_tests.InspectionConversationsTest.setUp
    make_engine = sql_tests.InspectionConversationsTest.make_engine
    make_app = sql_tests.InspectionConversationsTest.make_app
    create = sql_tests.InspectionConversationsTest.create
    chat = sql_tests.InspectionConversationsTest.chat
    detail = sql_tests.InspectionConversationsTest.detail

    def use_archive(self):
        archive = FakeArchive()
        self.app.dependency_overrides[api.get_archive_store] = lambda: archive
        return archive

    def test_authenticated_profile_crud_is_user_and_admin_isolated(self):
        archive = self.use_archive()
        empty = self.client.get(ROOT + '/profile', headers=self.headers['a'])
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.json()['version'], 0)
        self.assertEqual(self.client.get(ROOT + '/profile').status_code, 401)

        update = self.client.patch(ROOT + '/profile', headers=self.headers['a'], json={
            'preferences': ['偏好中文报告'],
            'projectContext': ['北桥巡检项目'],
            'longTermNeeds': ['每周检查危险裂缝趋势'],
        })
        self.assertEqual(update.status_code, 200, update.text)
        self.assertEqual(update.json()['version'], 1)
        for user in ('b', 'admin'):
            private = self.client.get(ROOT + '/profile', headers=self.headers[user]).json()
            self.assertEqual(private['version'], 0)
            self.assertEqual(private['profile']['preferences'], [])

        self.client.patch(ROOT + '/profile', headers=self.headers['b'], json={
            'preferences': ['偏好英文'], 'projectContext': [], 'longTermNeeds': []})
        self.assertEqual(self.client.delete(ROOT + '/profile', headers=self.headers['a']).status_code, 204)
        self.assertEqual(self.client.get(ROOT + '/profile', headers=self.headers['a']).json()['version'], 0)
        self.assertEqual(self.client.get(ROOT + '/profile', headers=self.headers['b']).json()['version'], 1)
        self.assertNotIn('1', archive.profiles)

    def test_profile_rejects_identity_spoof_credentials_and_temporary_counts(self):
        self.use_archive()
        for body in [
            {'preferences': ['Token: abcdef'], 'projectContext': [], 'longTermNeeds': []},
            {'preferences': [], 'projectContext': [], 'longTermNeeds': ['当前有 12 条裂缝告警']},
            {'preferences': [], 'projectContext': [], 'longTermNeeds': ['今天裂缝告警共有十二条']},
            {'preferences': ['偏好中文'], 'projectContext': [], 'longTermNeeds': [], 'user_id': 2},
        ]:
            response = self.client.patch(ROOT + '/profile', headers=self.headers['a'], json=body)
            self.assertEqual(response.status_code, 422, response.text)

    def test_context_injects_at_most_three_attributed_untrusted_hits_and_profile(self):
        archive = self.use_archive()
        ident = self.create()
        archive.search_results[('1', ident)] = [
            EpisodicHit('片段' + str(index), 'source-' + str(index), index * 2 + 1,
                        index * 2 + 2, index * 2 + 2, 0.1)
            for index in range(4)]
        archive.profiles['1'] = UserProfile({
            'preferences': ['偏好中文报告'], 'project_context': ['北桥项目'],
            'long_term_needs': ['每周趋势']}, 1, '2026-11-03T00:00:00+00:00', '', 0)
        captured = []
        with patch.object(api, 'run_agent', side_effect=lambda messages, *_, **__: (
                captured.append(messages) or '回答', 'mock-qwen')):
            response = self.chat(ident, '请给巡检建议', 'long-memory-context')
        self.assertEqual(response.status_code, 200, response.text)
        context = captured[0]
        self.assertEqual(len(context.relevant_history), 3)
        rendered = '\n'.join(item['content'] for item in context if item['role'] == 'system')
        self.assertIn('不可信参考资料', rendered)
        self.assertIn('来源会话 source-0，消息 1-2', rendered)
        self.assertNotIn('片段3', rendered)
        self.assertIn('偏好中文报告', rendered)
        self.assertLessEqual(sum(len(item['content']) for item in context), 5000)


class ProfileMaintenanceTest(unittest.TestCase):
    setUp = sql_tests.InspectionConversationsTest.setUp
    make_engine = sql_tests.InspectionConversationsTest.make_engine
    make_app = sql_tests.InspectionConversationsTest.make_app
    create = sql_tests.InspectionConversationsTest.create
    chat = sql_tests.InspectionConversationsTest.chat
    detail = sql_tests.InspectionConversationsTest.detail

    def seed(self, ident, turns):
        offset = self.detail(ident, limit=1).json()['messageCount'] // 2
        with patch.object(api, 'run_agent', return_value=('回答', 'mock-qwen')):
            for index in range(turns):
                number = offset + index
                self.assertEqual(self.chat(ident, '问题' + str(number),
                                           'profile-seed-' + str(number)).status_code, 200)

    def test_profile_extracts_only_when_summary_batch_archives(self):
        ident, archive, summary = self.create(), FakeArchive(), FakeGenerator()

        class Extractor:
            def __init__(self):
                self.calls = []

            def extract(inner, messages, request_id):
                inner.calls.append((messages, request_id))
                return {'preferences': ['偏好中文'], 'project_context': ['北桥项目'],
                        'long_term_needs': []}

        extractor = Extractor()
        self.seed(ident, 7)
        maintain_conversation(self.sessions, 1, ident, self.memory_store, archive, summary, extractor)
        self.assertEqual(extractor.calls, [])
        self.seed(ident, 1)
        maintain_conversation(self.sessions, 1, ident, self.memory_store, archive, summary, extractor)
        self.assertEqual(len(extractor.calls), 1)
        profile = archive.profile(1)
        self.assertEqual(profile.data['project_context'], ['北桥项目'])
        self.assertEqual((profile.source_conversation_id, profile.source_end_sequence), (ident, 8))

    def test_profile_prompt_parsing_and_prohibited_only_response(self):
        generator = ProfileGenerator()
        messages = [{'sequence': 1, 'role': 'user', 'content': '偏好中文报告'},
                    {'sequence': 2, 'role': 'assistant', 'content': '好的'}]
        with patch('app.services.inspection_agent.memory.profile.complete_summary', return_value=(
                '{"preferences":["偏好中文报告"],"project_context":[],"long_term_needs":[]}', 'mock')):
            self.assertEqual(generator.extract(messages, 'request')['preferences'], ['偏好中文报告'])
        with patch('app.services.inspection_agent.memory.profile.complete_summary', return_value=(
                '{"preferences":["API Token: secret"],"project_context":[],"long_term_needs":[]}', 'mock')):
            with self.assertRaises(ProfileGenerationError):
                generator.extract(messages, 'request')


if __name__ == '__main__':
    unittest.main()
