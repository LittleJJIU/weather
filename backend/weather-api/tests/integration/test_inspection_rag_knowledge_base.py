import math
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import chromadb
from chromadb.config import Settings

from app.services.inspection_agent.memory.chroma_memory import (
    CHECKPOINT_COLLECTION,
    ChineseEmbeddingFunction,
    EPISODIC_COLLECTION,
    PROFILE_COLLECTION,
)
from app.services.inspection_agent.rag import (
    ChunkerConfig,
    DocumentLoader,
    DocumentVersionConflict,
    EmbeddingModelMismatch,
    KnowledgeBase,
    KnowledgeBaseDisabled,
    KnowledgeBaseUnavailable,
    KnowledgeEmbeddingUnavailable,
    StructuredChunker,
)


class DeterministicEmbedding:
    def __init__(self, model_name="test-bge-v1"):
        self.model_name = model_name
        self.calls = []

    def __call__(self, input):
        self.calls.append(list(input))
        return [[float(len(text) % 17), float(sum(map(ord, text)) % 23),
                 float(text.count("裂缝") + 1), 1.0] for text in input]


class UnavailableEmbedding(DeterministicEmbedding):
    def __call__(self, input):
        raise RuntimeError("model unavailable")


class FailOnceCollection:
    """Write the new rows, fail once, then allow KnowledgeBase rollback."""
    def __init__(self, wrapped):
        self.wrapped = wrapped
        self.failed = False

    def upsert(self, **kwargs):
        self.wrapped.upsert(**kwargs)
        if not self.failed:
            self.failed = True
            raise RuntimeError("synthetic partial failure")

    def __getattr__(self, name):
        return getattr(self.wrapped, name)


class FailDeleteOnceCollection:
    """Delete rows, fail once, then permit KnowledgeBase snapshot restore."""
    def __init__(self, wrapped):
        self.wrapped = wrapped
        self.failed = False

    def delete(self, **kwargs):
        self.wrapped.delete(**kwargs)
        if not self.failed:
            self.failed = True
            raise RuntimeError("synthetic partial delete failure")

    def __getattr__(self, name):
        return getattr(self.wrapped, name)


class KnowledgeBaseTest(unittest.TestCase):
    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import revision_store
        self.revisions = revision_store(self)
        revision_patch = patch("app.services.inspection_agent.rag.knowledge_base.SQLRevisionStore", return_value=self.revisions)
        revision_patch.start()
        self.addCleanup(revision_patch.stop)
        self.temp = tempfile.TemporaryDirectory(prefix="inspection-rag-kb-")
        self.root = Path(self.temp.name)
        self.docs = self.root / "docs"
        self.chroma = self.root / "chroma"
        for folder in ("robot", "crack", "sop"):
            (self.docs / folder).mkdir(parents=True)
        self.embedding = DeterministicEmbedding()
        self.client = self.make_client()
        self.kb = self.make_kb(self.client, self.embedding)

    def tearDown(self):
        self.temp.cleanup()

    def make_client(self):
        return chromadb.PersistentClient(
            path=str(self.chroma), settings=Settings(anonymized_telemetry=False))

    def make_kb(self, client, embedding, model=None):
        return KnowledgeBase(
            DocumentLoader([self.docs]),
            StructuredChunker(ChunkerConfig(target_chars=100, overlap_chars=10, max_chars=160)),
            client=client,
            embedding_function=embedding,
            embedding_model=model or embedding.model_name,
            persist_path=self.chroma,
        )

    def write_document(self, name, version, body, document_id=None):
        path = self.docs / "crack" / name
        ident = document_id or "kb-" + name.replace(".", "-")
        path.write_text(f"""---
id: {ident}
title: 测试裂缝文档
doc_type: crack
version: '{version}'
knowledge_status: verified
allow_import: true
review_status: "待技术负责人审核"
---
# 裂缝说明
{body}
""", encoding="utf-8")
        return path

    def test_revision_scope_uses_client_resolved_path_without_explicit_persist_path(self):
        from app.services.inspection_agent.knowledge_revision import knowledge_scope, SQLRevisionStore
        with patch('app.services.inspection_agent.rag.knowledge_base.SQLRevisionStore', wraps=SQLRevisionStore) as factory:
            base = KnowledgeBase(self.kb.loader, self.kb.chunker, client=self.client,
                                 embedding_function=self.embedding, embedding_model=self.embedding.model_name)
        self.assertEqual(base.persist_path, str(self.chroma.resolve()))
        self.assertEqual(factory.call_args.args[0], knowledge_scope(self.chroma, base.collection_name))

    def test_first_import_idempotence_query_metadata_and_counts(self):
        path = self.write_document(
            "guide.md", "1", ("裂缝结果必须人工复核，像素不能直接换算毫米。" * 18))
        created = self.kb.import_file(path)
        repeated = self.kb.import_file(path)
        self.assertEqual(created.action, "created")
        self.assertGreater(created.chunk_count, 1)
        self.assertEqual(repeated.action, "unchanged")
        self.assertEqual(self.kb.stats().document_count, 1)
        self.assertEqual(self.kb.stats().chunk_count, created.chunk_count)
        self.assertEqual(self.kb._collection.metadata["hnsw:space"], "cosine")
        self.assertEqual(self.kb._collection.metadata["embedding_model"], "test-bge-v1")
        raw = self.kb._collection.get(include=["metadatas"])["metadatas"]
        self.assertTrue(all(type(value) in {str, int, float, bool}
                            for metadata in raw for value in metadata.values()))
        chunks = self.kb.get_chunks(created.document_id)
        self.assertEqual(len(chunks), created.chunk_count)
        required = {"document_id", "chunk_id", "title", "doc_type", "source",
                    "section", "page", "chunk_index", "content_hash", "document_version",
                    "knowledge_status", "approval_status"}
        self.assertTrue(all(required.issubset(chunk) for chunk in chunks))
        self.assertTrue(all(chunk["knowledge_status"] == "verified" for chunk in chunks))
        self.assertTrue(all(chunk["approval_status"] == "待技术负责人审核" for chunk in chunks))
        self.assertTrue(all(all(isinstance(value, (str, int, float, bool))
                                for key, value in chunk.items() if key not in {"content", "page"} or value is not None)
                            for chunk in chunks))
        results = self.kb.search("裂缝像素如何解释", top_k=2)
        self.assertTrue(results and all(math.isfinite(item["distance"]) for item in results))

    def test_batch_search_embeds_and_queries_all_rewrites_once(self):
        path = self.write_document("batch.md", "1", "裂缝批量检索资料。" * 30)
        self.kb.import_file(path)
        self.embedding.calls.clear()
        collection_type = type(self.kb._collection)
        original_query = collection_type.query
        with patch.object(collection_type, "query", autospec=True,
                          side_effect=original_query) as query:
            batches = self.kb.search_batch(["原始问题", "改写一", "改写二"], top_k=10)
        self.assertEqual(self.embedding.calls, [["原始问题", "改写一", "改写二"]])
        self.assertEqual(query.call_count, 1)
        self.assertEqual(len(batches), 3)
        self.assertTrue(all(batch for batch in batches))

    def test_shared_embedding_model_initialization_is_thread_safe(self):
        created = []

        class Matrix:
            def __init__(self, values): self.values = values
            def tolist(self): return self.values

        class Model:
            def encode(self, values, normalize_embeddings=True):
                self.assert_normalized = normalize_embeddings
                return Matrix([[1.0, float(len(value))] for value in values])

        def construct(*_args, **_kwargs):
            time.sleep(0.02)
            created.append(1)
            return Model()

        embedding = ChineseEmbeddingFunction(model_name=str(self.root), device="cpu")
        with patch("sentence_transformers.SentenceTransformer", side_effect=construct):
            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(executor.map(lambda index: embedding(input=[str(index)]), range(16)))
        self.assertEqual(len(created), 1)
        self.assertEqual(len(results), 16)

    def test_update_shorter_removes_stale_chunks_and_delete_is_scoped(self):
        first = self.write_document("first.md", "1", "第一份资料。" * 100, "doc-first")
        second = self.write_document("second.md", "1", "第二份资料。" * 20, "doc-second")
        initial = self.kb.import_file(first)
        self.kb.import_file(second)
        self.assertGreater(initial.chunk_count, 1)
        self.write_document("first.md", "2", "第一份更新后很短。", "doc-first")
        updated = self.kb.import_file(first)
        self.assertEqual(updated.action, "updated")
        self.assertEqual(updated.chunk_count, 1)
        self.assertEqual(len(self.kb.get_chunks("doc-first")), 1)
        self.assertTrue(self.kb.get_chunks("doc-second"))
        self.assertEqual(self.kb.delete_document("doc-first"), 1)
        self.assertEqual(self.kb.get_chunks("doc-first"), [])
        self.assertTrue(self.kb.get_chunks("doc-second"))

    def test_partial_delete_failure_restores_target_document(self):
        path = self.write_document("delete-restore.md", "1", "保留资料。" * 20, "doc-restore")
        created = self.kb.import_file(path)
        self.kb._collection = FailDeleteOnceCollection(self.kb._collection)
        with self.assertRaises(KnowledgeBaseUnavailable):
            self.kb.delete_document("doc-restore")
        self.assertEqual(len(self.kb.get_chunks("doc-restore")), created.chunk_count)

    def test_restart_reads_persistent_index_and_explicit_rebuild(self):
        path = self.write_document("restart.md", "1", "持久化资料。" * 30, "doc-restart")
        first = self.kb.import_file(path)
        restarted = self.make_kb(self.make_client(), DeterministicEmbedding())
        self.assertEqual(restarted.stats().chunk_count, first.chunk_count)
        self.assertEqual(restarted.get_chunks("doc-restart")[0]["document_version"], "1")
        rebuilt = restarted.import_file(path, force=True)
        self.assertEqual(rebuilt.action, "rebuilt")
        self.assertEqual(restarted.stats().chunk_count, first.chunk_count)

    def test_explicit_rebuild_repairs_mixed_document_versions(self):
        path = self.write_document("repair.md", "1", "旧版资料。" * 30, "doc-repair")
        self.kb.import_file(path)
        contaminated = self.kb._collection.get(
            where={"document_id": {"$eq": "doc-repair"}},
            include=["documents", "metadatas", "embeddings"],
        )
        metadata = dict(contaminated["metadatas"][0])
        metadata.update(chunk_id="doc-repair-stale", chunk_index=999,
                        document_version="interrupted")
        self.kb._collection.add(
            ids=["doc-repair-stale"],
            documents=[contaminated["documents"][0]],
            metadatas=[metadata],
            embeddings=[contaminated["embeddings"][0]],
        )
        with self.assertRaises(KnowledgeBaseUnavailable):
            self.kb.import_file(path)
        repaired = self.kb.import_file(path, force=True)
        self.assertEqual(repaired.action, "rebuilt")
        chunks = self.kb.get_chunks("doc-repair")
        self.assertTrue(chunks)
        self.assertEqual({item["document_version"] for item in chunks}, {"1"})
        self.assertNotIn("doc-repair-stale", {item["chunk_id"] for item in chunks})

    def test_memory_collections_are_untouched(self):
        before = {}
        for index, name in enumerate((EPISODIC_COLLECTION, CHECKPOINT_COLLECTION, PROFILE_COLLECTION), 1):
            collection = self.client.get_or_create_collection(
                name=name, metadata={"hnsw:space": "cosine"},
                embedding_function=self.embedding)
            collection.add(ids=[f"memory-{index}"], documents=["memory"], embeddings=[[1, 0, 0, 1]])
            before[name] = collection.get(include=["documents"])
        path = self.write_document("isolated.md", "1", "知识资料。" * 20, "doc-isolated")
        self.kb.import_file(path)
        self.kb.delete_document("doc-isolated")
        names = {collection.name for collection in self.client.list_collections()}
        self.assertIn("inspection_knowledge", names)
        for name, snapshot in before.items():
            self.assertIn(name, names)
            self.assertEqual(self.client.get_collection(name).get(include=["documents"])["ids"], snapshot["ids"])

    def test_embedding_failure_and_partial_write_restore_old_version(self):
        path = self.write_document("safe.md", "1", "旧版可靠资料。" * 20, "doc-safe")
        self.kb.import_file(path)
        old = self.kb.get_chunks("doc-safe")
        self.write_document("safe.md", "2", "新版资料。" * 40, "doc-safe")
        self.kb.embedding_function = UnavailableEmbedding()
        with self.assertRaises(KnowledgeEmbeddingUnavailable):
            self.kb.import_file(path)
        self.assertEqual(self.kb.get_chunks("doc-safe"), old)

        self.kb.embedding_function = self.embedding
        self.kb._collection = FailOnceCollection(self.kb._collection)
        with self.assertRaises(KnowledgeBaseUnavailable):
            self.kb.import_file(path)
        self.assertEqual(self.kb.get_chunks("doc-safe"), old)

    def test_collection_rejects_another_embedding_model(self):
        path = self.write_document("model.md", "1", "模型隔离资料。", "doc-model")
        self.kb.import_file(path)
        with self.assertRaises(EmbeddingModelMismatch):
            self.make_kb(self.client, DeterministicEmbedding("test-bge-v2"))
        self.assertEqual(self.kb.stats().document_count, 1)

    def test_rag_enable_switch_is_independent_from_memory_switch(self):
        isolated = self.root / "from-env-chroma"
        base = {
            "INSPECTION_CHROMA_PATH": str(isolated),
            "INSPECTION_RAG_DOCUMENT_ROOT": str(self.docs),
            "INSPECTION_RAG_EMBEDDING_MODEL": "test-env-model",
            "INSPECTION_RAG_COLLECTION": "inspection_knowledge_env",
        }
        with patch.dict(os.environ, {**base, "INSPECTION_RAG_ENABLED": "false",
                                    "INSPECTION_CHROMA_ENABLED": "true"}, clear=False):
            with self.assertRaises(KnowledgeBaseDisabled):
                KnowledgeBase.from_env()
        with patch.dict(os.environ, {**base, "INSPECTION_RAG_ENABLED": "true",
                                    "INSPECTION_CHROMA_ENABLED": "false"}, clear=False):
            configured = KnowledgeBase.from_env()
            self.assertEqual(configured.collection_name, "inspection_knowledge_env")
            self.assertEqual(configured.stats().chunk_count, 0)

    def test_concurrent_expected_version_allows_only_one_update(self):
        path = self.write_document("race.md", "1", "初始资料。", "doc-race")
        self.kb.import_file(path)
        self.write_document("race.md", "2", "第二版资料。" * 20, "doc-race")
        version_two = self.kb.prepare_for_import(path)
        self.write_document("race.md", "3", "第三版资料。" * 20, "doc-race")
        version_three = self.kb.prepare_for_import(path)
        barrier = threading.Barrier(2)
        outcomes = []

        def update(prepared):
            barrier.wait(timeout=5)
            try:
                result = self.kb.import_prepared(prepared, expected_version="1")
                outcomes.append(("ok", result.document_version))
            except DocumentVersionConflict:
                outcomes.append(("conflict", None))

        workers = [threading.Thread(target=update, args=(prepared,))
                   for prepared in (version_two, version_three)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=10)
            self.assertFalse(worker.is_alive())
        self.assertEqual(sorted(item[0] for item in outcomes), ["conflict", "ok"])
        stored = self.kb.list_documents()[0]["document_version"]
        self.assertIn(stored, {"2", "3"})


if __name__ == "__main__":
    unittest.main()
