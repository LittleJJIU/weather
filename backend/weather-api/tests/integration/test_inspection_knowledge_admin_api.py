import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import chromadb
from chromadb.config import Settings

from app.api.v1 import inspection_knowledge_admin as api
from app.api.v1.auth import get_current_user, require_admin
from app.services.inspection_agent.rag import (
    ChunkerConfig,
    DocumentLoader,
    DocumentVersionConflict,
    ImportResult,
    KnowledgeBase,
    KnowledgeBaseUnavailable,
    KnowledgeStats,
    InspectionKnowledgeRetriever,
    RetrievalConfig,
    StructuredChunker,
)
from app.services.inspection_agent.memory.chroma_memory import (
    CHECKPOINT_COLLECTION, EPISODIC_COLLECTION, PROFILE_COLLECTION,
)


def minimal_pdf(text):
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    output, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, item in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode() + item + b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(output)


class FakeKnowledgeBase:
    def __init__(self, root):
        self.preparer = KnowledgeBase(
            DocumentLoader([root], max_bytes=10 * 1024 * 1024),
            StructuredChunker(ChunkerConfig(target_chars=300, overlap_chars=50, max_chars=500)),
        )
        self.records = {}
        self.fail_import = False

    def prepare_for_import(self, path, metadata_defaults=None):
        return self.preparer.prepare_for_import(path, metadata_defaults=metadata_defaults)

    def import_file(self, path, force=False, expected_version=None, metadata_defaults=None):
        if self.fail_import:
            raise KnowledgeBaseUnavailable("test import failure")
        prepared = self.prepare_for_import(path, metadata_defaults)
        return self.import_prepared(prepared, force, expected_version)

    def import_prepared(self, prepared, force=False, expected_version=None):
        if self.fail_import:
            raise KnowledgeBaseUnavailable("test import failure")
        ident = prepared.document.document_id
        old = self.records.get(ident, [])
        current_version = old[0]["document_version"] if old else None
        if expected_version is not None and expected_version != current_version:
            raise DocumentVersionConflict()
        rows = []
        for chunk in prepared.chunks:
            item = chunk.as_dict()
            item.update(
                document_version=chunk.version,
                knowledge_status=chunk.status.value,
                approval_status=chunk.approval_status,
                original_filename=chunk.original_filename,
            )
            rows.append(item)
        unchanged = old == rows and not force
        self.records[ident] = rows
        action = "unchanged" if unchanged else ("rebuilt" if force and old else
                                                 "updated" if old else "created")
        return ImportResult(ident, prepared.document.version, action, len(old), len(rows))

    def get_chunks(self, document_id=None):
        rows = self.records.get(document_id, []) if document_id else [
            row for values in self.records.values() for row in values]
        return sorted((dict(row) for row in rows),
                      key=lambda row: (row["document_id"], row["chunk_index"]))

    def list_documents(self):
        values = []
        for ident, rows in sorted(self.records.items()):
            first = rows[0]
            values.append({
                "document_id": ident,
                "title": first["title"],
                "doc_type": first["doc_type"],
                "source": first["source"],
                "document_version": first["document_version"],
                "knowledge_status": first["knowledge_status"],
                "approval_status": first["approval_status"],
                "original_filename": first["original_filename"],
                "chunk_count": len(rows),
            })
        return values

    def delete_document(self, document_id):
        return len(self.records.pop(document_id, []))

    def stats(self):
        return KnowledgeStats("inspection_knowledge", len(self.records),
                              sum(map(len, self.records.values())), "fake-zh", "/private")


class FakeRetriever:
    config = SimpleNamespace(rewrite_enabled=False, rerank_enabled=False)

    def search(self, query, top_k):
        return [{
            "document_id": "kb-api-doc", "chunk_id": "stable-chunk",
            "title": "测试资料", "section": "连接", "content": "真实索引内容",
            "vector_score": 0.91, "rank": 1,
        }][:top_k]


class DeterministicEmbedding:
    model_name = "admin-api-test-bge"

    def __call__(self, input):
        return [[float(len(text) % 17), float(sum(map(ord, text)) % 23),
                 float(text.count("连接") + 1), 1.0] for text in input]


class InspectionKnowledgeAdminApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.kb = FakeKnowledgeBase(self.root)
        self.storage = api.UploadStorage(self.root)
        app = FastAPI()
        app.include_router(api.router, prefix="/api/v1")
        app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, role="admin")
        app.dependency_overrides[api.get_knowledge_base] = lambda: self.kb
        app.dependency_overrides[api.get_upload_storage] = lambda: self.storage
        app.dependency_overrides[api.get_retriever] = lambda: FakeRetriever()
        self.app = app
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    @staticmethod
    def markdown(version="1.0", body="连接开发电脑前先确认已获授权。"):
        return (f"""---
document_id: kb-api-doc
title: 管理 API 测试资料
doc_type: robot
knowledge_status: verified
allow_import: true
version: {version}
approval_status: 已审核测试 Fixture
---
# 连接

{body}
""").encode()

    def upload_markdown(self, data=None, **fields):
        form = {"doc_type": "robot", **fields}
        return self.client.post(
            "/api/v1/agent/inspection/knowledge/documents/upload",
            data=form, files={"file": ("guide.md", data or self.markdown(), "text/markdown")})

    def test_admin_upload_list_detail_chunks_search_stats_reindex_and_delete(self):
        uploaded = self.upload_markdown()
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        self.assertEqual(uploaded.json()["action"], "created")
        self.assertGreater(uploaded.json()["chunk_count"], 0)

        duplicate = self.upload_markdown()
        self.assertEqual(duplicate.json()["action"], "unchanged")
        listed = self.client.get("/api/v1/agent/inspection/knowledge/documents").json()
        self.assertEqual(len(listed["documents"]), 1)
        detail = self.client.get(
            "/api/v1/agent/inspection/knowledge/documents/kb-api-doc").json()
        self.assertEqual(detail["approval_status"], "已审核测试 Fixture")
        chunks = self.client.get(
            "/api/v1/agent/inspection/knowledge/documents/kb-api-doc/chunks?limit=1").json()
        self.assertEqual(chunks["total"], uploaded.json()["chunk_count"])
        self.assertEqual(set(chunks["chunks"][0]), {
            "document_id", "chunk_id", "chunk_index", "section", "page",
            "content", "document_version"})

        search = self.client.post(
            "/api/v1/agent/inspection/knowledge/search",
            json={"query": "如何连接", "top_k": 3}).json()
        self.assertEqual(search["results"][0]["chunk_id"], "stable-chunk")
        stats = self.client.get("/api/v1/agent/inspection/knowledge/stats").json()
        self.assertEqual(stats["collection_name"], "inspection_knowledge")
        self.assertNotIn("persist_path", stats)

        rebuilt = self.client.post(
            "/api/v1/agent/inspection/knowledge/documents/kb-api-doc/reindex",
            json={"expected_version": "1.0"})
        self.assertEqual(rebuilt.json()["action"], "rebuilt")
        deleted = self.client.delete(
            "/api/v1/agent/inspection/knowledge/documents/kb-api-doc")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.kb.records, {})
        self.assertEqual(self.client.get(
            "/api/v1/agent/inspection/knowledge/documents/kb-api-doc").status_code, 404)

    def test_update_replaces_chunks_and_version_conflict_is_409(self):
        first = self.upload_markdown()
        old_ids = {row["chunk_id"] for row in self.kb.records["kb-api-doc"]}
        updated = self.upload_markdown(
            self.markdown("2.0", "更新后的短内容。"), expected_version="1.0")
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["action"], "updated")
        new_ids = {row["chunk_id"] for row in self.kb.records["kb-api-doc"]}
        self.assertNotEqual(old_ids, new_ids)
        conflict = self.upload_markdown(
            self.markdown("3.0", "冲突内容。"), expected_version="1.0")
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual({row["chunk_id"] for row in self.kb.records["kb-api-doc"]}, new_ids)

    def test_txt_and_pdf_require_explicit_approval_metadata(self):
        unapproved = self.client.post(
            "/api/v1/agent/inspection/knowledge/documents/upload",
            data={"doc_type": "crack"},
            files={"file": ("crack.txt", "裂缝说明".encode(), "text/plain")})
        self.assertEqual(unapproved.status_code, 422)
        approved = {
            "doc_type": "crack", "knowledge_status": "verified",
            "allow_import": "true", "approval_status": "测试 Fixture 已审核",
            "document_id": "kb-crack-txt", "document_version": "1.0",
        }
        txt = self.client.post(
            "/api/v1/agent/inspection/knowledge/documents/upload", data=approved,
            files={"file": ("crack.txt", "裂缝说明正文".encode(), "text/plain")})
        self.assertEqual(txt.status_code, 200, txt.text)

        pdf = self.client.post(
            "/api/v1/agent/inspection/knowledge/documents/upload",
            data={**approved, "document_id": "kb-crack-pdf"},
            files={"file": ("crack.pdf", minimal_pdf("Crack guide text"), "application/pdf")})
        self.assertEqual(pdf.status_code, 200, pdf.text)

    def test_invalid_empty_oversized_filename_and_symlink_are_rejected(self):
        empty = self.client.post(
            "/api/v1/agent/inspection/knowledge/documents/upload", data={"doc_type": "robot"},
            files={"file": ("empty.md", b"", "text/markdown")})
        self.assertEqual(empty.status_code, 400)
        invalid = self.client.post(
            "/api/v1/agent/inspection/knowledge/documents/upload", data={"doc_type": "robot"},
            files={"file": ("bad.exe", b"x", "application/octet-stream")})
        self.assertEqual(invalid.status_code, 415)
        traversal = self.client.post(
            "/api/v1/agent/inspection/knowledge/documents/upload", data={"doc_type": "robot"},
            files={"file": ("../bad.md", self.markdown(), "text/markdown")})
        self.assertEqual(traversal.status_code, 400)

        old = api.os.environ.get("INSPECTION_RAG_UPLOAD_MAX_BYTES")
        api.os.environ["INSPECTION_RAG_UPLOAD_MAX_BYTES"] = "10"
        try:
            oversized = self.upload_markdown()
        finally:
            if old is None:
                api.os.environ.pop("INSPECTION_RAG_UPLOAD_MAX_BYTES", None)
            else:
                api.os.environ["INSPECTION_RAG_UPLOAD_MAX_BYTES"] = old
        self.assertEqual(oversized.status_code, 413)

        target = self.root / "target.txt"
        target.write_text("outside", encoding="utf-8")
        link = self.storage.upload_root / "link.md"
        link.symlink_to(target)
        self.storage._write_manifest("kb-link-test", {
            "document_id": "kb-link-test", "stored_name": "link.md",
            "original_filename": "link.md", "metadata_defaults": {}})
        with self.assertRaises(KnowledgeBaseUnavailable):
            self.storage.uploaded_path("kb-link-test")

    def test_failed_update_restores_original_and_old_index(self):
        self.assertEqual(self.upload_markdown().status_code, 200)
        path, _ = self.storage.uploaded_path("kb-api-doc")
        old_bytes = path.read_bytes()
        old_rows = [dict(row) for row in self.kb.records["kb-api-doc"]]
        self.kb.fail_import = True
        failed = self.upload_markdown(self.markdown("2.0", "不能生效的更新"))
        self.assertEqual(failed.status_code, 503)
        restored, _ = self.storage.uploaded_path("kb-api-doc")
        self.assertEqual(restored.read_bytes(), old_bytes)
        self.assertEqual(self.kb.records["kb-api-doc"], old_rows)

    def test_sop_unapproved_state_is_preserved_and_warned(self):
        response = self.client.post(
            "/api/v1/agent/inspection/knowledge/documents/upload",
            data={
                "doc_type": "sop", "document_id": "kb-sop-draft",
                "document_version": "1.0-draft", "knowledge_status": "verified",
                "allow_import": "true", "approval_status": "未审批 / 测试 Fixture",
            },
            files={"file": ("sop.txt", "建议流程，不是正式规范。".encode(), "text/plain")})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("尚未正式批准", response.json()["approval_warning"])
        row = self.kb.records["kb-sop-draft"][0]
        self.assertEqual(row["approval_status"], "未审批 / 测试 Fixture")

    def test_deleting_git_managed_index_does_not_delete_source_file(self):
        source = self.root / "git-guide.md"
        source.write_bytes(self.markdown())
        prepared = self.kb.prepare_for_import(source)
        rows = []
        for chunk in prepared.chunks:
            item = chunk.as_dict()
            item.update(document_version=chunk.version,
                        knowledge_status=chunk.status.value,
                        approval_status=chunk.approval_status,
                        original_filename=chunk.original_filename)
            rows.append(item)
        self.kb.records["kb-api-doc"] = rows
        response = self.client.delete(
            "/api/v1/agent/inspection/knowledge/documents/kb-api-doc")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(source.exists())


class InspectionKnowledgeAdminAuthTest(unittest.TestCase):
    def make_client(self, user=None):
        app = FastAPI()
        app.include_router(api.router, prefix="/api/v1")
        if user is not None:
            app.dependency_overrides[get_current_user] = lambda: user
        return TestClient(app)

    def test_unauthenticated_is_401_and_ordinary_user_is_403(self):
        with self.make_client() as client:
            self.assertEqual(client.get(
                "/api/v1/agent/inspection/knowledge/documents").status_code, 401)
        with self.make_client(SimpleNamespace(id=2, role="user")) as client:
            self.assertEqual(client.get(
                "/api/v1/agent/inspection/knowledge/documents").status_code, 403)
        with self.make_client() as client:
            self.assertEqual(client.get(
                "/api/v1/agent/inspection/knowledge/documents",
                headers={"Authorization": "Bearer expired-or-invalid"}).status_code, 401)


class InspectionKnowledgeAdminChromaIntegrationTest(unittest.TestCase):
    def test_search_ids_and_delete_are_backed_by_isolated_real_collection(self):
        from tests.fixtures.tool_runtime_fixtures import revision_store
        revisions = revision_store(self)
        with tempfile.TemporaryDirectory() as raw_root:
            root = Path(raw_root)
            chroma_path = root / "chroma"
            client = chromadb.PersistentClient(
                path=str(chroma_path), settings=Settings(anonymized_telemetry=False))
            for name in (EPISODIC_COLLECTION, CHECKPOINT_COLLECTION, PROFILE_COLLECTION):
                client.get_or_create_collection(name)
            embedding = DeterministicEmbedding()
            kb = KnowledgeBase(
                DocumentLoader([root]), StructuredChunker(), client=client,
                embedding_function=embedding, embedding_model=embedding.model_name,
                persist_path=chroma_path, revision_store=revisions)
            retriever = InspectionKnowledgeRetriever(
                kb, RetrievalConfig(top_k=3, candidate_k=5, rewrite_enabled=False, rerank_enabled=False))
            storage = api.UploadStorage(root)
            app = FastAPI()
            app.include_router(api.router, prefix="/api/v1")
            app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, role="admin")
            app.dependency_overrides[api.get_knowledge_base] = lambda: kb
            app.dependency_overrides[api.get_upload_storage] = lambda: storage
            app.dependency_overrides[api.get_retriever] = lambda: retriever
            markdown = b"""---
document_id: kb-real-chroma
title: API Chroma test fixture
doc_type: robot
knowledge_status: verified
allow_import: true
version: '1.0'
approval_status: approved test fixture
---
# Connection
Connect the authorized development computer to the test network.
"""
            try:
                with TestClient(app) as http:
                    uploaded = http.post(
                        "/api/v1/agent/inspection/knowledge/documents/upload",
                        data={"doc_type": "robot"},
                        files={"file": ("real.md", markdown, "text/markdown")})
                    self.assertEqual(uploaded.status_code, 200, uploaded.text)
                    actual_ids = {row["chunk_id"] for row in kb.get_chunks("kb-real-chroma")}
                    searched = http.post(
                        "/api/v1/agent/inspection/knowledge/search",
                        json={"query": "development computer connection", "top_k": 3})
                    self.assertEqual(searched.status_code, 200, searched.text)
                    results = searched.json()["results"]
                    self.assertTrue(results)
                    self.assertTrue(all(row["document_id"] == "kb-real-chroma" for row in results))
                    self.assertTrue(all(row["chunk_id"] in actual_ids for row in results))
                    self.assertEqual(http.delete(
                        "/api/v1/agent/inspection/knowledge/documents/kb-real-chroma").status_code, 200)
                self.assertEqual(kb.get_chunks("kb-real-chroma"), [])
                names = {item.name for item in client.list_collections()}
                self.assertTrue({EPISODIC_COLLECTION, CHECKPOINT_COLLECTION,
                                 PROFILE_COLLECTION}.issubset(names))
            finally:
                retriever.close()


if __name__ == "__main__":
    unittest.main()
