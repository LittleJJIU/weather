"""Read-only, bounded access to the isolated Inspection knowledge collection."""
import os
from functools import lru_cache

from ..rag import (
    InspectionKnowledgeRetriever,
    KnowledgeBaseDisabled,
    KnowledgeBaseError,
    RetrievalUnavailable,
)


class KnowledgeToolError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


@lru_cache(maxsize=1)
def get_knowledge_retriever():
    """One local model/client per process; failures are never cached."""
    return InspectionKnowledgeRetriever.from_env()


def _content_limit():
    try:
        value = int(os.getenv("INSPECTION_RAG_TOOL_CHUNK_CHARS", "1000"))
    except ValueError:
        raise KnowledgeToolError("knowledge_config_error", "知识检索配置无效，请联系管理员。")
    if not 200 <= value <= 2000:
        raise KnowledgeToolError("knowledge_config_error", "知识检索配置无效，请联系管理员。")
    return value


def search_inspection_knowledge(_context, args):
    """Search approved knowledge only; arguments were validated by the registry."""
    try:
        retriever = get_knowledge_retriever()
        hits = retriever.search(args["query"], top_k=args["top_k"])
    except KnowledgeBaseDisabled:
        raise KnowledgeToolError("knowledge_disabled", "巡检知识库未启用，无法取得项目文档依据。")
    except (KnowledgeBaseError, RetrievalUnavailable):
        raise KnowledgeToolError("knowledge_unavailable", "巡检知识库暂不可用，无法取得项目文档依据。")
    except Exception:
        raise KnowledgeToolError("knowledge_unavailable", "巡检知识库暂不可用，无法取得项目文档依据。")

    limit = _content_limit()
    chunks = []
    for hit in hits[:args["top_k"]]:
        content = hit["content"]
        truncated = len(content) > limit
        chunks.append({
            "source_id": hit["document_id"] + "#" + hit["chunk_id"],
            "chunk_id": hit["chunk_id"],
            "document_id": hit["document_id"],
            "title": hit["title"],
            "section": hit["section"],
            "page": hit["page"],
            "source": hit["source"],
            "document_version": hit["document_version"],
            "knowledge_status": hit["knowledge_status"],
            "approval_status": hit["approval_status"],
            "vector_score": hit["vector_score"],
            "rank": hit["rank"],
            "content": content[:limit],
            "content_truncated": truncated,
        })
    return {
        "success": True,
        "source": "inspection_knowledge",
        "query": args["query"],
        "found": bool(chunks),
        "code": "knowledge_found" if chunks else "knowledge_no_match",
        "returned_count": len(chunks),
        "chunks": chunks,
    }
