"""Structure-aware chunking for Chinese Inspection knowledge documents."""
import hashlib
import re
from dataclasses import dataclass

from .knowledge_base import KnowledgeChunk, LoadedDocument


@dataclass(frozen=True)
class ChunkerConfig:
    target_chars: int = 400
    overlap_chars: int = 60
    max_chars: int = 700

    def __post_init__(self):
        if (not 100 <= self.target_chars <= 2000
                or not 0 <= self.overlap_chars < self.target_chars
                or not self.target_chars <= self.max_chars <= 4000):
            raise ValueError("Invalid RAG chunk configuration")


@dataclass(frozen=True)
class _Unit:
    text: str
    protected: bool = False


class StructuredChunker:
    SAFETY = re.compile(r"警告|注意|危险|安全|禁止|不得|必须|严禁|重要声明")
    ORDERED = re.compile(r"^\s*(?:\d+[.)、]|[一二三四五六七八九十]+[、.])\s+", re.M)

    def __init__(self, config=None):
        self.config = config or ChunkerConfig()

    def chunk(self, document: LoadedDocument):
        chunks = []
        document_index = 0
        for part in document.sections:
            texts = self._chunk_section(part.content)
            for content, overlap in texts:
                chunk_id = self._chunk_id(document, part, document_index, content)
                chunks.append(KnowledgeChunk(
                    document_id=document.document_id,
                    chunk_id=chunk_id,
                    title=document.title,
                    doc_type=document.doc_type,
                    source=document.source,
                    original_filename=document.original_filename,
                    section=part.section,
                    page=part.page,
                    content=content,
                    version=document.version,
                    status=document.status,
                    chunk_index=document_index,
                    overlap_chars=overlap,
                    approval_status=str(
                        document.metadata.get("approval_status")
                        or document.metadata.get("review_status") or "").strip(),
                ))
                document_index += 1
        return chunks

    def _chunk_section(self, text):
        units = []
        raw_blocks = self._blocks(text)
        blocks = []
        index = 0
        while index < len(raw_blocks):
            block = raw_blocks[index]
            if (re.fullmatch(r"#{1,6}\s+[^\n]+", block)
                    and index + 1 < len(raw_blocks)):
                block = self._join(block, raw_blocks[index + 1])
                index += 1
            blocks.append(block)
            index += 1
        merged_blocks = []
        for block in blocks:
            if (merged_blocks and self.ORDERED.match(block)
                    and self.ORDERED.match(merged_blocks[-1])):
                merged_blocks[-1] = self._join(merged_blocks[-1], block)
            else:
                merged_blocks.append(block)
        for block in merged_blocks:
            protected = self._protected(block)
            for piece in self._safe_split(block, protected):
                units.append(_Unit(piece, protected))
        if not units:
            return []

        output = []
        current = ""
        current_protected = False
        pending_overlap = ""
        current_overlap = 0

        def flush():
            nonlocal current, current_protected, pending_overlap, current_overlap
            if not current.strip():
                return
            content = current.strip()
            output.append((content, current_overlap))
            pending_overlap = "" if current_protected else self._overlap_tail(content)
            current = ""
            current_protected = False
            current_overlap = 0

        def start(unit_text):
            nonlocal current, current_overlap, pending_overlap
            room = self.config.max_chars - len(unit_text) - 2
            prefix = pending_overlap[-max(0, room):] if room > 0 else ""
            current = self._join(prefix, unit_text)
            current_overlap = len(prefix)
            pending_overlap = ""

        for unit in units:
            if unit.protected:
                flush()
                current, current_protected, pending_overlap, current_overlap = unit.text, True, "", 0
                flush()
                continue
            if not current:
                start(unit.text)
                continue
            candidate = self._join(current, unit.text)
            if len(candidate) > self.config.target_chars:
                flush()
                start(unit.text)
            else:
                current = candidate
        flush()
        return output

    @staticmethod
    def _join(left, right):
        return (left.rstrip() + "\n\n" + right.lstrip()).strip() if left else right.strip()

    def _blocks(self, text):
        blocks, current = [], []
        in_fence = False
        for line in text.splitlines():
            fence = bool(re.match(r"^\s*(```|~~~)", line))
            if not in_fence and not line.strip():
                if current:
                    blocks.append("\n".join(current).strip())
                    current = []
                continue
            current.append(line.rstrip())
            if fence:
                in_fence = not in_fence
        if current:
            blocks.append("\n".join(current).strip())
        return [block for block in blocks if block]

    def _protected(self, block):
        stripped = block.lstrip()
        return bool(
            self.SAFETY.search(block)
            or self.ORDERED.search(block)
            or re.search(r"^\s*(```|~~~)", block, re.M)
            or stripped.startswith(("```", "~~~", "|", ">", "- ", "* ", "+ "))
        )

    def _safe_split(self, text, protected):
        if len(text) <= self.config.max_chars:
            return [text.strip()]
        if protected and self.ORDERED.search(text):
            steps = self._ordered_steps(text)
            if len(steps) > 1:
                return self._pack_atomic(steps)
        return self._split_sentences(text)

    def _ordered_steps(self, text):
        matches = list(self.ORDERED.finditer(text))
        if not matches:
            return [text]
        prefix = text[:matches[0].start()].strip()
        steps = [text[match.start():(matches[index + 1].start() if index + 1 < len(matches) else len(text))].strip()
                 for index, match in enumerate(matches)]
        if prefix:
            steps[0] = prefix + "\n" + steps[0]
        return steps

    def _pack_atomic(self, items):
        output, current = [], ""
        for item in items:
            if len(item) > self.config.max_chars:
                if current:
                    output.append(current)
                    current = ""
                output.extend(self._split_sentences(item))
                continue
            candidate = self._join(current, item)
            if current and len(candidate) > self.config.max_chars:
                output.append(current)
                current = item
            else:
                current = candidate
        if current:
            output.append(current)
        return output

    def _split_sentences(self, text):
        sentences = [item for item in re.split(r"(?<=[。！？；!?;])|(?<=\n)", text) if item]
        output, current = [], ""
        for sentence in sentences:
            while len(sentence) > self.config.max_chars:
                if current:
                    output.append(current.strip())
                    current = ""
                output.append(sentence[:self.config.max_chars].strip())
                sentence = sentence[self.config.max_chars:]
            candidate = current + sentence
            if current and len(candidate) > self.config.target_chars:
                output.append(current.strip())
                current = sentence
            else:
                current = candidate
        if current.strip():
            output.append(current.strip())
        return output

    def _overlap_tail(self, text):
        size = min(self.config.overlap_chars, len(text))
        if not size:
            return ""
        start = len(text) - size
        boundary = max(text.rfind(mark, max(0, start - 30), start + 1) for mark in "。！？\n")
        return text[boundary + 1:] if boundary >= 0 and len(text) - boundary - 1 <= size + 30 else text[start:]

    @staticmethod
    def _chunk_id(document, part, index, content):
        raw = "\x1f".join((document.document_id, document.version, part.section,
                            str(part.page or ""), str(index), content))
        return "chunk-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()
