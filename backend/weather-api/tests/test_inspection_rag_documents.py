import tempfile
import unittest
from pathlib import Path

from app.services.inspection_agent.rag import (
    ChunkerConfig,
    DocumentEncodingError,
    DocumentLoadError,
    DocumentLoader,
    EmptyDocumentError,
    KnowledgeBase,
    KnowledgeStatus,
    PathNotAllowedError,
    PdfParseError,
    ScannedPdfError,
    StructuredChunker,
)


def minimal_pdf(page_texts):
    """Build a tiny text PDF without adding a test-only PDF writer dependency."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        None,
    ]
    page_ids = []
    for text in page_texts:
        page_id = len(objects) + 1
        content_id = page_id + 2
        page_ids.append(page_id)
        objects.extend([
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 {page_id + 1} 0 R >> >> /Contents {content_id} 0 R >>".encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            None,
        ])
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("ascii")
        objects[-1] = b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
    objects[1] = b"<< /Type /Pages /Kids [" + b" ".join(f"{item} 0 R".encode() for item in page_ids) + b"] /Count " + str(len(page_ids)).encode() + b" >>"
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(output)


class DocumentLoaderTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="inspection-rag-loader-")
        self.root = Path(self.temp.name)
        for folder in ("robot", "crack", "sop"):
            (self.root / folder).mkdir()
        self.loader = DocumentLoader([self.root])

    def tearDown(self):
        self.temp.cleanup()

    def write(self, relative, content, binary=False):
        path = self.root / relative
        path.write_bytes(content if binary else content.encode("utf-8"))
        return path

    def test_markdown_title_hierarchy_body_and_conservative_status(self):
        path = self.write("robot/guide.md", """---
id: kb-guide
version: '1.2'
knowledge_status: experimental
---
# Go1 指南
导言正文。

## 网络
网络正文。

### 检查
检查正文。
""")
        document = self.loader.load(path)
        self.assertEqual(document.document_id, "kb-guide")
        self.assertEqual(document.title, "Go1 指南")
        self.assertEqual(document.doc_type, "robot")
        self.assertEqual(document.status, KnowledgeStatus.EXPERIMENTAL)
        self.assertFalse(document.import_allowed)
        self.assertEqual([part.section for part in document.sections],
                         ["Go1 指南", "Go1 指南 > 网络", "Go1 指南 > 网络 > 检查"])
        self.assertIn("## 网络", document.sections[1].content)

    def test_txt_content_and_documents_do_not_mix(self):
        first = self.loader.load(self.write("crack/first.txt", "第一份中文资料。"))
        second = self.loader.load(self.write("crack/second.txt", "第二份完全不同的资料。"))
        self.assertNotEqual(first.document_id, second.document_id)
        self.assertNotEqual(first.source, second.source)
        self.assertNotIn("第二份", first.sections[0].content)
        self.assertNotIn("第一份", second.sections[0].content)

    def test_pdf_keeps_actual_page_numbers(self):
        path = self.write("robot/manual.pdf", minimal_pdf(["First PDF page", "Second PDF page"]), binary=True)
        document = self.loader.load(path)
        self.assertEqual([part.page for part in document.sections], [1, 2])
        self.assertIn("First PDF page", document.sections[0].content)
        self.assertIn("Second PDF page", document.sections[1].content)
        chunks = StructuredChunker().chunk(document)
        self.assertEqual([chunk.page for chunk in chunks], [1, 2])

    def test_only_explicitly_verified_documents_are_importable(self):
        approved = self.loader.load(self.write("robot/approved.md", """---
id: approved
knowledge_status: verified
allow_import: true
---
# 已审核资料
可复核正文。
"""))
        planned = self.loader.load(self.write("robot/planned.md", "# 待审核资料\n正文。"))
        self.assertTrue(approved.import_allowed)
        self.assertFalse(planned.import_allowed)
        KnowledgeBase(self.loader, StructuredChunker()).prepare_for_import(
            self.root / "robot" / "approved.md")
        with self.assertRaises(ValueError):
            KnowledgeBase(self.loader, StructuredChunker()).prepare_for_import(
                self.root / "robot" / "planned.md")

    def test_empty_scanned_invalid_encoding_and_outside_path_are_explicit(self):
        with self.assertRaises(EmptyDocumentError):
            self.loader.load(self.write("sop/empty.md", ""))
        with self.assertRaises(DocumentEncodingError):
            self.loader.load(self.write("sop/bad.txt", b"\xff\xfe\x00", binary=True))
        blank = minimal_pdf([""])
        with self.assertRaises(ScannedPdfError):
            self.loader.load(self.write("sop/scanned.pdf", blank, binary=True))
        with self.assertLogs("pypdf", level="WARNING"):
            with self.assertRaises(PdfParseError):
                self.loader.load(self.write("sop/broken.pdf", b"not a pdf", binary=True))
        too_large = self.write("sop/large.txt", "完整原文不能被静默截断。")
        with self.assertRaises(DocumentLoadError):
            DocumentLoader([self.root], max_bytes=8).load(too_large)
        outside = Path(self.temp.name).parent / "outside-rag.txt"
        outside.write_text("outside", encoding="utf-8")
        try:
            with self.assertRaises(PathNotAllowedError):
                self.loader.load(outside)
        finally:
            outside.unlink()


class StructuredChunkerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="inspection-rag-chunker-")
        self.root = Path(self.temp.name)
        for folder in ("robot", "crack", "sop"):
            (self.root / folder).mkdir()
        self.loader = DocumentLoader([self.root])
        self.chunker = StructuredChunker(ChunkerConfig(target_chars=300, overlap_chars=60, max_chars=500))

    def tearDown(self):
        self.temp.cleanup()

    def load(self, relative, text):
        path = self.root / relative
        path.write_text(text, encoding="utf-8")
        return self.loader.load(path)

    def test_chinese_paragraphs_overlap_and_metadata_are_complete(self):
        paragraph = "裂缝识别结果需要结合人工复核，像素宽度不能直接换算为毫米。" * 9
        document = self.load("crack/chinese.md", "# 裂缝说明\n\n" + paragraph + "\n\n" + paragraph)
        chunks = self.chunker.chunk(document)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertNotEqual(chunks[0].content.strip(), "# 裂缝说明")
        self.assertTrue(any(chunk.overlap_chars > 0 for chunk in chunks[1:]))
        for index, chunk in enumerate(chunks):
            self.assertEqual(chunk.document_id, document.document_id)
            self.assertEqual(chunk.chunk_index, index)
            self.assertTrue(chunk.chunk_id.startswith("chunk-"))
            self.assertEqual(chunk.title, "裂缝说明")
            self.assertEqual(chunk.section, "裂缝说明")
            self.assertEqual(chunk.source, "crack/chinese.md")
            self.assertEqual(chunk.original_filename, "chinese.md")
            self.assertEqual(chunk.doc_type, "crack")
            self.assertEqual(chunk.version, document.version)
            self.assertEqual(chunk.status, KnowledgeStatus.PLANNED)
            self.assertIsNone(chunk.page)
            self.assertLessEqual(len(chunk.content), 500)

    def test_sop_ordered_steps_and_safety_warning_stay_whole(self):
        steps = "\n".join([
            "1. 检查现场人员和设备状态。",
            "",
            "2. 确认当前只运行模拟巡检。",
            "",
            "3. 记录任务结果并由人工复核。",
        ])
        text = "# SOP\n\n> 重要安全警告：不得由 RAG 直接控制机器狗运动。\n\n" + steps
        chunks = self.chunker.chunk(self.load("sop/process.md", text))
        self.assertTrue(any("重要安全警告" in chunk.content for chunk in chunks))
        step_chunk = next(chunk for chunk in chunks if "1. 检查" in chunk.content)
        self.assertIn("2. 确认", step_chunk.content)
        self.assertIn("3. 记录", step_chunk.content)
        self.assertEqual(step_chunk.overlap_chars, 0)

    def test_long_unpunctuated_paragraph_is_safely_bounded(self):
        document = self.load("robot/long.txt", "长" * 1301)
        chunks = self.chunker.chunk(document)
        restored = chunks[0].content + "".join(
            chunk.content[chunk.overlap_chars:].lstrip() for chunk in chunks[1:])
        self.assertEqual(restored, "长" * 1301)
        self.assertTrue(all(0 < len(chunk.content) <= 500 for chunk in chunks))

    def test_pipeline_never_combines_different_documents(self):
        first_path = self.root / "robot" / "a.txt"
        first_path.write_text("甲资料" * 100, encoding="utf-8")
        first = KnowledgeBase(self.loader, self.chunker).prepare(first_path)
        second_path = self.root / "robot" / "b.txt"
        second_path.write_text("乙资料" * 100, encoding="utf-8")
        second = KnowledgeBase(self.loader, self.chunker).prepare(second_path)
        self.assertTrue(all("乙资料" not in chunk.content for chunk in first.chunks))
        self.assertTrue(all("甲资料" not in chunk.content for chunk in second.chunks))
        self.assertTrue(set(chunk.document_id for chunk in first.chunks).isdisjoint(
            set(chunk.document_id for chunk in second.chunks)))


if __name__ == "__main__":
    unittest.main()
