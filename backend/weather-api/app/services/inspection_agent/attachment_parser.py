"""Isolated bounded document parser. No network, macros, formulas or global RAG."""
import csv
import io
import json
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_CHARS = 240_000


def parse_document(path, suffix):
    path = Path(path)
    text, metadata = '', {}
    if suffix in {'.txt', '.md', '.json', '.csv'}:
        text = path.read_text(encoding='utf-8-sig')
        if '\x00' in text or not text.strip() or len(text) > MAX_CHARS:
            raise ValueError('text limit')
        if suffix == '.json':
            def nonfinite(_): raise ValueError('non-finite JSON')
            value = json.loads(text, parse_constant=nonfinite)
            def depth(item, level=0):
                if level > 32:
                    raise ValueError('JSON depth')
                if isinstance(item, dict):
                    for child in item.values(): depth(child, level + 1)
                elif isinstance(item, list):
                    for child in item: depth(child, level + 1)
            depth(value)
        if suffix == '.csv':
            rows = list(csv.reader(io.StringIO(text)))
            if len(rows) > 5000 or any(len(row) > 100 for row in rows):
                raise ValueError('table limit')
            metadata['rows'] = len(rows)
    elif suffix == '.pdf':
        from pypdf import PdfReader
        if not path.read_bytes().startswith(b'%PDF-'):
            raise ValueError('PDF signature')
        reader = PdfReader(str(path), strict=True)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= 200:
            raise ValueError('PDF limit')
        metadata['pages'] = len(reader.pages)
        parts, count = [], 0
        for index, page in enumerate(reader.pages):
            part = '\n[page ' + str(index + 1) + ']\n' + (page.extract_text() or '')
            count += len(part)
            if count > MAX_CHARS:
                metadata['truncated'] = True
                break
            parts.append(part)
        text = '\n'.join(parts)
    elif suffix in {'.docx', '.xlsx'}:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if (len(entries) > 1000 or sum(item.file_size for item in entries) > 40 * 1024 * 1024
                    or len({item.filename for item in entries}) != len(entries)):
                raise ValueError('archive limit')
            for item in entries:
                if (item.file_size > 8 * 1024 * 1024 or item.flag_bits & 1
                        or item.file_size > max(1, item.compress_size) * 200
                        or '..' in Path(item.filename).parts or item.filename.startswith('/')
                        or 'vbaproject' in item.filename.lower() or 'embeddings/' in item.filename):
                    raise ValueError('unsafe archive')
            def xml(name):
                data = archive.read(name)
                upper = data.replace(b'\x00', b'').upper()
                if b'<!DOCTYPE' in upper or b'<!ENTITY' in upper:
                    raise ValueError('unsafe XML')
                return ET.fromstring(data)
            def local(node): return node.tag.rsplit('}', 1)[-1]
            for item in entries:
                if item.filename.endswith('.rels'):
                    for rel in xml(item.filename):
                        if rel.attrib.get('TargetMode') == 'External':
                            raise ValueError('external relationship')
            content_types = ET.tostring(xml('[Content_Types].xml'))
            if b'macroEnabled' in content_types:
                raise ValueError('macro package')
            if suffix == '.docx':
                if b'wordprocessingml.document.main+xml' not in content_types: raise ValueError('DOCX type')
                root = xml('word/document.xml')
                text = '\n'.join(''.join(node.itertext()) for node in root.iter()
                                 if local(node) == 't')
            else:
                if b'spreadsheetml.sheet.main+xml' not in content_types: raise ValueError('XLSX type')
                xml('xl/workbook.xml')
                strings = []
                if 'xl/sharedStrings.xml' in archive.namelist():
                    strings = [''.join(node.itertext()) for node in xml('xl/sharedStrings.xml')
                               if local(node) == 'si']
                parts = []
                for name in sorted(archive.namelist()):
                    if name.startswith('xl/worksheets/sheet') and name.endswith('.xml'):
                        sheet = xml(name)
                        for row in (node for node in sheet.iter() if local(node) == 'row'):
                            cells = []
                            for cell in row:
                                value = next((node.text or '' for node in cell if local(node) == 'v'), '')
                                if cell.attrib.get('t') == 's': value = strings[int(value)]
                                if cell.attrib.get('t') == 'inlineStr': value = ''.join(cell.itertext())
                                # Cached values only; formulas are never evaluated.
                                cells.append(value[:2000])
                            if len(cells) > 100: raise ValueError('column limit')
                            parts.append('\t'.join(cells))
                            if len(parts) > 5000: raise ValueError('row limit')
                metadata['rows'] = len(parts)
                text = '\n'.join(parts)
    else:
        raise ValueError('unsupported document')
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS]; metadata['truncated'] = True
    chunks = [text[index:index + 1200] for index in range(0, len(text), 1000)][:240]
    return {'chunks': chunks, 'metadata': {**metadata, 'text_chars': len(text)}}


if __name__ == '__main__':
    # Enforced in a disposable child process, never in a web/ToolRuntime worker.
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (768 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    try:
        print(json.dumps(parse_document(sys.argv[1], sys.argv[2]), ensure_ascii=True))
    except Exception:
        sys.exit(2)
