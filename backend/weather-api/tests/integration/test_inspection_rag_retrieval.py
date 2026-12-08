import json
import os
from unittest.mock import patch
import time
import unittest

from app.services.inspection_agent.rag import (
    InspectionKnowledgeRetriever,
    QueryValidationError,
    RetrievalConfig,
    RetrievalUnavailable,
)
from app.services.inspection_agent.rag.knowledge_base import KnowledgeBaseUnavailable


def row(chunk_id, distance, section=None):
    return {
        "chunk_id": chunk_id,
        "document_id": "fixture-document",
        "title": "合成检索测试资料（非官方文档）",
        "doc_type": "sop",
        "source": "synthetic-test-fixture.md",
        "section": section or chunk_id,
        "page": None,
        "content": "测试内容 " + chunk_id,
        "document_version": "fixture-1",
        "knowledge_status": "experimental",
        "approval_status": "待审核测试资料",
        "distance": distance,
        "score": 1 - distance,
    }


class FakeKnowledgeBase:
    collection_name = "inspection_knowledge"

    def __init__(self):
        self.calls = []
        self.batch_calls = []
        self.fail = False
        self.fail_batch = False
        self.delay = 0

    def _rows(self, query):
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise KnowledgeBaseUnavailable()
        if query == "empty":
            return []
        if query == "补充查询1":
            return [row("c", 0.05), row("a", 0.3)]
        if query == "补充查询2":
            return [row("b", 0.1)]
        return [row("a", 0.2), row("b", 0.4), row("c", 0.6)]

    def search(self, query, top_k):
        self.calls.append((query, top_k))
        return self._rows(query)

    def search_batch(self, queries, top_k):
        self.batch_calls.append((tuple(queries), top_k))
        if self.fail_batch:
            raise KnowledgeBaseUnavailable()
        return [self._rows(query) for query in queries]


class FakeQwen:
    def __init__(self, rewrite='["补充查询1", "补充查询2"]', rerank="[1, 0, 2]"):
        self.rewrite = rewrite
        self.rerank = rerank
        self.calls = []

    def complete(self, prompt, system_prompt, request_id):
        self.calls.append((prompt, system_prompt, request_id))
        return self.rewrite if "改写为" in prompt else self.rerank


class RetrievalTest(unittest.TestCase):
    def make(self, **overrides):
        values = dict(top_k=3, candidate_k=10, timeout_seconds=1,
                      query_max_chars=100, rewrite_count=2,
                      rewrite_concurrency=2, rerank_summary_chars=100,
                      rewrite_enabled=False, rerank_enabled=False)
        values.update(overrides)
        kb, client = FakeKnowledgeBase(), FakeQwen()
        return InspectionKnowledgeRetriever(kb, RetrievalConfig(**values), client), kb, client

    def test_vector_only_result_contract_and_cosine_score(self):
        retriever, kb, _ = self.make()
        try:
            results = retriever.search("巡检流程")
        finally:
            retriever.close()
        self.assertEqual([item["chunk_id"] for item in results], ["a", "b", "c"])
        self.assertEqual(kb.batch_calls, [(("巡检流程",), 10)])
        self.assertEqual(kb.calls, [])
        required = {"chunk_id", "document_id", "title", "section", "page", "content",
                    "vector_score", "vector_distance", "rank", "source", "document_version",
                    "knowledge_status", "approval_status"}
        self.assertTrue(all(required.issubset(item) for item in results))
        self.assertEqual(results[0]["knowledge_status"], "experimental")
        self.assertEqual(results[0]["approval_status"], "待审核测试资料")
        self.assertAlmostEqual(results[0]["vector_score"], 0.8)
        self.assertEqual([item["rank"] for item in results], [1, 2, 3])

    def test_rewrite_merges_by_stable_chunk_id_and_keeps_best_score(self):
        retriever, kb, _ = self.make(rewrite_enabled=True)
        try:
            results = retriever.search("原查询")
        finally:
            retriever.close()
        self.assertEqual([item["chunk_id"] for item in results], ["c", "b", "a"])
        self.assertAlmostEqual(results[0]["vector_score"], 0.95)
        self.assertEqual(kb.batch_calls,
                         [(("原查询", "补充查询1", "补充查询2"), 10)])
        self.assertEqual(kb.calls, [])

    def test_rewrite_failure_falls_back_to_original(self):
        retriever, kb, client = self.make(rewrite_enabled=True)
        client.rewrite = "not-json"
        try:
            results = retriever.search("原查询")
        finally:
            retriever.close()
        self.assertTrue(results)
        self.assertEqual(kb.batch_calls, [(("原查询",), 10)])

    def test_rewrite_accepts_qwen_query_object_variant(self):
        retriever, kb, client = self.make(rewrite_enabled=True)
        client.rewrite = '[{"query": "补充查询1"}, {"query": "补充查询2"}]'
        try:
            results = retriever.search("原查询")
        finally:
            retriever.close()
        self.assertTrue(results)
        self.assertEqual(kb.batch_calls,
                         [(("原查询", "补充查询1", "补充查询2"), 10)])

    def test_batch_failure_retries_only_original_within_budget(self):
        retriever, kb, _ = self.make(rewrite_enabled=True)
        kb.fail_batch = True
        try:
            results = retriever.search("原查询")
        finally:
            retriever.close()
        self.assertTrue(results)
        self.assertEqual(kb.batch_calls,
                         [(("原查询", "补充查询1", "补充查询2"), 10)])
        self.assertEqual(kb.calls, [("原查询", 10)])

    def test_rerank_reorders_without_mutating_content_or_metadata(self):
        retriever, _, _ = self.make(rerank_enabled=True)
        try:
            results = retriever.search("原查询", top_k=2)
        finally:
            retriever.close()
        self.assertEqual([item["chunk_id"] for item in results], ["b", "a"])
        self.assertEqual(results[0]["content"], "测试内容 b")
        self.assertTrue(all(item["reranked"] for item in results))

    def test_invalid_rerank_indices_fall_back_to_vector_order(self):
        for output in ("[1, 1, 0]", "[9, 0, 1]", "[]"):
            with self.subTest(output=output):
                retriever, _, client = self.make(rerank_enabled=True)
                client.rerank = output
                try:
                    results = retriever.search("原查询", top_k=2)
                finally:
                    retriever.close()
                self.assertEqual([item["chunk_id"] for item in results], ["a", "b"])
                self.assertFalse(any(item["reranked"] for item in results))

    def test_empty_and_unavailable_are_distinct(self):
        retriever, kb, _ = self.make()
        try:
            self.assertEqual(retriever.search("empty"), [])
            kb.fail = True
            with self.assertRaises(RetrievalUnavailable):
                retriever.search("问题")
        finally:
            retriever.close()

    def test_query_and_limit_validation(self):
        retriever, _, _ = self.make()
        try:
            for query in ("", "   ", None, "x" * 101):
                with self.subTest(query=query):
                    with self.assertRaises(QueryValidationError):
                        retriever.search(query)
            for top_k in (0, 11, True):
                with self.assertRaises(QueryValidationError):
                    retriever.search("问题", top_k)
        finally:
            retriever.close()

    def test_vector_timeout_is_reported_as_unavailable(self):
        retriever, kb, _ = self.make(timeout_seconds=0.1)
        kb.delay = 0.2
        try:
            with self.assertRaises(RetrievalUnavailable):
                retriever.search("问题")
        finally:
            retriever.close()

    def test_class_and_missing_environment_defaults_enable_enhancements(self):
        with patch.dict(os.environ, {}, clear=True):
            direct, service = RetrievalConfig(), RetrievalConfig.from_env()
        self.assertEqual(direct, service)
        self.assertEqual((service.top_k, service.candidate_k), (3, 10))
        self.assertTrue(service.rewrite_enabled)
        self.assertTrue(service.rerank_enabled)

    def test_explicit_environment_overrides_are_independent(self):
        cases = [({'INSPECTION_RAG_QUERY_REWRITE_ENABLED': 'false'}, (False, True)),
                 ({'INSPECTION_RAG_RERANK_ENABLED': 'false'}, (True, False)),
                 ({'INSPECTION_RAG_QUERY_REWRITE_ENABLED': 'false',
                   'INSPECTION_RAG_RERANK_ENABLED': 'false'}, (False, False)),
                 ({'INSPECTION_RAG_QUERY_REWRITE_ENABLED': ' TRUE ',
                   'INSPECTION_RAG_RERANK_ENABLED': 'True'}, (True, True))]
        for env, expected in cases:
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                config = RetrievalConfig.from_env()
                self.assertEqual((config.rewrite_enabled, config.rerank_enabled), expected)

    def test_service_defaults_actually_run_rewrite_and_rerank(self):
        with patch.dict(os.environ, {}, clear=True):
            config = RetrievalConfig.from_env()
        kb, client = FakeKnowledgeBase(), FakeQwen()
        retriever = InspectionKnowledgeRetriever(kb, config, client)
        self.addCleanup(retriever.close)
        results = retriever.search('原查询')
        self.assertEqual(len(client.calls), 2)  # Rewrite and rerank, not real Qwen.
        self.assertEqual(kb.batch_calls,
                         [(('原查询', '补充查询1', '补充查询2'), config.candidate_k)])
        self.assertEqual([item['chunk_id'] for item in results], ['b', 'c', 'a'])

    def test_service_can_explicitly_use_vector_only(self):
        with patch.dict(os.environ, {'INSPECTION_RAG_QUERY_REWRITE_ENABLED': 'false',
                                    'INSPECTION_RAG_RERANK_ENABLED': 'false'}, clear=True):
            config = RetrievalConfig.from_env()
        kb, client = FakeKnowledgeBase(), FakeQwen()
        retriever = InspectionKnowledgeRetriever(kb, config, client)
        self.addCleanup(retriever.close)
        self.assertEqual([item['chunk_id'] for item in retriever.search('原查询')], ['a', 'b', 'c'])
        self.assertEqual(kb.batch_calls, [(('原查询',), config.candidate_k)])
        self.assertEqual(client.calls, [])
