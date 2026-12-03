"""Private format parsing, SQL association, fingerprints and authenticated APIs."""
import io
import os
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock

from PIL import Image
from fastapi import HTTPException
from app.api.v1 import inspection_agent as api
from app.models.inspection import InspectionAttachment, InspectionMessage, InspectionTurn, InspectionTurnAttachment
from app.services.inspection_agent.attachments import AttachmentManager
from app.services.inspection_agent.attachment_parser import parse_document
from app.services.inspection_agent.memory.conversations import request_fingerprint
import tests.integration.test_inspection_conversations as fixtures
ROOT = fixtures.ROOT


def image_bytes(format='PNG', size=(16, 12)):
    output = io.BytesIO(); Image.new('RGB', size, 'white').save(output, format)
    return output.getvalue()


def office_bytes(kind='docx', external=False):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        content_type = ('wordprocessingml.document' if kind == 'docx' else 'spreadsheetml.sheet') + '.main+xml'
        archive.writestr('[Content_Types].xml', '<Types><Override ContentType="application/vnd.openxmlformats-officedocument.' + content_type + '"/></Types>')
        if kind == 'docx': archive.writestr('word/document.xml', '<w:document xmlns:w="urn:w"><w:p><w:t>测试表格内容</w:t></w:p></w:document>')
        else:
            archive.writestr('xl/workbook.xml', '<workbook/>')
            archive.writestr('xl/worksheets/sheet1.xml', '<worksheet><sheetData><row><c t="inlineStr"><is><t>单元格</t></is></c><c><f>2+2</f><v>4</v></c></row></sheetData></worksheet>')
        if external: archive.writestr('_rels/.rels', '<Relationships><Relationship TargetMode="External" Target="http://evil.invalid/"/></Relationships>')
    return output.getvalue()


class InspectionAttachmentsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.InspectionConversationsTest(); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, {'INSPECTION_ATTACHMENT_ROOT': self.temp.name})
        env.start(); self.addCleanup(env.stop)
        self.cid = self.fixture.create()

    def upload(self, name='test.txt', content='附件正文'.encode(), user='a', cid=None):
        from urllib.parse import quote
        return self.fixture.client.post(ROOT + '/attachments', headers={**self.fixture.headers[user],
            'X-File-Name': quote(name), 'Content-Type': 'application/octet-stream'},
            params={'conversationId': cid or self.cid}, content=content)

    def test_supported_formats_are_validated_and_metadata_comes_from_actual_content(self):
        cases = [('a.png', image_bytes(), 'image'), ('a.jpg', image_bytes('JPEG'), 'image'),
                 ('a.webp', image_bytes('WEBP'), 'image'), ('a.txt', b'hello', 'text'),
                 ('a.md', b'# title', 'text'), ('a.json', b'{"x":1}', 'text'),
                 ('a.csv', b'a,b\n1,2', 'text'), ('a.docx', office_bytes(), 'text'),
                 ('a.xlsx', office_bytes('xlsx'), 'text')]
        for name, body, kind in cases:
            with self.subTest(name=name):
                response = self.upload(name, body)
                self.assertEqual(response.status_code, 201, response.text)
                self.assertEqual(response.json()['kind'], kind)
                self.assertNotIn(self.temp.name, response.text)
                preview = self.fixture.client.get(ROOT + '/attachments/' + response.json()['id'] + '/preview', headers=self.fixture.headers['a'])
                self.assertEqual(preview.status_code, 200)
                self.assertLess(len(preview.text), 15000)

    def test_pdf_pages_and_text_are_bounded(self):
        from pypdf import PdfWriter
        output = io.BytesIO(); writer = PdfWriter(); writer.add_blank_page(100, 100); writer.write(output)
        result = self.upload('report.pdf', output.getvalue())
        self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual(result.json()['metadata']['pages'], 1)
        self.assertEqual(self.upload('fake.pdf', b'not pdf').status_code, 422)

    def test_bad_formats_macros_external_relationships_and_binary_text_rejected(self):
        for name, body in [('x.png', b'<svg><script/></svg>'), ('x.jpg', image_bytes()),
                           ('x.txt', b'bad\x00file'), ('x.json', b'{"x":NaN}'),
                           ('x.docx', office_bytes(external=True)), ('x.xlsm', b'PK'),
                           ('x.exe', b'executable'), ('empty.txt', b'')]:
            with self.subTest(name=name): self.assertEqual(self.upload(name, body).status_code, 422)
        self.assertEqual(list(Path(self.temp.name).rglob('*.bin')), [])

    def test_upload_auth_ownership_size_path_and_symlink_boundaries(self):
        anonymous = self.fixture.client.post(ROOT + '/attachments', files={'file': ('x.txt', b'x')})
        self.assertEqual(anonymous.status_code, 401)
        self.assertEqual(self.upload(user='b').status_code, 404)
        with patch.object(AttachmentManager, 'max_file_bytes', 10):
            self.assertEqual(self.upload(content=b'x' * 11).status_code, 413)
        uploaded = self.upload('../../bad\nname.txt', b'data')
        self.assertEqual(uploaded.status_code, 201)
        self.assertNotIn('..', uploaded.json()['name'])
        ident = uploaded.json()['id']
        for verb, path in [('get', '/content'), ('get', '/preview'), ('delete', '')]:
            response = getattr(self.fixture.client, verb)(ROOT + '/attachments/' + ident + path,
                headers=self.fixture.headers['b'])
            self.assertEqual(response.status_code, 404)
        with self.fixture.sessions() as db:
            manager = AttachmentManager(); path = manager.path(1, ident)
            path.unlink(); path.symlink_to('/etc/passwd')
            with self.assertRaises(HTTPException): manager.resolve(db, 1, ident)

    def test_deleted_expired_tampered_and_deleted_conversation_attachments_are_unavailable(self):
        first, second, third = [self.upload().json()['id'] for _ in range(3)]
        self.assertEqual(self.fixture.client.delete(ROOT + '/attachments/' + first, headers=self.fixture.headers['a']).status_code, 204)
        with self.fixture.sessions() as db:
            db.query(InspectionAttachment).filter_by(id=second).update({'expires_at': datetime.utcnow() - timedelta(seconds=1)})
            db.commit()
        AttachmentManager().path(1, third).write_bytes(b'tampered')
        for ident in (first, second, third):
            response = self.fixture.client.get(ROOT + '/attachments/' + ident + '/content', headers=self.fixture.headers['a'])
            self.assertEqual(response.status_code, 410)

    def test_sql_association_refresh_replay_and_attachment_fingerprint(self):
        ident = self.upload().json()['id']
        second = self.upload('other.txt', b'other').json()['id']
        with patch.object(api, 'run_agent', return_value=('上传附件片段包含正文。', 'mock')) as model:
            response = self.fixture.chat(self.cid, message='总结附件', request_id='files-id', attachmentIds=[ident, ident])
            replay = self.fixture.chat(self.cid, message='总结附件', request_id='files-id', attachmentIds=[ident])
            conflict = self.fixture.chat(self.cid, message='总结附件', request_id='files-id', attachmentIds=[second])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), replay.json())
        self.assertEqual(conflict.status_code, 409)
        model.assert_called_once()
        detail = self.fixture.detail(self.cid).json()
        self.assertEqual(detail['messages'][0]['attachments'][0]['id'], ident)
        self.assertEqual(detail['messages'][1]['attachments'], [])
        with self.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionMessage).count(), 2)
            self.assertEqual(db.query(InspectionTurnAttachment).count(), 1)
            self.assertIsNone(db.query(InspectionAttachment).filter_by(id=ident).one().expires_at)
        self.assertEqual(request_fingerprint('q', [ident, second]), request_fingerprint('q', [second, ident, ident]))

    def test_cross_user_cross_conversation_deleted_ids_cannot_be_sent(self):
        ident = self.upload().json()['id']
        other = self.fixture.create()
        self.assertEqual(self.fixture.chat(other, attachmentIds=[ident]).status_code, 403)
        user_b = self.fixture.create(user='b')
        self.assertEqual(self.fixture.chat(user_b, user='b', attachmentIds=[ident]).status_code, 404)
        self.fixture.client.delete(ROOT + '/attachments/' + ident, headers=self.fixture.headers['a'])
        self.assertEqual(self.fixture.chat(self.cid, attachmentIds=[ident]).status_code, 410)
        self.assertEqual(self.fixture.chat(self.cid, attachmentIds=['../../etc/passwd']).status_code, 422)

    def test_draft_recovery_private_headers_and_local_retrieval_never_import_global_rag(self):
        uploaded = self.upload('notes.md', ('ordinary text\n' * 12000 + 'needle-value 温度80℃').encode())
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        ident = uploaded.json()['id']
        listing = self.fixture.client.get(ROOT + '/attachments', params={'conversationId': self.cid}, headers=self.fixture.headers['a'])
        self.assertEqual(listing.json()['items'][0]['id'], ident)
        content = self.fixture.client.get(ROOT + '/attachments/' + ident + '/content', headers=self.fixture.headers['a'])
        self.assertEqual(content.headers['x-content-type-options'], 'nosniff')
        self.assertEqual(content.headers['cache-control'], 'private, no-store')
        with patch.object(api, 'run_agent', return_value=('上传片段中包含 needle-value。', 'mock')) as model:
            result = self.fixture.chat(self.cid, message='查找 needle-value', attachmentIds=[ident])
        self.assertEqual(result.status_code, 200)
        context = model.call_args.args[0]
        self.assertLessEqual(sum(len(item['text']) for item in context.attachment_chunks), 3600)
        self.assertTrue(any('needle-value' in item['text'] for item in context.attachment_chunks))
        self.assertEqual(result.json()['sources'], [])
        with self.fixture.sessions() as db:
            _, fragments = AttachmentManager().context_data(db, 1, self.cid, [ident], '找出最高温度')
        self.assertTrue(any('温度80' in item['text'] for item in fragments))

    def test_document_parser_does_not_evaluate_office_formulas(self):
        path = Path(self.temp.name) / 'sheet.xlsx'; path.write_bytes(office_bytes('xlsx'))
        parsed = parse_document(path, '.xlsx')
        self.assertIn('4', str(parsed['chunks']))
        self.assertNotIn('2+2', str(parsed['chunks']))

    def test_private_file_conversation_is_never_archived_into_cross_conversation_memory(self):
        from app.services.inspection_agent.memory.maintenance import _archive_batch
        from app.services.inspection_agent.memory.conversations import ConversationRepository
        ident = self.upload().json()['id']
        with patch.object(api, 'run_agent', return_value=('上传片段中的私有结论。', 'mock')):
            response = self.fixture.chat(self.cid, attachmentIds=[ident])
        self.assertEqual(response.status_code, 200)
        archive, generator = MagicMock(), MagicMock()
        with self.fixture.sessions() as db:
            self.assertFalse(_archive_batch(ConversationRepository(db, 1), archive, MagicMock(), 1,
                self.cid, generator, MagicMock()))
        archive.store.assert_not_called(); archive.latest_checkpoint.assert_not_called()
        generator.incremental.assert_not_called()

    def test_visual_routing_disabled_never_claims_segmentation(self):
        ident = self.upload('crack.png', image_bytes()).json()['id']
        with patch.object(api, 'routing_enabled', return_value=False), patch.object(api, 'run_agent') as model:
            response = self.fixture.chat(self.cid, message='检测裂缝', attachmentIds=[ident])
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['detail']['code'], 'perception_routing_disabled')
        model.assert_not_called()


if __name__ == '__main__': unittest.main()
