"""Step four: background compression, checkpoint recovery and archive safety."""
import json
import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

from app.api.v1 import inspection_agent as api
from app.services import inspection_llm as llm
from app.services.inspection_agent.memory.chroma_memory import (
    ArchiveUnavailable, CHECKPOINT_COLLECTION, EPISODIC_COLLECTION,
    InspectionChromaArchive, archive_id,
)
from app.services.inspection_agent.memory.conversations import ConversationRepository
from app.services.inspection_agent.memory.maintenance import maintain_conversation
from app.services.inspection_agent.memory import maintenance as maintenance_module
from app.services.inspection_agent.memory import InspectionMemoryManager, memory_keys
from app.services.inspection_agent.memory.summary import SummaryGenerationError
from tests.fixtures.inspection_memory_fixtures import FakeArchive
import tests.integration.test_inspection_conversations as sql_tests


class FakeGenerator:
    def __init__(self):
        self.increment_calls = []
        self.merge_calls = []
        self.fail = False

    def incremental(self, messages, request_id):
        if self.fail:
            raise SummaryGenerationError()
        self.increment_calls.append((messages, request_id))
        return f"增量摘要{messages[0]['sequence']}-{messages[-1]['sequence']}"

    def merge(self, previous, incremental, request_id):
        self.merge_calls.append((previous, incremental, request_id))
        return (previous + '；' if previous else '') + incremental


class SummaryMaintenanceTest(unittest.TestCase):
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
                response = self.chat(ident, '问题' + str(number), 'seed-' + str(number))
                self.assertEqual(response.status_code, 200, response.text)

    def maintain(self, ident, archive, generator):
        maintain_conversation(self.sessions, 1, ident, self.memory_store, archive, generator)

    def test_trigger_archives_old_half_and_keeps_four_recent_turns(self):
        ident, archive, generator = self.create(), FakeArchive(), FakeGenerator()
        self.seed(ident, 8)  # 16 messages is the first reachable count >= 15.
        self.maintain(ident, archive, generator)
        checkpoint = archive.latest_checkpoint(1, ident)
        self.assertEqual((checkpoint.version, checkpoint.end_sequence), (8, 8))
        self.assertEqual(generator.increment_calls[0][0][0]['sequence'], 1)
        self.assertEqual(generator.increment_calls[0][0][-1]['sequence'], 8)
        keys = memory_keys(1, ident)
        state = json.loads(self.memory_store.client.get(keys['state']))
        self.assertEqual(state['summary'], {'version': 8, 'covered_sequence': 8})
        self.assertEqual(self.memory_store.client.get(keys['summary']), '增量摘要1-8')
        cached = [json.loads(item)['sequence'] for item in self.memory_store.client.lrange(keys['messages'], 0, -1)]
        self.assertEqual(cached, list(range(16, 8, -1)))
        self.assertEqual(self.detail(ident, limit=100).json()['messageCount'], 16)
        self.assertEqual(len(self.detail(ident, limit=100).json()['messages']), 16)

    def test_chat_commit_schedules_post_response_maintenance(self):
        ident, archive, generator = self.create(), FakeArchive(), FakeGenerator()
        self.app.dependency_overrides[api.get_archive_store] = lambda: archive
        with patch.object(maintenance_module, 'SummaryGenerator', return_value=generator), \
                patch.object(maintenance_module.ProfileGenerator, 'extract', return_value={
                    'preferences': [], 'project_context': [], 'long_term_needs': []}), \
                patch.object(maintenance_module.ProfileGenerator, 'reconcile', return_value=[]):
            self.seed(ident, 8)
        self.assertEqual(archive.latest_checkpoint(1, ident).end_sequence, 8)
        self.assertEqual(len(generator.increment_calls), 1)

    def test_next_threshold_merges_summary_and_versions_by_covered_sequence(self):
        ident, archive, generator = self.create(), FakeArchive(), FakeGenerator()
        self.seed(ident, 8)
        self.maintain(ident, archive, generator)
        self.seed(ident, 4)
        self.maintain(ident, archive, generator)
        checkpoint = archive.latest_checkpoint(1, ident)
        self.assertEqual(checkpoint.version, 16)
        self.assertEqual(checkpoint.summary, '增量摘要1-8；增量摘要9-16')
        self.assertEqual(generator.merge_calls[-1][0], '增量摘要1-8')
        self.assertEqual(len(archive.episodes), 2)

    def test_concurrent_new_turn_survives_compression_and_duplicate_task_is_coalesced(self):
        ident, archive = self.create(), FakeArchive()
        self.seed(ident, 8)
        started, finish = threading.Event(), threading.Event()

        class BlockingGenerator(FakeGenerator):
            def incremental(inner_self, messages, request_id):
                started.set()
                if not finish.wait(5):
                    raise RuntimeError('test release timeout')
                return super().incremental(messages, request_id)

        generator = BlockingGenerator()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.maintain, ident, archive, generator)
            self.assertTrue(started.wait(3))
            duplicate = pool.submit(self.maintain, ident, archive, generator)
            duplicate.result(timeout=3)
            with patch.object(api, 'run_agent', return_value=('并发新回答', 'mock')):
                self.assertEqual(self.chat(ident, '并发新问题', 'concurrent-new').status_code, 200)
            finish.set()
            first.result(timeout=5)
        self.assertEqual(len(generator.increment_calls), 1)
        keys = memory_keys(1, ident)
        cached = [json.loads(item)['sequence'] for item in self.memory_store.client.lrange(keys['messages'], 0, -1)]
        self.assertEqual(cached, list(range(18, 8, -1)))
        self.assertEqual(self.detail(ident, limit=100).json()['messageCount'], 18)

    def test_missing_checkpoint_is_rebuilt_in_bounded_batches_from_mysql(self):
        ident, archive, generator = self.create(), FakeArchive(), FakeGenerator()
        self.seed(ident, 12)  # Chroma was absent while original SQL grew.
        self.maintain(ident, archive, generator)
        checkpoint = archive.latest_checkpoint(1, ident)
        self.assertEqual(checkpoint.end_sequence, 16)
        self.assertEqual([call[0][0]['sequence'] for call in generator.increment_calls], [1, 9])
        self.assertEqual(self.detail(ident, limit=100).json()['messageCount'], 24)

    def test_archive_or_summary_failure_never_trims_or_changes_mysql(self):
        for failure in ('archive', 'summary'):
            with self.subTest(failure=failure):
                ident, archive, generator = self.create(), FakeArchive(), FakeGenerator()
                self.seed(ident, 8)
                archive.fail_store = failure == 'archive'
                generator.fail = failure == 'summary'
                self.maintain(ident, archive, generator)
                keys = memory_keys(1, ident)
                state = json.loads(self.memory_store.client.get(keys['state']))
                self.assertEqual(state['summary'], {'version': 0, 'covered_sequence': 0})
                self.assertEqual(self.memory_store.client.llen(keys['messages']), 16)
                self.assertEqual(self.detail(ident, limit=100).json()['messageCount'], 16)

    def test_expired_redis_summary_recovers_exact_checkpoint_and_tail(self):
        ident, archive, generator = self.create(), FakeArchive(), FakeGenerator()
        self.seed(ident, 8)
        self.maintain(ident, archive, generator)
        keys = memory_keys(1, ident)
        self.memory_store.client.delete(*[key for name, key in keys.items() if name != 'lock'])
        with self.sessions() as db:
            manager = InspectionMemoryManager(ConversationRepository(db, 1), self.memory_store, archive)
            with manager.session(1, ident):
                context = manager.get_context(1, ident, '继续讨论')
        self.assertIn('增量摘要1-8', context[0]['content'])
        self.assertEqual([item['content'] for item in context[1:-1:2]],
                         ['问题4', '问题5', '问题6', '问题7'])
        state = json.loads(self.memory_store.client.get(keys['state']))
        self.assertEqual(state['summary']['covered_sequence'], 8)

    def test_delete_removes_only_owner_archive_and_tombstone_blocks_recovery(self):
        ident, other, archive, generator = self.create(), self.create(user='b'), FakeArchive(), FakeGenerator()
        self.seed(ident, 8)
        archive.store(2, other, 1, 8, 8, '用户B片段', '用户B摘要')
        self.maintain(ident, archive, generator)
        self.app.dependency_overrides[api.get_archive_store] = lambda: archive
        response = self.client.delete(sql_tests.ROOT + '/conversations/' + ident, headers=self.headers['a'])
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.headers['X-Inspection-Archive'], 'deleted')
        self.assertIsNone(archive.latest_checkpoint(1, ident))
        self.assertIsNotNone(archive.latest_checkpoint(2, other))
        with patch.object(api, 'run_agent') as model:
            self.assertEqual(self.chat(ident).status_code, 404)
            model.assert_not_called()


class FakeCollection:
    def __init__(self):
        self.rows = {}

    @staticmethod
    def matches(metadata, where):
        clauses = where.get('$and', [where])
        return all(metadata.get(field) == condition['$eq'] for clause in clauses
                   for field, condition in clause.items())

    def upsert(self, ids, documents, metadatas):
        for ident, document, metadata in zip(ids, documents, metadatas):
            self.rows[ident] = (document, metadata)

    def get(self, ids=None, where=None, include=None):
        rows = [(ident, *value) for ident, value in self.rows.items()
                if (ids is None or ident in ids) and (where is None or self.matches(value[1], where))]
        return {'ids': [row[0] for row in rows], 'documents': [row[1] for row in rows],
                'metadatas': [row[2] for row in rows]}

    def count(self):
        return len(self.rows)

    def query(self, query_texts, n_results, where, include=None):
        rows = [(ident, *value) for ident, value in self.rows.items() if self.matches(value[1], where)]
        rows = rows[:n_results]
        return {'ids': [[row[0] for row in rows]], 'documents': [[row[1] for row in rows]],
                'metadatas': [[row[2] for row in rows]],
                'distances': [[0.1 for _ in rows]]}

    def delete(self, where=None, ids=None):
        self.rows = {ident: value for ident, value in self.rows.items()
                     if not ((ids is not None and ident in ids)
                             or (where is not None and self.matches(value[1], where)))}


class FakeChromaClient:
    def __init__(self):
        self.collections = {}

    def get_or_create_collection(self, name, **_):
        return self.collections.setdefault(name, FakeCollection())


class ChromaArchiveContractTest(unittest.TestCase):
    def test_deterministic_ids_exact_checkpoint_old_version_and_user_isolation(self):
        client = FakeChromaClient()
        archive = InspectionChromaArchive(client=client, embedding_function=lambda input: [[0.0] for _ in input])
        self.assertEqual(archive_id('episode', 1, 'c', 1, 8, 8), archive_id('episode', 1, 'c', 1, 8, 8))
        self.assertTrue(archive.store(1, 'c', 1, 8, 8, '片段A', '摘要A', '2026-11-02T00:00:00+00:00'))
        self.assertTrue(archive.store(1, 'c', 9, 16, 16, '片段B', '摘要B', '2026-11-02T00:01:00+00:00'))
        self.assertTrue(archive.store(2, 'c', 1, 8, 8, '用户B片段', '用户B摘要'))
        self.assertEqual(archive.latest_checkpoint(1, 'c').summary, '摘要B')
        self.assertEqual(archive.checkpoint(1, 'c', 8, 8).summary, '摘要A')
        self.assertFalse(archive.store(1, 'c', 1, 8, 8, '旧片段', '旧摘要'))
        archive.delete_conversation(1, 'c')
        self.assertIsNone(archive.latest_checkpoint(1, 'c'))
        self.assertEqual(archive.latest_checkpoint(2, 'c').summary, '用户B摘要')
        self.assertEqual(len(client.collections[EPISODIC_COLLECTION].rows), 1)
        self.assertEqual(len(client.collections[CHECKPOINT_COLLECTION].rows), 1)


class SummaryModelContractTest(unittest.TestCase):
    def test_summary_uses_separate_prompt_without_tools(self):
        session = MagicMock()
        session.__enter__.return_value = session
        session.post.return_value.status_code = 200
        session.post.return_value.json.return_value = {
            'choices': [{'message': {'content': '忠实摘要'}}]}
        with patch.dict(os.environ, {'INSPECTION_LLM_API_KEY': 'test-key'}), \
                patch.object(llm.requests, 'Session', return_value=session):
            content, _ = llm.complete_summary(
                [{'role': 'user', 'content': '原始记录'}], 'summary-test', '独立摘要系统提示')
        payload = session.post.call_args.kwargs['json']
        self.assertEqual(content, '忠实摘要')
        self.assertEqual(payload['messages'][0], {'role': 'system', 'content': '独立摘要系统提示'})
        self.assertNotIn('tools', payload)
        self.assertNotIn('tool_choice', payload)
        self.assertEqual(payload['temperature'], 0.1)


if __name__ == '__main__':
    unittest.main()
