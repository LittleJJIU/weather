"""Administrator-only REST API for the Inspection RAG knowledge collection."""
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from app.api.v1.auth import require_admin
from app.services.inspection_agent.rag import (
    ALLOWED_DOCUMENT_TYPES,
    DocumentLoadError,
    DocumentNotApproved,
    DocumentVersionConflict,
    InspectionKnowledgeRetriever,
    KnowledgeBase,
    KnowledgeBaseDisabled,
    KnowledgeBaseError,
    KnowledgeBaseUnavailable,
    KnowledgeStatus,
    QueryValidationError,
    RetrievalUnavailable,
)


router = APIRouter(
    prefix="/agent/inspection/knowledge",
    tags=["inspection-knowledge-admin"],
    dependencies=[Depends(require_admin)],
)

_DOCUMENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,127}$")
_VERSION = re.compile(r"^[^\x00-\x1f\x7f]{1,100}$")
_UPLOAD_DIRECTORY = "_admin_uploads"


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    top_k: int = Field(3, ge=1, le=5)


class ReindexRequest(BaseModel):
    expected_version: Optional[str] = Field(None, max_length=100)


@lru_cache(maxsize=1)
def get_knowledge_base():
    return KnowledgeBase.from_env()


def get_retriever(knowledge_base=Depends(get_knowledge_base)):
    retriever = InspectionKnowledgeRetriever(knowledge_base)
    try:
        yield retriever
    finally:
        retriever.close()


def _document_root():
    backend_root = Path(__file__).resolve().parents[3]
    default = backend_root.parents[1] / "docs" / "knowledge"
    return KnowledgeBase._configured_path(
        os.getenv("INSPECTION_RAG_DOCUMENT_ROOT"), default, backend_root)


def _upload_limit():
    try:
        value = int(os.getenv("INSPECTION_RAG_UPLOAD_MAX_BYTES", str(10 * 1024 * 1024)))
    except ValueError as exc:
        raise KnowledgeBaseUnavailable("知识文档上传大小配置无效。") from exc
    if not 1 <= value <= 100 * 1024 * 1024:
        raise KnowledgeBaseUnavailable("知识文档上传大小配置超出安全范围。")
    return value


class UploadStorage:
    """Private controlled originals; never mounted as a static directory."""

    def __init__(self, root=None):
        self.root = Path(root or _document_root()).resolve(strict=True)
        self.upload_root = self.root / _UPLOAD_DIRECTORY
        self.staging_root = self.upload_root / ".staging"
        self.manifest_root = self.upload_root / ".manifests"
        self.lock_root = self.upload_root / ".locks"
        for directory in (self.upload_root, self.staging_root,
                          self.manifest_root, self.lock_root):
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if directory.is_symlink() or not directory.is_dir():
                raise KnowledgeBaseUnavailable("知识文档上传目录不安全。")
            directory.chmod(0o700)

    @staticmethod
    def validate_filename(filename):
        if (not isinstance(filename, str) or not filename.strip()
                or filename != Path(filename).name or "/" in filename or "\\" in filename
                or "\x00" in filename):
            raise HTTPException(status_code=400, detail="上传文件名无效。")
        suffix = Path(filename).suffix.lower()
        if suffix not in {".md", ".markdown", ".txt", ".pdf"}:
            raise HTTPException(status_code=415, detail="仅支持 Markdown、TXT 和文本型 PDF。")
        return suffix

    async def receive(self, upload, limit):
        suffix = self.validate_filename(upload.filename)
        descriptor, raw_path = tempfile.mkstemp(
            prefix="incoming-", suffix=suffix, dir=self.staging_root)
        path = Path(raw_path)
        total = 0
        try:
            os.fchmod(descriptor, 0o600)
            while True:
                piece = await upload.read(min(1024 * 1024, limit + 1 - total))
                if not piece:
                    break
                total += len(piece)
                if total > limit:
                    raise HTTPException(status_code=413, detail="上传文档超过大小限制。")
                view = memoryview(piece)
                while view:
                    written = os.write(descriptor, view)
                    if written < 1:
                        raise OSError("short upload write")
                    view = view[written:]
            os.fsync(descriptor)
            if total == 0:
                raise HTTPException(status_code=400, detail="上传文档为空。")
            return path, suffix
        except Exception:
            path.unlink(missing_ok=True)
            raise
        finally:
            os.close(descriptor)
            await upload.close()

    @staticmethod
    def _key(document_id):
        return hashlib.sha256(document_id.encode("utf-8")).hexdigest()

    def manifest_path(self, document_id):
        return self.manifest_root / (self._key(document_id) + ".json")

    def read_manifest(self, document_id):
        path = self.manifest_path(document_id)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KnowledgeBaseUnavailable("上传文档清单损坏。") from exc
        if data.get("document_id") != document_id:
            raise KnowledgeBaseUnavailable("上传文档清单身份不一致。")
        return data

    def _write_manifest(self, document_id, data):
        target = self.manifest_path(document_id)
        descriptor, raw_path = tempfile.mkstemp(
            prefix="manifest-", suffix=".tmp", dir=self.manifest_root)
        path = Path(raw_path)
        try:
            os.fchmod(descriptor, 0o600)
            payload = json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")
            view = memoryview(payload)
            while view:
                written = os.write(descriptor, view)
                if written < 1:
                    raise OSError("short manifest write")
                view = view[written:]
            os.fsync(descriptor)
            os.close(descriptor)
            descriptor = -1
            os.replace(path, target)
        finally:
            if descriptor >= 0:
                os.close(descriptor)
            path.unlink(missing_ok=True)

    @contextmanager
    def document_guard(self, document_id):
        import fcntl
        key = self._key(document_id)
        with (self.lock_root / (key + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    @contextmanager
    def install(self, staging, suffix, document_id, original_filename, metadata_defaults):
        key = self._key(document_id)
        final = self.upload_root / (key + suffix)
        backup = self.staging_root / (key + ".backup")
        manifest = self.manifest_path(document_id)
        manifest_backup = self.staging_root / (key + ".manifest.backup")
        with self.document_guard(document_id):
            old_manifest = self.read_manifest(document_id)
            previous = final
            if old_manifest:
                stored_name = old_manifest.get("stored_name")
                if not isinstance(stored_name, str) or Path(stored_name).name != stored_name:
                    raise KnowledgeBaseUnavailable("上传文档清单路径无效。")
                previous = self.upload_root / stored_name
            if previous.is_symlink():
                raise KnowledgeBaseUnavailable("上传文档存储不允许符号链接。")
            if previous != final and final.exists():
                raise KnowledgeBaseUnavailable("上传文档存储存在冲突文件。")
            had_file, had_manifest = previous.exists(), manifest.exists()
            file_backed = manifest_backed = final_installed = manifest_written = False
            try:
                if had_file:
                    os.replace(previous, backup)
                    file_backed = True
                if had_manifest:
                    os.replace(manifest, manifest_backup)
                    manifest_backed = True
                os.replace(staging, final)
                final_installed = True
                self._write_manifest(document_id, {
                    "document_id": document_id,
                    "original_filename": original_filename,
                    "stored_name": final.name,
                    "metadata_defaults": metadata_defaults,
                })
                manifest_written = True
                yield final
            except Exception:
                if final_installed:
                    final.unlink(missing_ok=True)
                if manifest_written or manifest_backed:
                    manifest.unlink(missing_ok=True)
                if file_backed and backup.exists():
                    os.replace(backup, previous)
                if manifest_backed and manifest_backup.exists():
                    os.replace(manifest_backup, manifest)
                raise
            else:
                backup.unlink(missing_ok=True)
                manifest_backup.unlink(missing_ok=True)
            finally:
                staging.unlink(missing_ok=True)

    def uploaded_path(self, document_id):
        manifest = self.read_manifest(document_id)
        if not manifest:
            return None, None
        stored_name = manifest.get("stored_name")
        if not isinstance(stored_name, str) or Path(stored_name).name != stored_name:
            raise KnowledgeBaseUnavailable("上传文档清单路径无效。")
        path = (self.upload_root / stored_name).resolve(strict=False)
        try:
            path.relative_to(self.upload_root)
        except ValueError as exc:
            raise KnowledgeBaseUnavailable("上传文档清单路径越界。") from exc
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError("已保存的原始文档不存在。")
        return path, manifest

    def remove_uploaded(self, document_id):
        path, _ = self.uploaded_path(document_id)
        if path is None:
            return
        path.unlink()
        self.manifest_path(document_id).unlink(missing_ok=True)


def get_upload_storage():
    return UploadStorage()


def _metadata_defaults(filename, doc_type, document_id, document_version,
                       knowledge_status, allow_import, approval_status, title):
    if doc_type not in ALLOWED_DOCUMENT_TYPES:
        raise HTTPException(status_code=422, detail="doc_type 必须是 robot、crack 或 sop。")
    identity = document_id or (
        "kb-upload-" + hashlib.sha256(
            (doc_type + "\0" + filename.strip().casefold()).encode("utf-8")).hexdigest()[:24])
    if not _DOCUMENT_ID.fullmatch(identity):
        raise HTTPException(status_code=422, detail="document_id 格式无效。")
    version = document_version or "1.0-draft"
    if not _VERSION.fullmatch(version):
        raise HTTPException(status_code=422, detail="document_version 格式无效。")
    if knowledge_status not in {item.value for item in KnowledgeStatus}:
        raise HTTPException(status_code=422, detail="knowledge_status 格式无效。")
    if len(approval_status) > 500 or (title is not None and not 1 <= len(title.strip()) <= 200):
        raise HTTPException(status_code=422, detail="文档元数据长度无效。")
    values = {
        "document_id": identity,
        "doc_type": doc_type,
        "version": version,
        "knowledge_status": knowledge_status,
        "allow_import": allow_import,
        "approval_status": approval_status,
    }
    if title:
        values["title"] = title.strip()
    return values


def _validate_expected_version(value):
    if value is not None and not _VERSION.fullmatch(value):
        raise HTTPException(status_code=422, detail="expected_version 格式无效。")


def _sop_approved(value):
    normalized = str(value or "").strip().lower()
    if any(word in normalized for word in (
            "未审批", "未批准", "待审核", "草案", "draft", "unapproved", "pending")):
        return False
    return any(word in normalized for word in ("已审批", "已批准", "approved"))


def _validate_prepared(prepared):
    document = prepared.document
    approval = str(document.metadata.get("approval_status") or
                   document.metadata.get("review_status") or "")
    if (not _DOCUMENT_ID.fullmatch(document.document_id)
            or not _VERSION.fullmatch(document.version)
            or not 1 <= len(document.title) <= 200
            or len(approval) > 500):
        raise HTTPException(status_code=422, detail="文档元数据格式或长度无效。")
    return approval


def _raise_api_error(exc):
    if isinstance(exc, DocumentVersionConflict):
        raise HTTPException(status_code=409, detail="文档版本冲突，请刷新后重试。")
    if isinstance(exc, DocumentNotApproved):
        raise HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, (DocumentLoadError, QueryValidationError, ValueError)):
        raise HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, (KnowledgeBaseDisabled, KnowledgeBaseUnavailable, RetrievalUnavailable)):
        raise HTTPException(status_code=503, detail=str(exc) or "知识库服务不可用。")
    raise HTTPException(status_code=500, detail="知识库操作失败。")


@router.post("/documents/upload")
async def upload_document(
    file: UploadFile = File(...),
    doc_type: str = Form(...),
    expected_version: Optional[str] = Form(None),
    document_id: Optional[str] = Form(None),
    document_version: Optional[str] = Form(None),
    knowledge_status: str = Form("planned"),
    allow_import: bool = Form(False),
    approval_status: str = Form("未审批"),
    title: Optional[str] = Form(None),
    knowledge_base=Depends(get_knowledge_base),
    storage=Depends(get_upload_storage),
):
    staging = None
    try:
        requested_document_id = document_id
        requested_document_version = document_version
        _validate_expected_version(expected_version)
        staging, suffix = await storage.receive(file, _upload_limit())
        defaults = _metadata_defaults(
            file.filename, doc_type, document_id, document_version,
            knowledge_status, allow_import, approval_status, title)
        prepared = knowledge_base.prepare_for_import(staging, metadata_defaults=defaults)
        approval = _validate_prepared(prepared)
        document_id = prepared.document.document_id
        if prepared.document.doc_type != doc_type:
            raise HTTPException(status_code=422, detail="表单 doc_type 与文档元数据不一致。")
        if document_id is not None and not _DOCUMENT_ID.fullmatch(document_id):
            raise HTTPException(status_code=422, detail="文档中的 document_id 格式无效。")
        if requested_document_id is not None and document_id != requested_document_id:
            raise HTTPException(status_code=422, detail="表单 document_id 与文档元数据不一致。")
        if (requested_document_version is not None
                and prepared.document.version != requested_document_version):
            raise HTTPException(status_code=422, detail="表单 document_version 与文档元数据不一致。")
        defaults["document_id"] = document_id
        with storage.install(staging, suffix, document_id, file.filename, defaults) as final:
            result = knowledge_base.import_file(
                final, expected_version=expected_version, metadata_defaults=defaults)
        response = {
            "document_id": result.document_id,
            "document_version": result.document_version,
            "action": result.action,
            "chunk_count": result.chunk_count,
        }
        approval = approval or str(defaults.get("approval_status") or "")
        if doc_type == "sop" and not _sop_approved(approval):
            response["approval_warning"] = "该 SOP 尚未正式批准，不能作为已生效的现场安全规程。"
        return response
    except HTTPException:
        raise
    except (KnowledgeBaseError, DocumentLoadError, ValueError) as exc:
        _raise_api_error(exc)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


@router.get("/documents")
def list_documents(knowledge_base=Depends(get_knowledge_base)):
    try:
        return {"documents": knowledge_base.list_documents()}
    except KnowledgeBaseError as exc:
        _raise_api_error(exc)


def _find_document(knowledge_base, document_id):
    if not _DOCUMENT_ID.fullmatch(document_id):
        raise HTTPException(status_code=404, detail="知识文档不存在。")
    document = next((item for item in knowledge_base.list_documents()
                     if item["document_id"] == document_id), None)
    if document is None:
        raise HTTPException(status_code=404, detail="知识文档不存在。")
    return document


@router.get("/documents/{document_id}")
def get_document(document_id: str, knowledge_base=Depends(get_knowledge_base)):
    try:
        return _find_document(knowledge_base, document_id)
    except HTTPException:
        raise
    except KnowledgeBaseError as exc:
        _raise_api_error(exc)


@router.get("/documents/{document_id}/chunks")
def get_document_chunks(
    document_id: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    knowledge_base=Depends(get_knowledge_base),
):
    try:
        _find_document(knowledge_base, document_id)
        chunks = knowledge_base.get_chunks(document_id)
        public = [{key: item.get(key) for key in (
            "document_id", "chunk_id", "chunk_index", "section", "page",
            "content", "document_version")} for item in chunks[offset:offset + limit]]
        return {"chunks": public, "total": len(chunks), "offset": offset, "limit": limit}
    except HTTPException:
        raise
    except KnowledgeBaseError as exc:
        _raise_api_error(exc)


@router.delete("/documents/{document_id}")
def delete_document(
    document_id: str,
    knowledge_base=Depends(get_knowledge_base),
    storage=Depends(get_upload_storage),
):
    try:
        with storage.document_guard(document_id):
            _find_document(knowledge_base, document_id)
            deleted = knowledge_base.delete_document(document_id)
            # Source cleanup is deliberately after a successful index deletion.
            storage.remove_uploaded(document_id)
        return {"document_id": document_id, "deleted_chunks": deleted}
    except HTTPException:
        raise
    except FileNotFoundError:
        # The requested index deletion succeeded. Report the source discrepancy
        # instead of pretending the complete lifecycle succeeded.
        raise HTTPException(status_code=409, detail="索引已删除，但上传原件不存在，请检查存储。")
    except OSError:
        raise HTTPException(status_code=409, detail="索引已删除，但上传原件清理失败，请检查存储。")
    except KnowledgeBaseError as exc:
        _raise_api_error(exc)


@router.post("/documents/{document_id}/reindex")
def reindex_document(
    document_id: str,
    body: ReindexRequest,
    knowledge_base=Depends(get_knowledge_base),
    storage=Depends(get_upload_storage),
):
    try:
        _validate_expected_version(body.expected_version)
        with storage.document_guard(document_id):
            document = _find_document(knowledge_base, document_id)
            source, manifest = storage.uploaded_path(document_id)
            defaults = manifest["metadata_defaults"] if manifest else None
            if source is None:
                source = (_document_root() / document["source"]).resolve(strict=True)
            prepared = knowledge_base.prepare_for_import(source, metadata_defaults=defaults)
            _validate_prepared(prepared)
            if prepared.document.document_id != document_id:
                raise KnowledgeBaseUnavailable("重建后的原始文档身份与索引不一致。")
            result = knowledge_base.import_prepared(
                prepared, force=True, expected_version=body.expected_version)
        if result.document_id != document_id:
            raise KnowledgeBaseUnavailable("重建后的文档身份发生变化，已拒绝结果。")
        return {
            "document_id": result.document_id,
            "document_version": result.document_version,
            "action": result.action,
            "chunk_count": result.chunk_count,
        }
    except HTTPException:
        raise
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="原始文档不存在，无法重建索引。")
    except (KnowledgeBaseError, DocumentLoadError, ValueError) as exc:
        _raise_api_error(exc)


@router.post("/search")
def search_knowledge(body: SearchRequest, retriever=Depends(get_retriever)):
    try:
        results = retriever.search(body.query, body.top_k)
        public = [{key: item.get(key) for key in (
            "document_id", "chunk_id", "title", "section", "content",
            "vector_score", "rank")} for item in results]
        return {
            "results": public,
            "count": len(public),
            "rewrite_enabled": retriever.config.rewrite_enabled,
            "rerank_enabled": retriever.config.rerank_enabled,
        }
    except (RetrievalUnavailable, QueryValidationError) as exc:
        _raise_api_error(exc)


@router.get("/stats")
def knowledge_stats(knowledge_base=Depends(get_knowledge_base)):
    try:
        stats = knowledge_base.stats()
        return {
            "collection_name": stats.collection_name,
            "document_count": stats.document_count,
            "chunk_count": stats.chunk_count,
            "embedding_model": stats.embedding_model,
            "status": "available",
        }
    except KnowledgeBaseError as exc:
        _raise_api_error(exc)
