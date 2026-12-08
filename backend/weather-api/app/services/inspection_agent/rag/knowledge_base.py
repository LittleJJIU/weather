"""Inspection RAG document contracts and isolated ChromaDB knowledge storage.

The knowledge collection shares the existing Chroma persistence directory but
never opens, modifies or deletes the three conversation-memory collections.
Constructing ``KnowledgeBase(loader, chunker)`` remains preparation-only;
storage is enabled only with an explicit client or ``from_env``.
"""
import hashlib
import math
import os
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Mapping, Optional, Tuple

from ..knowledge_revision import SQLRevisionStore, RevisionUnavailable, knowledge_scope


KNOWLEDGE_COLLECTION = "inspection_knowledge"
KNOWLEDGE_SCHEMA_VERSION = 1


class KnowledgeStatus(str, Enum):
    VERIFIED = "verified"
    EXPERIMENTAL = "experimental"
    PLANNED = "planned"


ALLOWED_DOCUMENT_TYPES = frozenset({"robot", "crack", "sop"})


class KnowledgeBaseError(Exception):
    pass


class KnowledgeBaseDisabled(KnowledgeBaseError):
    pass


class KnowledgeBaseUnavailable(KnowledgeBaseError):
    pass


class KnowledgeEmbeddingUnavailable(KnowledgeBaseError):
    pass


class EmbeddingModelMismatch(KnowledgeBaseError):
    pass


class DocumentNotApproved(KnowledgeBaseError, ValueError):
    pass


class DocumentVersionConflict(KnowledgeBaseError):
    pass


@dataclass(frozen=True)
class DocumentSection:
    document_id: str
    title: str
    doc_type: str
    source: str
    original_filename: str
    section: str
    page: Optional[int]
    content: str
    version: str
    status: KnowledgeStatus


@dataclass(frozen=True)
class LoadedDocument:
    document_id: str
    title: str
    doc_type: str
    source: str
    original_filename: str
    version: str
    status: KnowledgeStatus
    allow_import: bool
    sections: Tuple[DocumentSection, ...]
    metadata: Mapping[str, object] = field(default_factory=dict)

    @property
    def import_allowed(self) -> bool:
        return self.status is KnowledgeStatus.VERIFIED and self.allow_import is True


@dataclass(frozen=True)
class KnowledgeChunk:
    document_id: str
    chunk_id: str
    title: str
    doc_type: str
    source: str
    original_filename: str
    section: str
    page: Optional[int]
    content: str
    version: str
    status: KnowledgeStatus
    chunk_index: int
    overlap_chars: int = 0
    approval_status: str = ""

    def as_dict(self):
        data = asdict(self)
        data["status"] = self.status.value
        return data


@dataclass(frozen=True)
class PreparedKnowledgeDocument:
    document: LoadedDocument
    chunks: Tuple[KnowledgeChunk, ...]


@dataclass(frozen=True)
class ImportResult:
    document_id: str
    document_version: str
    action: str
    previous_chunks: int
    chunk_count: int


@dataclass(frozen=True)
class KnowledgeStats:
    collection_name: str
    document_count: int
    chunk_count: int
    embedding_model: str
    persist_path: str


class KnowledgeBase:
    """Prepare documents and, when configured, persist them in ChromaDB 0.4.x."""

    def __init__(self, loader, chunker, client=None, embedding_function=None,
                 embedding_model=None, collection_name=KNOWLEDGE_COLLECTION,
                 persist_path=None, lock_timeout=10, revision_store=None):
        self.loader = loader
        self.chunker = chunker
        self.client = client
        self.embedding_function = embedding_function
        self.embedding_model = (embedding_model
                                or getattr(embedding_function, "model_name", None) or "")
        self.collection_name = collection_name
        self.persist_path = str(Path(persist_path).resolve()) if persist_path else ""
        self.lock_timeout = float(lock_timeout)
        self._collection = None
        self._lock_path = None
        if client is not None:
            if embedding_function is None or not self.embedding_model:
                raise ValueError("Stored KnowledgeBase requires an embedding function and model identifier")
            settings = client.get_settings() if hasattr(client, "get_settings") else None
            root = self.persist_path or getattr(settings, "persist_directory", None)
            if root and not self.persist_path:
                self.persist_path = str(Path(root).resolve())
            lock_root = (Path(root).resolve() if root else
                         Path(tempfile.gettempdir()) / ("inspection-rag-locks-" + str(id(client))))
            self._lock_path = lock_root / ".knowledge-locks"
            self._lock_path.mkdir(parents=True, exist_ok=True)
            self._collection = self._open_collection()
        self.revisions = revision_store or SQLRevisionStore(knowledge_scope(self.persist_path, collection_name))

    @classmethod
    def from_env(cls):
        if os.getenv("INSPECTION_RAG_ENABLED", "false").lower() != "true":
            raise KnowledgeBaseDisabled("Inspection RAG is disabled")
        from chromadb import PersistentClient
        from chromadb.config import Settings
        from app.services.inspection_agent.memory import ChineseEmbeddingFunction
        from .chunker import ChunkerConfig, StructuredChunker
        from .document_loader import DocumentLoader

        backend_root = Path(__file__).resolve().parents[4]
        default_docs = backend_root.parents[1] / "docs" / "knowledge"
        document_root = cls._configured_path(
            os.getenv("INSPECTION_RAG_DOCUMENT_ROOT"), default_docs, backend_root)
        persist_path = cls._configured_path(
            os.getenv("INSPECTION_CHROMA_PATH"), backend_root / "data" / "inspection-chroma", backend_root)
        persist_path.mkdir(parents=True, exist_ok=True)
        model = (os.getenv("INSPECTION_RAG_EMBEDDING_MODEL")
                 or os.getenv("INSPECTION_EMBEDDING_MODEL")
                 or "BAAI/bge-small-zh-v1.5")
        device = (os.getenv("INSPECTION_RAG_EMBEDDING_DEVICE")
                  or os.getenv("INSPECTION_EMBEDDING_DEVICE") or "cpu")
        embedding = ChineseEmbeddingFunction(model_name=model, device=device)
        embedding.local_only = os.getenv(
            "INSPECTION_RAG_EMBEDDING_LOCAL_ONLY",
            os.getenv("INSPECTION_EMBEDDING_LOCAL_ONLY", "true")).lower() == "true"
        config = ChunkerConfig(
            target_chars=int(os.getenv("INSPECTION_RAG_CHUNK_SIZE", "400")),
            overlap_chars=int(os.getenv("INSPECTION_RAG_CHUNK_OVERLAP", "60")),
            max_chars=int(os.getenv("INSPECTION_RAG_CHUNK_MAX", "700")),
        )
        client = PersistentClient(
            path=str(persist_path), settings=Settings(anonymized_telemetry=False))
        return cls(
            DocumentLoader([document_root]), StructuredChunker(config), client,
            embedding, model,
            os.getenv("INSPECTION_RAG_COLLECTION", KNOWLEDGE_COLLECTION),
            persist_path)

    @staticmethod
    def _configured_path(value, default, base):
        path = Path(value).expanduser() if value else Path(default)
        return (path if path.is_absolute() else base / path).resolve()

    def prepare(self, path, metadata_defaults=None) -> PreparedKnowledgeDocument:
        document = self.loader.load(path, metadata_defaults=metadata_defaults)
        chunks = tuple(self.chunker.chunk(document))
        if not chunks:
            raise KnowledgeBaseError("文档没有生成可导入的 Chunk。")
        return PreparedKnowledgeDocument(document, chunks)

    def prepare_for_import(self, path, metadata_defaults=None) -> PreparedKnowledgeDocument:
        prepared = self.prepare(path, metadata_defaults=metadata_defaults)
        if not prepared.document.import_allowed:
            raise DocumentNotApproved("文档未经 verified + allow_import 明确批准，不能进入正式知识库。")
        return prepared

    def _require_collection(self):
        if self._collection is None:
            raise KnowledgeBaseDisabled("KnowledgeBase was created in preparation-only mode")
        return self._collection

    def _open_collection(self):
        try:
            from chromadb.errors import InvalidCollectionException
            try:
                collection = self.client.get_collection(
                    self.collection_name, embedding_function=self.embedding_function)
            except (InvalidCollectionException, ValueError):
                metadata = {
                    "hnsw:space": "cosine",
                    "purpose": "inspection_rag",
                    "schema_version": KNOWLEDGE_SCHEMA_VERSION,
                    "embedding_model": self.embedding_model,
                }
                try:
                    collection = self.client.create_collection(
                        self.collection_name, metadata=metadata,
                        embedding_function=self.embedding_function)
                except Exception:
                    collection = self.client.get_collection(
                        self.collection_name, embedding_function=self.embedding_function)
            self._validate_collection(collection)
            return collection
        except EmbeddingModelMismatch:
            raise
        except Exception as exc:
            raise KnowledgeBaseUnavailable("无法创建或读取 Inspection 知识 Collection。") from exc

    def _validate_collection(self, collection):
        metadata = collection.metadata or {}
        expected = {
            "hnsw:space": "cosine",
            "purpose": "inspection_rag",
            "schema_version": KNOWLEDGE_SCHEMA_VERSION,
            "embedding_model": self.embedding_model,
        }
        if any(metadata.get(key) != value for key, value in expected.items()):
            actual = metadata.get("embedding_model", "unknown")
            raise EmbeddingModelMismatch(
                f"Collection embedding model/config is {actual!r}, expected {self.embedding_model!r}; rebuild required")

    @contextmanager
    def _document_guard(self, document_id):
        import fcntl
        lock_id = hashlib.sha256(document_id.encode("utf-8")).hexdigest()
        deadline = time.monotonic() + self.lock_timeout
        with (self._lock_path / (lock_id + ".lock")).open("a") as handle:
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise KnowledgeBaseUnavailable("等待文档索引锁超时。")
                    time.sleep(0.01)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    @staticmethod
    def _where_document(document_id):
        return {"document_id": {"$eq": document_id}}

    @staticmethod
    def _chunk_metadata(chunk):
        return {
            "record_type": "chunk",
            "document_id": chunk.document_id,
            "chunk_id": chunk.chunk_id,
            "title": chunk.title,
            "doc_type": chunk.doc_type,
            "source": chunk.source,
            "original_filename": chunk.original_filename,
            "section": chunk.section,
            "page": chunk.page if chunk.page is not None else -1,
            "chunk_index": chunk.chunk_index,
            "overlap_chars": chunk.overlap_chars,
            "content_hash": hashlib.sha256(chunk.content.encode("utf-8")).hexdigest(),
            "document_version": chunk.version,
            "knowledge_status": chunk.status.value,
            "approval_status": chunk.approval_status,
        }

    def _embed(self, texts):
        try:
            embeddings = self.embedding_function(input=list(texts))
            if len(embeddings) != len(texts) or not embeddings:
                raise ValueError()
            dimension = None
            clean = []
            for vector in embeddings:
                values = list(vector)
                if not values or any(type(value) not in {int, float} or not math.isfinite(value)
                                     for value in values):
                    raise ValueError()
                dimension = len(values) if dimension is None else dimension
                if len(values) != dimension:
                    raise ValueError()
                clean.append(values)
            return clean
        except Exception as exc:
            raise KnowledgeEmbeddingUnavailable("本地中文 Embedding 模型不可用。") from exc

    def import_file(self, path, force=False, expected_version=None, metadata_defaults=None):
        return self.import_prepared(
            self.prepare_for_import(path, metadata_defaults=metadata_defaults), force=force,
            expected_version=expected_version)

    @contextmanager
    def _revision_guard(self):
        try:
            with self.revisions.mutation() as mutation:
                yield mutation
        except RevisionUnavailable as exc:
            raise KnowledgeBaseUnavailable('知识库修订状态不可用或更新中，已禁止缓存发布和新的索引写入。') from exc

    def import_prepared(self, prepared, force=False, expected_version=None):
        collection = self._require_collection()
        document, chunks = prepared.document, tuple(prepared.chunks)
        if not document.import_allowed:
            raise DocumentNotApproved("文档未经明确批准，不能进入正式知识库。")
        if not chunks or any(chunk.document_id != document.document_id for chunk in chunks):
            raise KnowledgeBaseError("Chunk 与文档身份不一致。")
        ids = [chunk.chunk_id for chunk in chunks]
        if len(ids) != len(set(ids)):
            raise KnowledgeBaseError("文档包含重复 chunk_id。")
        metadatas = [self._chunk_metadata(chunk) for chunk in chunks]
        documents = [chunk.content for chunk in chunks]

        with self._revision_guard() as mutation, self._document_guard(document.document_id):
            old = self._snapshot(document.document_id)
            versions = {item.get("document_version") for item in old["metadatas"]}
            if len(versions) > 1 and not force:
                raise KnowledgeBaseUnavailable("文档索引包含多个活动版本，需要显式重建。")
            current_version = next(iter(versions), None) if len(versions) <= 1 else None
            if expected_version is not None and current_version != expected_version:
                raise DocumentVersionConflict("文档版本已被其他导入任务更新。")
            old_ids = set(old["ids"])
            # Metadata changes (title/source/approval/version) also change the
            # evidence returned to the model, even with identical content IDs.
            old_metadata = dict(zip(old['ids'], old['metadatas']))
            new_metadata = dict(zip(ids, metadatas))
            unchanged = old_ids == set(ids) and old_metadata == new_metadata
            if unchanged and not force:
                return ImportResult(document.document_id, document.version, "unchanged",
                                    len(old_ids), len(ids))
            embeddings = self._embed(documents)
            mutation.restored = False
            try:
                collection.upsert(
                    ids=ids, embeddings=embeddings,
                    documents=documents, metadatas=metadatas)
                stale = old_ids - set(ids)
                if stale:
                    collection.delete(ids=list(stale))
            except Exception as exc:
                try:
                    self._restore(document.document_id, old)
                    mutation.restored = True
                except Exception as rollback_error:
                    raise KnowledgeBaseUnavailable(
                        "知识索引写入及旧版恢复均失败，需要检查该文档索引。") from rollback_error
                raise KnowledgeBaseUnavailable("知识索引写入失败，已保留旧版文档。") from exc
            mutation.restored = True
            action = "rebuilt" if force and old_ids else ("updated" if old_ids else "created")
            return ImportResult(document.document_id, document.version, action,
                                len(old_ids), len(ids))

    def _snapshot(self, document_id):
        try:
            result = self._require_collection().get(
                where=self._where_document(document_id),
                include=["documents", "metadatas", "embeddings"])
            ids = list(result.get("ids") or [])
            documents = list(result.get("documents") or [])
            metadatas = list(result.get("metadatas") or [])
            raw_embeddings = result.get("embeddings")
            embeddings = [] if raw_embeddings is None else list(raw_embeddings)
            if not (len(ids) == len(documents) == len(metadatas) == len(embeddings)):
                raise ValueError()
            rows = sorted(zip(ids, documents, metadatas, embeddings),
                          key=lambda item: item[2].get("chunk_index", -1))
            return {
                "ids": [row[0] for row in rows],
                "documents": [row[1] for row in rows],
                "metadatas": [row[2] for row in rows],
                "embeddings": [row[3] for row in rows],
            }
        except Exception as exc:
            raise KnowledgeBaseUnavailable("无法读取现有文档索引。") from exc

    def _restore(self, document_id, snapshot):
        collection = self._require_collection()
        collection.delete(where=self._where_document(document_id))
        if snapshot["ids"]:
            collection.upsert(
                ids=snapshot["ids"], embeddings=snapshot["embeddings"],
                documents=snapshot["documents"], metadatas=snapshot["metadatas"])

    def delete_document(self, document_id):
        collection = self._require_collection()
        with self._revision_guard() as mutation, self._document_guard(document_id):
            snapshot = self._snapshot(document_id)
            mutation.restored = False
            try:
                collection.delete(where=self._where_document(document_id))
            except Exception as exc:
                try:
                    self._restore(document_id, snapshot)
                    mutation.restored = True
                except Exception as rollback_error:
                    raise KnowledgeBaseUnavailable(
                        "删除知识文档及旧版恢复均失败，需要检查该文档索引。") from rollback_error
                raise KnowledgeBaseUnavailable("删除知识文档失败。") from exc
            mutation.restored = True
            return len(snapshot["ids"])

    def get_chunks(self, document_id=None):
        try:
            result = self._require_collection().get(
                where=self._where_document(document_id) if document_id else None,
                include=["documents", "metadatas"])
            rows = []
            for ident, content, metadata in zip(
                    result.get("ids") or [], result.get("documents") or [],
                    result.get("metadatas") or []):
                item = dict(metadata)
                item["chunk_id"] = ident
                item["page"] = None if item.get("page") == -1 else item.get("page")
                item["content"] = content
                rows.append(item)
            return sorted(rows, key=lambda item: (item["document_id"], item["chunk_index"]))
        except Exception as exc:
            raise KnowledgeBaseUnavailable("无法读取知识 Chunk。") from exc

    def list_documents(self):
        documents = {}
        for chunk in self.get_chunks():
            current = documents.setdefault(chunk["document_id"], {
                "document_id": chunk["document_id"],
                "title": chunk["title"],
                "doc_type": chunk["doc_type"],
                "source": chunk["source"],
                "document_version": chunk["document_version"],
                "knowledge_status": chunk["knowledge_status"],
                "approval_status": chunk.get("approval_status", ""),
                "original_filename": chunk.get("original_filename", ""),
                "chunk_count": 0,
            })
            if current["document_version"] != chunk["document_version"]:
                raise KnowledgeBaseUnavailable("文档索引版本不一致。")
            current["chunk_count"] += 1
        return sorted(documents.values(), key=lambda item: item["document_id"])

    def stats(self):
        documents = self.list_documents()
        return KnowledgeStats(
            self.collection_name, len(documents),
            sum(item["chunk_count"] for item in documents),
            self.embedding_model, self.persist_path)

    def search_batch(self, queries, top_k=10, doc_type=None):
        if (not isinstance(queries, (list, tuple)) or not queries
                or any(not isinstance(query, str) or not query.strip() for query in queries)):
            raise ValueError("queries 不能为空。")
        if type(top_k) is not int or not 1 <= top_k <= 20:
            raise ValueError("top_k 必须为 1 到 20 的整数。")
        if doc_type is not None and doc_type not in ALLOWED_DOCUMENT_TYPES:
            raise ValueError("doc_type 无效。")
        collection = self._require_collection()
        count = collection.count()
        if count == 0:
            return [[] for _ in queries]
        clean_queries = [query.strip() for query in queries]
        vectors = self._embed(clean_queries)
        try:
            result = collection.query(
                query_embeddings=vectors, n_results=min(top_k, count),
                where={"doc_type": {"$eq": doc_type}} if doc_type else None,
                include=["documents", "metadatas", "distances"])
            documents = result.get("documents") or []
            metadatas = result.get("metadatas") or []
            distances = result.get("distances") or []
            if not (len(documents) == len(metadatas) == len(distances) == len(clean_queries)):
                raise ValueError("invalid batch result")
            batches = []
            for query_documents, query_metadatas, query_distances in zip(
                    documents, metadatas, distances):
                if not (len(query_documents) == len(query_metadatas) == len(query_distances)):
                    raise ValueError("invalid batch rows")
                rows = []
                for content, metadata, distance in zip(
                        query_documents, query_metadatas, query_distances):
                    item = dict(metadata)
                    item["page"] = None if item.get("page") == -1 else item.get("page")
                    item.update(content=content, distance=float(distance), score=1.0 - float(distance))
                    rows.append(item)
                batches.append(rows)
            return batches
        except Exception as exc:
            raise KnowledgeBaseUnavailable("知识库检索失败。") from exc

    def search(self, query, top_k=5, doc_type=None):
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query 不能为空。")
        return self.search_batch([query], top_k, doc_type)[0]
