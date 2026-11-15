"""Explicit local importer for approved Inspection RAG documents.

Examples:
  PYTHONPATH=. python scripts/admin/import_inspection_knowledge.py --file ../../docs/knowledge/robot/guide.md --dry-run
  PYTHONPATH=. python scripts/admin/import_inspection_knowledge.py --directory ../../docs/knowledge/crack
  PYTHONPATH=. python scripts/admin/import_inspection_knowledge.py --file FILE --rebuild --stats

No directory is scanned unless it is explicitly supplied. Vector data is saved
under INSPECTION_CHROMA_PATH, separately from the source documents.
"""
import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv


BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
load_dotenv(BACKEND_ROOT / ".env")

from app.services.inspection_agent.rag import (  # noqa: E402
    ALLOWED_DOCUMENT_TYPES,
    ChunkerConfig,
    DocumentLoader,
    KnowledgeBase,
    KnowledgeBaseError,
    StructuredChunker,
)


def configured_document_root():
    value = os.getenv("INSPECTION_RAG_DOCUMENT_ROOT")
    default = BACKEND_ROOT.parents[1] / "docs" / "knowledge"
    return KnowledgeBase._configured_path(value, default, BACKEND_ROOT)


def preparation_base(root):
    return KnowledgeBase(
        DocumentLoader([root]),
        StructuredChunker(ChunkerConfig(
            target_chars=int(os.getenv("INSPECTION_RAG_CHUNK_SIZE", "400")),
            overlap_chars=int(os.getenv("INSPECTION_RAG_CHUNK_OVERLAP", "60")),
            max_chars=int(os.getenv("INSPECTION_RAG_CHUNK_MAX", "700")),
        )))


def collect_paths(root, files, directories):
    paths = []
    for value in files:
        paths.append(Path(value))
    for value in directories:
        directory = Path(value).expanduser().resolve(strict=True)
        try:
            directory.relative_to(root)
        except ValueError as exc:
            raise ValueError("导入目录不在 INSPECTION_RAG_DOCUMENT_ROOT 中。") from exc
        if not directory.is_dir():
            raise ValueError("--directory 必须指向目录。")
        for path in directory.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in DocumentLoader.SUPPORTED_SUFFIXES:
                continue
            relative = path.resolve().relative_to(root)
            # README and other control files describe the repository but are
            # not robot/crack/sop knowledge documents.
            if relative.parts and relative.parts[0] in ALLOWED_DOCUMENT_TYPES:
                paths.append(path)
    unique = {path.expanduser().resolve(strict=True): None for path in paths}
    return sorted(unique, key=lambda path: str(path))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", action="append", default=[], help="受控目录中的单个知识文件；可重复")
    parser.add_argument("--directory", action="append", default=[], help="显式扫描的受控知识子目录；可重复")
    parser.add_argument("--dry-run", action="store_true", help="只解析和切块，不打开或写入 ChromaDB")
    parser.add_argument("--rebuild", action="store_true", help="对指定输入重新生成向量并覆盖其 Chunk")
    parser.add_argument("--stats", action="store_true", help="显示导入后的文档和 Chunk 统计")
    args = parser.parse_args(argv)
    if not args.file and not args.directory and not args.stats:
        parser.error("至少指定 --file、--directory 或 --stats")
    if args.rebuild and args.dry_run:
        parser.error("--rebuild 与 --dry-run 不能同时使用")

    try:
        root = configured_document_root()
        paths = collect_paths(root, args.file, args.directory)
        if args.dry_run:
            base = preparation_base(root)
            total = 0
            for path in paths:
                prepared = base.prepare(path)
                total += len(prepared.chunks)
                print(f"DRY-RUN {prepared.document.document_id} status={prepared.document.status.value} "
                      f"approved={prepared.document.import_allowed} chunks={len(prepared.chunks)} "
                      f"source={prepared.document.source}")
            print(f"DRY-RUN documents={len(paths)} chunks={total}; ChromaDB 未打开、未写入。")
            return 0

        base = KnowledgeBase.from_env()
        imported = 0
        for path in paths:
            result = base.import_file(path, force=args.rebuild)
            imported += result.chunk_count if result.action != "unchanged" else 0
            print(f"{result.action.upper()} {result.document_id} version={result.document_version} "
                  f"chunks={result.chunk_count} previous={result.previous_chunks}")
        if args.stats or paths:
            stats = base.stats()
            print(f"STATS collection={stats.collection_name} documents={stats.document_count} "
                  f"chunks={stats.chunk_count} embedding={stats.embedding_model} "
                  f"path={stats.persist_path}")
        print(f"本次写入或重建 Chunk 数：{imported}")
        return 0
    except (KnowledgeBaseError, ValueError, OSError):
        print("导入未完成：请检查文档审批状态、RAG 配置、Embedding 模型和受控路径；未输出原文或内部异常。",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
