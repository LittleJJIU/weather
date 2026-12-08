"""Real isolated Chroma writes + SQL revision fence + Redis tool cache."""
import unittest
from unittest.mock import patch
import fakeredis

from app.services.inspection_agent import tool_runtime
from app.services.inspection_agent.rag import InspectionKnowledgeRetriever, RetrievalConfig, KnowledgeBaseUnavailable
from app.services.inspection_agent.tool_registry import KNOWLEDGE_TOOL
from app.services.inspection_agent.tools import knowledge
from app.services.inspection_agent.tool_cache import CACHE_NAMESPACE
import tests.integration.test_inspection_rag_knowledge_base as fixtures


class KnowledgeInvalidationTest(unittest.TestCase):
    make_client = fixtures.KnowledgeBaseTest.make_client
    make_kb = fixtures.KnowledgeBaseTest.make_kb
    write_document = fixtures.KnowledgeBaseTest.write_document
    tearDown = fixtures.KnowledgeBaseTest.tearDown

    def setUp(self):
        fixtures.KnowledgeBaseTest.setUp(self)
        self.client = fakeredis.FakeRedis(decode_responses=True)
        self.runtime = tool_runtime.ToolRuntime(self.client, self.revisions, config_version=lambda: 'integration-v1')
        self.addCleanup(self.runtime.close)
        retriever = InspectionKnowledgeRetriever(self.kb, RetrievalConfig(candidate_k=5, rewrite_enabled=False, rerank_enabled=False))
        self.addCleanup(retriever.close)
        retriever_patch = patch.object(knowledge, 'get_knowledge_retriever', return_value=retriever)
        retriever_patch.start(); self.addCleanup(retriever_patch.stop)
        self.path = self.write_document('cache.md', 'same-version', '旧资料需要人工复核。' * 20, 'cache-doc')
        self.kb.import_file(self.path)
        self.search_spy = patch.object(self.kb, 'search_batch', wraps=self.kb.search_batch)
        self.search = self.search_spy.start(); self.addCleanup(self.search_spy.stop)

    def execute(self):
        return self.runtime.execute(KNOWLEDGE_TOOL, None, {'query': '裂缝资料', 'top_k': 3})

    def replace_content(self):
        self.write_document('cache.md', 'same-version', '新资料需要专业人员确认。' * 20, 'cache-doc')

    def test_same_version_content_update_rebuild_and_delete_invalidate_immediately(self):
        self.assertTrue(self.execute().result['found']); self.assertTrue(self.execute().cached)
        self.assertEqual(self.search.call_count, 1)
        old_revision = self.revisions.snapshot()[0]
        self.replace_content(); self.assertEqual(self.kb.import_file(self.path).action, 'updated')
        self.assertNotEqual(old_revision, self.revisions.snapshot()[0])
        updated = self.execute()
        self.assertFalse(updated.cached)
        self.assertIn('新资料', updated.result['chunks'][0]['content'])
        self.assertTrue(self.execute().cached)
        self.kb.import_file(self.path, force=True)
        self.assertFalse(self.execute().cached)
        self.kb.delete_document('cache-doc')
        deleted = self.execute()
        self.assertFalse(deleted.cached); self.assertFalse(deleted.result['found'])
        self.assertEqual(self.search.call_count, 4)
        self.assertFalse(self.execute().cached); self.assertEqual(self.search.call_count, 5)

    def test_metadata_only_update_changes_returned_sources(self):
        self.execute()
        self.path.write_text(self.path.read_text().replace('title: 测试裂缝文档', 'title: 更新后的标题'))
        self.assertEqual(self.kb.import_file(self.path).action, 'updated')
        result = self.execute()
        self.assertFalse(result.cached); self.assertEqual(result.result['chunks'][0]['title'], '更新后的标题')

    def test_partial_index_failure_and_confirmed_rollback_publish_restored_content(self):
        self.execute(); before = self.revisions.snapshot()[0]
        self.replace_content(); self.kb._collection = fixtures.FailOnceCollection(self.kb._collection)
        with self.assertRaises(KnowledgeBaseUnavailable): self.kb.import_file(self.path)
        self.assertFalse(self.revisions.snapshot()[1]); self.assertNotEqual(before, self.revisions.snapshot()[0])
        result = self.execute()
        self.assertFalse(result.cached); self.assertIn('旧资料', result.result['chunks'][0]['content'])

    def test_rollback_failure_blocks_old_cache_and_new_writers(self):
        self.execute(); self.replace_content()
        self.kb._collection = fixtures.FailOnceCollection(self.kb._collection)
        with patch.object(self.kb, '_restore', side_effect=RuntimeError('restore failed')):
            with self.assertRaises(KnowledgeBaseUnavailable): self.kb.import_file(self.path)
        self.assertTrue(self.revisions.snapshot()[1])
        self.assertEqual(self.execute().result['code'], 'knowledge_updating')
        self.assertEqual(self.search.call_count, 1)
        with self.assertRaises(KnowledgeBaseUnavailable): self.kb.import_file(self.path, force=True)

    def test_publish_failure_keeps_cache_disabled_even_after_successful_index_update(self):
        self.execute(); self.replace_content()
        with patch.object(self.revisions, '_publish', side_effect=RuntimeError('publish failed')):
            with self.assertRaises(KnowledgeBaseUnavailable): self.kb.import_file(self.path)
        self.assertTrue(self.revisions.snapshot()[1])
        self.assertIn('新资料', self.kb.get_chunks('cache-doc')[0]['content'])
        self.assertEqual(self.execute().result['code'], 'knowledge_updating')
        self.assertEqual(self.search.call_count, 1)

    def test_revision_begin_failure_does_not_write_index(self):
        self.execute(); self.replace_content()
        with patch.object(self.revisions, '_begin', side_effect=RuntimeError('db failed')), \
                patch.object(type(self.kb._collection), 'upsert') as write:
            with self.assertRaises(KnowledgeBaseUnavailable): self.kb.import_file(self.path)
            write.assert_not_called()
        self.assertTrue(self.execute().cached)
        self.assertIn('旧资料', self.kb.get_chunks('cache-doc')[0]['content'])
