"""Controlled local Markdown, text and text-PDF loading for Inspection RAG."""
import hashlib
import io
import os
import re
import stat
from pathlib import Path
from typing import Iterable, Mapping

import yaml

from .knowledge_base import (
    ALLOWED_DOCUMENT_TYPES,
    DocumentSection,
    KnowledgeStatus,
    LoadedDocument,
)


class DocumentLoadError(ValueError):
    pass


class PathNotAllowedError(DocumentLoadError):
    pass


class UnsupportedDocumentError(DocumentLoadError):
    pass


class EmptyDocumentError(DocumentLoadError):
    pass


class DocumentEncodingError(DocumentLoadError):
    pass


class PdfParseError(DocumentLoadError):
    pass


class ScannedPdfError(PdfParseError):
    pass


class DocumentLoader:
    SUPPORTED_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".pdf"})
    MAX_METADATA_LINES = 100

    def __init__(self, allowed_roots: Iterable[os.PathLike], max_bytes=20 * 1024 * 1024):
        roots = tuple(Path(root).expanduser().resolve(strict=True) for root in allowed_roots)
        if not roots or max_bytes < 1:
            raise ValueError("DocumentLoader requires controlled roots and a positive size limit")
        if any(not root.is_dir() for root in roots):
            raise ValueError("Every allowed document root must be a directory")
        self.allowed_roots = roots
        self.max_bytes = int(max_bytes)

    def load(self, path, metadata_defaults=None) -> LoadedDocument:
        resolved, root = self._controlled_path(path)
        suffix = resolved.suffix.lower()
        if suffix not in self.SUPPORTED_SUFFIXES:
            raise UnsupportedDocumentError("仅支持 Markdown、TXT 和文本型 PDF。")
        try:
            size = resolved.stat().st_size
        except OSError as exc:
            raise DocumentLoadError("无法读取文档属性。") from exc
        if size == 0:
            raise EmptyDocumentError("文档为空。")
        if size > self.max_bytes:
            raise DocumentLoadError("文档超过允许的大小限制；未读取或截断原文。")

        source = resolved.relative_to(root).as_posix()
        if suffix == ".pdf":
            raw_bytes = self._read_all(resolved)
            metadata, title, raw_sections = self._load_pdf(raw_bytes, resolved.stem)
        else:
            raw_bytes = self._read_all(resolved)
            text = self._decode_text(raw_bytes)
            metadata, body = self._metadata(text) if suffix in {".md", ".markdown"} else ({}, text)
            if suffix in {".md", ".markdown"}:
                title, raw_sections = self._markdown_sections(body, resolved.stem)
            else:
                title = str(metadata.get("title") or resolved.stem)
                raw_sections = [("", None, text.strip())]

        if metadata_defaults:
            if not isinstance(metadata_defaults, Mapping):
                raise DocumentLoadError("文档默认元数据必须是键值对象。")
            metadata = dict(metadata)
            for key, value in metadata_defaults.items():
                metadata.setdefault(key, value)

        document_id = self._document_id(metadata, source)
        doc_type = self._doc_type(metadata, source)
        status = self._status(metadata)
        version = str(metadata.get("version") or hashlib.sha256(raw_bytes).hexdigest()[:16]).strip()
        allow_import = metadata.get("allow_import") is True
        common = dict(
            document_id=document_id,
            title=str(metadata.get("title") or title).strip(),
            doc_type=doc_type,
            source=source,
            original_filename=resolved.name,
            version=version,
            status=status,
        )
        sections = tuple(DocumentSection(
            **common, section=section, page=page, content=content)
            for section, page, content in raw_sections if content.strip())
        if not sections:
            raise EmptyDocumentError("文档没有可用正文。")
        return LoadedDocument(
            **common, allow_import=allow_import, sections=sections,
            metadata=dict(metadata))

    def _controlled_path(self, path):
        candidate = Path(path).expanduser()
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise DocumentLoadError("文档不存在或路径无效。") from exc
        if not resolved.is_file():
            raise DocumentLoadError("文档路径必须指向普通文件。")
        for root in self.allowed_roots:
            try:
                resolved.relative_to(root)
                return resolved, root
            except ValueError:
                continue
        raise PathNotAllowedError("文档不在允许的知识资料目录中。")

    def _read_all(self, path):
        descriptor = None
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(path, flags)
            details = os.fstat(descriptor)
            if not stat.S_ISREG(details.st_mode):
                raise DocumentLoadError("文档路径必须指向普通文件。")
            if details.st_size > self.max_bytes:
                raise DocumentLoadError("文档超过允许的大小限制；未读取或截断原文。")
            chunks, total = [], 0
            while True:
                piece = os.read(descriptor, min(1024 * 1024, self.max_bytes + 1 - total))
                if not piece:
                    break
                chunks.append(piece)
                total += len(piece)
                if total > self.max_bytes:
                    raise DocumentLoadError("文档超过允许的大小限制；未读取或截断原文。")
            data = b"".join(chunks)
        except OSError as exc:
            raise DocumentLoadError("文档读取失败。") from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)
        return data

    @staticmethod
    def _decode_text(data):
        try:
            text = data.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError as exc:
            raise DocumentEncodingError("文档不是有效 UTF-8 文本，可能存在乱码。") from exc
        if "\x00" in text:
            raise DocumentEncodingError("文本包含二进制空字符，拒绝按正文导入。")
        controls = sum(ord(char) < 32 and char not in "\n\r\t" for char in text)
        if controls > max(2, len(text) // 100):
            raise DocumentEncodingError("文本包含过多控制字符，可能存在乱码。")
        if not text.strip():
            raise EmptyDocumentError("文档为空。")
        return text

    def _metadata(self, text):
        lines = text.splitlines()
        if not lines:
            return {}, text
        start = 1 if lines[0].strip() == "---" else 0
        # Existing project drafts use YAML fields from line one followed by a
        # closing delimiter. Accept that form without treating arbitrary prose
        # before a horizontal rule as metadata.
        if start == 0 and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*\s*:.*", lines[0]):
            return {}, text
        end = next((index for index in range(start, min(len(lines), self.MAX_METADATA_LINES + start))
                    if lines[index].strip() == "---"), None)
        if end is None or end == start:
            return {}, text
        try:
            loaded = yaml.safe_load("\n".join(lines[start:end])) or {}
        except yaml.YAMLError as exc:
            raise DocumentLoadError("Markdown 元数据格式无效。") from exc
        if not isinstance(loaded, Mapping):
            raise DocumentLoadError("Markdown 元数据必须是键值对象。")
        return dict(loaded), "\n".join(lines[end + 1:]).strip()

    @staticmethod
    def _markdown_sections(text, fallback_title):
        hierarchy = []
        sections = []
        current = []
        current_section = ""
        title = fallback_title
        in_fence = False

        def flush():
            content = "\n".join(current).strip()
            if content:
                sections.append((current_section, None, content))

        for line in text.splitlines():
            if re.match(r"^\s*(```|~~~)", line):
                in_fence = not in_fence
            match = None if in_fence else re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
            if match:
                flush()
                current.clear()
                level, heading = len(match.group(1)), match.group(2).strip()
                hierarchy[level - 1:] = [heading]
                current_section = " > ".join(hierarchy)
                if level == 1 and title == fallback_title:
                    title = heading
                current.append(line.rstrip())
            else:
                current.append(line.rstrip())
        flush()
        return title, sections

    def _load_pdf(self, raw_bytes, fallback_title):
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise PdfParseError("缺少本地 pypdf 依赖，无法解析 PDF。") from exc
        try:
            reader = PdfReader(io.BytesIO(raw_bytes), strict=False)
            if reader.is_encrypted:
                raise PdfParseError("不支持加密 PDF。")
            pages = []
            for page_number, page in enumerate(reader.pages, 1):
                try:
                    text = page.extract_text()
                except Exception as exc:
                    raise PdfParseError(f"PDF 第 {page_number} 页解析失败，未返回部分结果。") from exc
                if text and text.strip():
                    pages.append((f"第 {page_number} 页", page_number, text.strip()))
        except PdfParseError:
            raise
        except Exception as exc:
            raise PdfParseError("PDF 结构无效或解析失败。") from exc
        if not pages:
            raise ScannedPdfError("PDF 没有可提取文本，可能是扫描件或空白文件；本模块不执行 OCR。")
        return {}, fallback_title, pages

    @staticmethod
    def _document_id(metadata, source):
        value = metadata.get("document_id") or metadata.get("id")
        if value is not None:
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value):
                raise DocumentLoadError("document_id/id 格式无效。")
            return value
        return "kb-" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _doc_type(metadata, source):
        value = metadata.get("doc_type")
        if value is None:
            value = next((part for part in Path(source).parts if part in ALLOWED_DOCUMENT_TYPES), None)
        if value not in ALLOWED_DOCUMENT_TYPES:
            raise DocumentLoadError("doc_type 必须是 robot、crack 或 sop。")
        return value

    @staticmethod
    def _status(metadata):
        value = metadata.get("knowledge_status") or metadata.get("status") or KnowledgeStatus.PLANNED.value
        try:
            return KnowledgeStatus(value)
        except (TypeError, ValueError) as exc:
            raise DocumentLoadError("knowledge_status 必须是 verified、experimental 或 planned。") from exc
