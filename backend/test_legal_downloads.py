from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from email.message import Message
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from msoffcrypto.format.ooxml import OOXMLFile
from pandas import DataFrame
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from pypdf import PdfReader, PdfWriter

from . import legal_download_api, legal_download_queue
from .legal_download_api import DownloadRow
from .legal_download_http import DownloadError, file_extension, public_connection
from .legal_download_import import ATTACHMENT_FIELD_GROUP, inspect_source, parse_link, preview_pasted_links, preview_source
from .legal_download_queue import DownloadQueue
from .legal_attachment_unlock import create_unlocked_copy


PNG = b'\x89PNG\r\n\x1a\n' + b'x' * 250
PDF = b'%PDF-1.4\n' + b'pdf contents\n'


def test_nested_attachment_folders_profiles_and_batch_reports(tmp_path, monkeypatch):
    csv_data = (b'Case ID,Name,URL,Governorate,Document type\n'
                b'0007,Person,https://files.example.test/first.pdf,Ninewa/West,Report\n'
                b'0008,Person,https://files.example.test/second.pdf,Ninewa/West,\n'
                b'0009,Person,invalid,Ninewa/West,Report\n')
    save_folder = tmp_path / 'attachments'
    save_folder.mkdir()

    @contextmanager
    def transport(url, headers):
        if 'second' in url:
            raise DownloadError('The link expired.', 'Replace the URL.')
        yield Response(PDF), url

    state = tmp_path / 'state'
    queue = make_queue(state, transport, retry_delays=())
    monkeypatch.setattr(legal_download_api, 'get_queue', lambda: queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    base = '/api/legal/downloads'
    try:
        with TestClient(app) as client:
            source = client.post(base + '/inspect', files={'file': ('cases.csv', csv_data, 'text/csv')}).json()
            sheet, = source['sheets']
            setup = {'mapping': sheet['mapping'], 'groupColumns': [3, 0, 4], 'manual': False,
                     'pattern': {'parts': [{'kind': 'field', 'field': 'caseId'}, {'kind': 'field', 'field': 'name'}], 'separator': ' - '}}
            profile = {'name': 'Case files', 'headers': sheet['headers'], 'setup': setup, 'folder': str(save_folder),
                       'compress': False, 'compressionMode': 'lossless', 'keepOriginal': False}
            assert client.post(base + '/profiles', json=profile).status_code == 200
            assert client.post(base + '/profiles', json=profile).status_code == 409
            result = client.post(base + '/preview', data={'sourceId': source['id'], 'sheet': sheet['name'],
                                 'mapping': json.dumps(setup['mapping']), 'groupColumns': '[3,0,4]',
                                 'filenamePattern': json.dumps(setup['pattern'])})
            good, failed, skipped = result.json()['rows']
            assert good['groupFolder'] == 'Ninewa_West/0007/Report'
            assert failed['groupFolder'] == 'Ninewa_West/0008/Unspecified'
            good.update(filenameStem='Replacement', nameOverridden=True)
            response = client.post(base, json={
                'folder': str(save_folder), 'source': 'cases.csv', 'sheet': sheet['name'], 'rows': [good, failed],
                'importSetup': {**setup, 'sourceId': source['id']},
                'skipped': [{'row': skipped['row'], 'caseId': '0009', 'reason': skipped['error']}],
            })
            assert response.status_code == 200
            batch_id = response.json()['submittedBatchId']
            wait_for(queue, lambda items: {item['status'] for item in items} == {'completed', 'failed'})
            file = save_folder / 'Ninewa_West' / '0007' / 'Report' / 'Replacement.pdf'
            assert file.read_bytes() == PDF
            settings = client.get(f'{base}/batches/{batch_id}/settings').json()
            assert settings['folder'] == str(save_folder)
            assert settings['setup']['groupColumns'] == [3, 0, 4]
    finally:
        queue.close()
    queue = make_queue(state, transport)
    try:
        with TestClient(app) as client:
            assert client.get(base + '/profiles').json()[0]['setup']['groupColumns'] == [3, 0, 4]
            assert client.delete(base + '/profiles', params={'name': 'Case files'}).status_code == 200
            assert client.get(base + '/profiles').json() == []
            assert client.get(base + '/report-batches').json()[0]['id'] == batch_id
            report = client.get(f'{base}/batches/{batch_id}/report.xlsx')
            assert report.status_code == 200
            rows = list(load_workbook(io.BytesIO(report.content)).active.values)
            assert [value[7] for value in rows[1:]] == ['Completed', 'Failed', 'Skipped']
            assert rows[1][5:7] == ('Replacement.pdf', str(file))
            assert rows[2][8:10] == ('The link expired.', 'Replace the URL.')
            assert rows[3][8] == skipped['error']
    finally:
        queue.close()


class Response(io.BytesIO):
    def __init__(self, body, status=200, **headers):
        super().__init__(body)
        self.status = status
        self.headers = Message()
        self.headers['Content-Length'] = str(len(body))
        for key, value in headers.items():
            self.headers[key.replace('_', '-')] = value


def wait_for(queue, predicate, *, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        results = queue.snapshot()['items']
        if predicate(results):
            return results
        time.sleep(.015)
    pytest.fail(f'Queue did not reach the expected state: {queue.snapshot()}')


def make_queue(root, transport, **options):
    return DownloadQueue(root, transport=transport, encrypt=lambda data: data, decrypt=lambda data: data, **options)


def row(number, link='https://files.example.test/.png', name='محمد أحمد'):
    return DownloadRow(row=number, caseId='0080888', name=name, url=link)


def test_actual_legal_headers_and_workbook_hyperlink():
    book = Workbook()
    sheet = book.active
    sheet.title = 'Legal Services'
    sheet.append(['Beneficiary ID', 'Name / الأسم', 'Name / الأسم: First', 'Secured documents Files  الرجاء ارفاق الوثيقة الصادرة: URL', 'Project', 'Project'])
    sheet.append([80888, 'محمد أحمد', 'محمد', 'Open attachment', 'Protection', 'Intake'])
    sheet['A2'].number_format = '00000000'
    sheet['D2'].hyperlink = 'https://files.example.test/.png?signature=abc'
    book.create_sheet('Hidden').sheet_state = 'hidden'
    alternate = book.create_sheet('Manual')
    alternate.append(['Case #', 'Full', 'Link'])
    alternate.append(['0007', 'Synthetic', '=HYPERLINK("https://files.example.test/asset","Open file")'])
    out = io.BytesIO()
    book.save(out)
    raw = out.getvalue()

    sheets = inspect_source(raw, 'source.xlsx')['sheets']
    assert [value['name'] for value in sheets] == ['Legal Services', 'Manual']
    mapping = sheets[0]['mapping']
    assert mapping == {'caseId': 0, 'name': 1, 'url': 3}
    result = preview_source(raw, 'source.xlsx', sheets[0]['name'], mapping)['rows'][0]
    assert result['filename'] == '00080888 - محمد أحمد.png'
    assert result['url'].endswith('?signature=abc')
    assert 'sourceValues' not in result
    filtered, = preview_source(raw, 'source.xlsx', sheets[0]['name'], mapping, include_source_values=True)['rows']
    assert filtered['sourceValues'] == {
        '0': '00080888', '1': 'محمد أحمد', '2': 'محمد', '3': filtered['url'], '4': 'Protection', '5': 'Intake',
    }
    assert sheets[1]['mapping'] == {'caseId': None, 'name': None, 'url': None}
    manual = preview_source(raw, 'source.xlsx', 'Manual', dict(caseId=0, name=1, url=2))['rows'][0]
    assert manual['filename'] == '0007 - Synthetic'
    assert manual['url'] == 'https://files.example.test/asset'


def test_csv_preview_skips_bad_rows_and_rejects_overlapping_mapping():
    raw = b'Case ID,Name,URL\n0003,Person,https://files.example.test/.pdf\n,Person,bad\n0004,Person,bad\n'
    sheet, = inspect_source(raw, 'batch.csv')['sheets']
    good, incomplete, invalid = preview_source(raw, 'batch.csv', sheet['name'], sheet['mapping'])['rows']
    assert good['filename'] == '0003 - Person.pdf'
    assert (incomplete['row'], incomplete['error']) == (3, 'Missing Case ID.')
    assert (invalid['row'], invalid['error']) == (4, 'Enter a valid HTTP(S) file link.')
    with pytest.raises(ValueError, match='different column'):
        preview_source(raw, 'batch.csv', sheet['name'], dict(caseId=0, name=0, url=2))


def test_manual_filenames_can_be_entered_when_only_the_url_is_mapped():
    raw = b'Link,Reference\nhttps://files.example.test/contract.pdf,\nhttps://files.example.test/photo.png,Intake\ninvalid,Example\n'
    mapping = {'caseId': None, 'name': None, 'url': 0}
    blank, suggested, invalid = preview_source(raw, 'batch.csv', 'batch', mapping, [1], manual_filename=True)['rows']
    assert (blank['filename'], blank['filenameStem'], blank['extension'], blank['error']) == ('', '', '.pdf', '')
    assert (suggested['filename'], suggested['filenameStem'], suggested['error']) == ('Intake.png', 'Intake', '')
    assert invalid['error']
    typed, *_ = preview_source(raw, 'batch.csv', 'batch', mapping, [], manual_filename=True)['rows']
    assert (typed['filenameStem'], typed['extension'], typed['error']) == ('', '.pdf', '')


def test_custom_filename_uses_ordered_columns_without_case_id_or_name(tmp_path, monkeypatch):
    raw = (b'Document,Reference,URL\nCourt order,0017,https://files.example.test/file\n'
           b',CON,https://files.example.test/.png\n,,https://files.example.test/file\n')
    mapping = {'caseId': None, 'name': None, 'url': 2}

    @contextmanager
    def transport(url, headers):
        yield Response(PDF), url

    queue = make_queue(tmp_path / 'state', transport)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    base = '/api/legal/downloads'
    try:
        with TestClient(app) as client:
            source = {'file': ('batch.csv', raw, 'text/csv')}
            response = client.post(base + '/preview', files=source, data={
                'sheet': 'batch', 'mapping': '{"caseId":null,"name":null,"url":2}', 'filenameColumns': '[1,0]',
            })
            first, reserved, missing = response.json()['rows']
            assert (first['caseId'], first['name'], first['filenameStem']) == ('', '', '0017 - Court order')
            assert reserved['filename'] == '_CON.png'
            assert 'no usable value' in missing['error']
            response = client.post(base, json={'folder': str(tmp_path), 'rows': [first]})
            assert response.status_code == 200
            wait_for(queue, lambda items: items[0]['status'] == 'completed')
            assert (tmp_path / '0017 - Court order.pdf').read_bytes() == PDF
            queue.mark_duplicates([first])
            assert first['alreadyDownloaded']
            with pytest.raises(ValueError, match='separate from the URL'):
                preview_source(raw, 'batch.csv', 'batch', mapping, [2])
    finally:
        queue.close()


def test_filename_pattern_and_grouped_submissions(tmp_path, monkeypatch):
    raw = (b'Case ID,Name,URL,Project\n'
           b'0017,Person,https://files.example.test/first.pdf,North/West\n'
           b'0020,Second,https://files.example.test/second.pdf,North:West\n'
           b'0021,Third,https://files.example.test/third.pdf,\n'
           b'0022,Fourth,https://files.example.test/fourth.pdf,North_West (2)\n'
           b'0023,Fifth,https://files.example.test/fifth.pdf,North/West\n'
           b'0024,Sixth,https://files.example.test/sixth.pdf,CON\n')
    state = tmp_path / 'state'
    root = tmp_path / 'save'
    root.mkdir()
    moved = tmp_path / 'moved'
    moved.mkdir()
    failures = {'https://files.example.test/second.pdf'}

    @contextmanager
    def transport(url, headers):
        if url in failures:
            raise DownloadError('Try again.', 'Retry')
        yield Response(PDF), url

    queue = make_queue(state, transport, retry_delays=())
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    base = '/api/legal/downloads'
    fields = [{'kind': 'field', 'field': 'name'}, {'kind': 'text', 'text': 'Memo'}, {'kind': 'field', 'field': 'caseId'}]
    form = {'sheet': 'batch', 'mapping': '{"caseId":0,"name":1,"url":2}', 'groupBy': '3'}

    def preview(client, parts, separator, **extra):
        return client.post(base + '/preview', files={'file': ('batch.csv', raw, 'text/csv')}, data={
            **form, 'filenamePattern': json.dumps({'parts': parts, 'separator': separator}), **extra,
        })

    try:
        with TestClient(app) as client:
            assert preview(client, fields, '/').status_code == 400
            assert preview(client, fields, '_', groupBy='2').status_code == 400
            response = preview(client, fields, '_')
            assert response.status_code == 200
            rows = response.json()['rows']
            first, second, blank, reserved_suffix, same, device = rows
            assert first['filename'] == 'Person_Memo_0017.pdf'
            assert [item['groupFolder'] for item in rows] == [
                'North_West', 'North_West (3)', 'Unspecified', 'North_West (2)', 'North_West', '_CON']
            assert all(not item['alreadyDownloaded'] for item in rows)
            manual_parts = [{'kind': 'text', 'text': 'File'}, {'kind': 'column', 'column': 0}, {'kind': 'text', 'text': ''}]
            manual = preview(client, manual_parts, '', manualFilename='true')
            assert manual.json()['rows'][0]['filename'] == 'File0017.pdf'
            for bad in ('../outside', 'a/b', 'a\\b', '..', 'CON', 'CONOUT$'):
                rejected = client.post(base, json={'folder': str(root), 'rows': [{**first, 'groupFolder': bad}]})
                assert rejected.status_code == 400

            # An earlier flat download should still be offered for the project folder.
            flat = {**first, 'groupFolder': None}
            assert client.post(base, json={'folder': str(root), 'rows': [flat]}).status_code == 200
            wait_for(queue, lambda items: items[0]['status'] == 'completed')
            assert not preview(client, fields, '_').json()['rows'][0]['alreadyDownloaded']

            group = root / first['groupFolder']
            group.mkdir()
            existing = group / first['filename']
            existing.write_bytes(b'existing file')
            batch = client.post(base, json={'folder': str(root), 'rows': [first, second, same]})
            assert batch.status_code == 200
            wait_for(queue, lambda items: [item['status'] for item in items] == ['completed', 'completed', 'failed', 'completed'])
            assert existing.read_bytes() == b'existing file'
            assert (group / 'Person_Memo_0017 (2).pdf').read_bytes() == PDF
            assert (group / same['filename']).read_bytes() == PDF
            assert not (root / blank['groupFolder']).exists()
            assert preview(client, fields, '_').json()['rows'][0]['alreadyDownloaded']
    finally:
        queue.close()

    queue = make_queue(state, transport, retry_delays=())
    try:
        failed = next(item for item in queue.snapshot()['items'] if item['status'] == 'failed')
        assert failed['saveRoot'] == str(root)
        queue.relocate(str(moved), [failed['id']])
        failures.clear()
        queue.action('retry', [failed['id']])
        wait_for(queue, lambda items: all(item['status'] == 'completed' for item in items))
        assert queue.completed_path(failed['id']) == moved / second['groupFolder'] / second['filename']
    finally:
        queue.close()


def test_detect_and_download_multiple_attachments_from_the_same_row(tmp_path, monkeypatch):
    raw = (
        b'Case ID,Name,Attachment 1,Attachment 2,Attachment 3,Project\n'
        b'8829,Mohammed,https://files.example.test/a.pdf,https://files.example.test/a.pdf,https://files.example.test/b.pdf,Protection\n'
        b'8830,Another,bad,,https://files.example.test/c.pdf,Outreach\n'
    )

    @contextmanager
    def transport(url, headers):
        yield Response(PDF), url

    queue = make_queue(tmp_path / 'state', transport)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    base = '/api/legal/downloads'
    source = {'file': ('multi.csv', raw, 'text/csv')}
    try:
        with TestClient(app) as client:
            legacy = inspect_source(raw, 'multi.csv')['sheets']
            for sheet in legacy:
                del sheet['attachmentColumns']
            saved_id = queue.remember_source('multi.csv', raw, legacy)
            loaded = client.get(base + '/sources/' + saved_id).json()
            assert loaded['sheets'][0]['attachmentColumns'] == [2, 3, 4]
            assert queue.source_details(saved_id)['sheets'][0]['attachmentColumns'] == [2, 3, 4]
            assert client.post(base + '/inspect', files=source).json()['id'] == saved_id

            settings = {'sourceId': saved_id, 'sheet': 'multi', 'mapping': '{"caseId":0,"name":1,"url":null}', 'groupBy': '5'}

            def preview(columns, include_field, **extra):
                selection = json.dumps({'columns': columns, 'includeField': include_field})
                response = client.post(base + '/preview', data={**settings, 'attachmentSelection': selection, **extra})
                assert response.status_code == 200, response.text
                return response.json()['rows']

            single = preview([{'column': 2}], False)
            assert single[0]['filename'] == '8829 - Mohammed.pdf'
            assert single[0]['fieldScoped'] is False
            chosen = [{'column': 2}, {'column': 3, 'label': 'ID Card'}, {'column': 4}]
            first, second, third, invalid, sibling = preview(chosen, True)
            assert [row['row'] for row in (first, second, third, invalid, sibling)] == [2, 2, 2, 3, 3]
            assert [row['filename'] for row in (first, second, third)] == [
                '8829 - Mohammed - Attachment 1.pdf', '8829 - Mohammed - ID Card.pdf', '8829 - Mohammed - Attachment 3.pdf']
            assert invalid['error'] and sibling['filename'] == '8830 - Another - Attachment 3.pdf'
            assert all(row['groupFolder'] == 'Protection' for row in (first, second, third))
            assert [row['attachmentColumn'] for row in (first, second, third)] == [2, 3, 4]
            manual_pattern = json.dumps({'parts': [{'kind': 'column', 'column': 0}], 'separator': '_'})
            manual = preview(chosen, True, filenamePattern=manual_pattern, manualFilename='true')
            assert manual[1]['filename'] == '8829_ID Card.pdf'
            assert client.post(base, json={'folder': str(tmp_path), 'rows': [first]}).status_code == 200
            wait_for(queue, lambda items: items[0]['status'] == 'completed')
            assert [row['alreadyDownloaded'] for row in preview(chosen, True)[:3]] == [True, False, False]
            submitted = client.post(base, json={'folder': str(tmp_path), 'rows': [second, third]}).json()
            assert submitted['items'][-2]['attachmentField'] == 'Attachment 2'
            wait_for(queue, lambda items: len(items) == 3 and all(item['status'] == 'completed' for item in items))
            assert all((tmp_path / 'Protection' / row['filename']).read_bytes() == PDF for row in (first, second, third))
    finally:
        queue.close()


def test_detect_late_links_and_workbook_hyperlink_cells():
    book = Workbook()
    sheet = book.active
    sheet.append(['Case ID', 'Name', 'Actual link', 'Formula link', 'Late plain URL', 'Notes'])
    sheet.append(['1', 'Person', 'Open file', '=HYPERLINK("https://files.example.test/b.pdf","Open")', None, 'See https://example.test'])
    sheet['C2'].hyperlink = 'https://files.example.test/a.pdf'
    for number in range(2, 151):
        sheet.append([str(number), 'Person'])
    sheet.append(['151', 'Person', None, None, 'https://files.example.test/c.pdf'])
    output = io.BytesIO()
    book.save(output)
    raw = output.getvalue()
    assert inspect_source(raw, 'book.xlsx')['sheets'][0]['attachmentColumns'] == [2, 3, 4]
    selected = [legal_download_api.AttachmentColumn(column=index) for index in (2, 3, 4)]
    rows = preview_source(raw, 'book.xlsx', sheet.title, {'caseId': 0, 'name': 1, 'url': None},
                          attachment_columns=selected, include_attachment_field=True)['rows']
    assert [row['filename'] for row in rows] == ['1 - Person - Actual link.pdf', '1 - Person - Formula link.pdf', '151 - Person - Late plain URL.pdf']


def test_only_link_columns_are_detected_and_attachment_labels_can_group_files():
    raw = ('Case ID,Name,Date,URL,Receipt\n'
           '1,Person,2026-12-14,https://files.example.test/file.zip,\n'
           + '1,Person,2026-12-14,,\n' * 5000
           + '1,Person,2026-12-14,,https://files.example.test/file.rar\n').encode()
    sheet, = inspect_source(raw, 'book.csv')['sheets']
    assert sheet['attachmentColumns'] == [3, 4]
    no_links, = inspect_source(b'Date,URL\n2026-12-14,pending\n', 'book.csv')['sheets']
    assert no_links['attachmentColumns'] == []

    selected = [legal_download_api.AttachmentColumn(column=3, label='Case papers'),
                legal_download_api.AttachmentColumn(column=4)]
    rows = preview_source(raw, 'book.csv', sheet['name'], {'caseId': 0, 'name': 1, 'url': None},
                          attachment_columns=selected, include_attachment_field=True,
                          group_columns=[2, ATTACHMENT_FIELD_GROUP], whole_sheet=True)['rows']
    assert [(row['filename'], row['groupFolder']) for row in rows] == [
        ('1 - Person - Case papers.zip', '2026-12-14/Case papers'),
        ('1 - Person - Receipt.rar', '2026-12-14/Receipt'),
    ]


def test_csv_escaped_quotes_after_dialect_sample_keep_links_in_their_column():
    source = io.StringIO(newline='')
    writer = csv.writer(source)
    writer.writerow(['Case ID', 'Notes', 'Date', 'URL'])
    writer.writerows([['1', 'a' * 80, '2026-12-14', '']] * 220)
    url = 'https://files.example.test/attachment.pdf'
    writer.writerow(['2', 'Previous referral "Approved"\nSee note', '2026-12-14', url])
    raw = source.getvalue().encode()

    sheet, = inspect_source(raw, 'cases.csv')['sheets']
    assert sheet['attachmentColumns'] == [3]
    rows = preview_source(raw, 'cases.csv', sheet['name'], sheet['mapping'], [], manual_filename=True,
                          attachment_columns=[legal_download_api.AttachmentColumn(column=3)])['rows']
    assert [(row['row'], row['attachmentColumn'], row['url']) for row in rows] == [(222, 3, url)]


def test_group_destination_does_not_follow_symlinks(tmp_path):
    root, outside = tmp_path / 'root', tmp_path / 'outside'
    root.mkdir()
    outside.mkdir()
    try:
        (root / 'Group').symlink_to(outside, target_is_directory=True)
    except OSError:
        if os.name != 'nt':
            raise
        from _winapi import CreateJunction
        CreateJunction(str(outside), str(root / 'Group'))
    queue = make_queue(tmp_path / 'state', None)
    try:
        with pytest.raises(ValueError, match='inside the selected save folder'):
            queue.submit(str(root), 3, [row(1).model_copy(update={'groupFolder': 'Group'})])
        assert not queue.snapshot()['items']
        assert not list(outside.iterdir())
    finally:
        queue.close()


def test_type_detection_and_private_host_validation():
    assert file_extension(PDF, Message(), 'https://files.example.test/file') == '.pdf'
    assert file_extension(PNG, Message(), 'https://files.example.test/.png') == '.png'
    assert file_extension(PDF, Message(), 'https://files.example.test/.png') == '.pdf'
    with pytest.raises(DownloadError, match='opened a web page'):
        file_extension(b'<html>Sign in</html>', Message(), 'https://files.example.test/.pdf')
    with pytest.raises(DownloadError, match='public file host'):
        public_connection(parse_link('http://127.0.0.1/file'))


@pytest.mark.parametrize('extension, members', [
    ('.docx', {'[Content_Types].xml': '<Types/>', 'word/document.xml': '<document/>'}),
    ('.xlsx', {'[Content_Types].xml': '<Types/>', 'xl/workbook.xml': '<workbook/>'}),
    ('.pptx', {'[Content_Types].xml': '<Types/>', 'ppt/presentation.xml': '<presentation/>'}),
    ('.docm', {'[Content_Types].xml': '<Types/>', 'word/document.xml': '<document/>', 'word/vbaProject.bin': b'synthetic'}),
    ('.odt', {'mimetype': 'application/vnd.oasis.opendocument.text', 'content.xml': '<document/>'}),
    ('.ods', {'mimetype': 'application/vnd.oasis.opendocument.spreadsheet', 'content.xml': '<document/>'}),
    ('.odp', {'mimetype': 'application/vnd.oasis.opendocument.presentation', 'content.xml': '<document/>'}),
    ('.zip', {'note.txt': 'ZIP attachment with a misleading URL extension'}),
])
def test_zip_based_attachment_formats_download_without_extracting(tmp_path, extension, members):
    buffer = io.BytesIO()
    with ZipFile(buffer, 'w') as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    payload = buffer.getvalue()
    direct = 'https://files.example.test/attachment' + extension
    preview, = preview_pasted_links(direct)
    assert preview['filename'] == 'attachment' + extension
    url = 'https://files.example.test/download.docx' if extension == '.zip' else 'https://files.example.test/download?id=1'

    @contextmanager
    def transport(url, headers):
        yield Response(payload, Content_Type='application/octet-stream'), url

    queue = make_queue(tmp_path / 'state', transport)
    try:
        measured = queue.compression_preview(url, 'smaller', lambda: False)
        assert measured['outputExtension'] == extension
        assert measured['savedBytes'] == measured['originalBytes'] == len(payload)
        queued, = queue.submit(str(tmp_path), 3, [row(1, url)], compress=True, convert_to='webp', keep_original=True)['items']
        finished, = wait_for(queue, lambda items: items[0]['status'] == 'completed')
        saved = queue.completed_path(queued['id'])
        assert saved.suffix == extension
        assert saved.read_bytes() == payload
        assert finished['compression']['status'] == 'skipped'
        assert set(tmp_path.iterdir()) == {tmp_path / 'state', saved}
    finally:
        queue.close()


@pytest.mark.parametrize('extension, payload, mime, filename', [
    ('.doc', b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1', 'application/msword', None),
    ('.xls', b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1', 'application/octet-stream', 'sheet.xls'),
    ('.ppt', b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1', 'application/vnd.ms-powerpoint', None),
    ('.docx', b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', None),
    ('.rtf', b'{\\rtf1 Synthetic}', 'application/octet-stream', None),
    ('.csv', 'Case ID,Name\r\n001,محمد\r\n'.encode('utf-8-sig'), 'text/csv', None),
    ('.tsv', 'Case ID\tName\r\n001\tمحمد\r\n'.encode('utf-16'), 'application/octet-stream', 'list.tsv'),
    ('.txt', b'Text attachment', 'text/plain', None),
    ('.7z', b'7z\xbc\xaf\x27\x1c', 'application/octet-stream', None),
    ('.gz', b'\x1f\x8b\x08', 'application/octet-stream', None),
    ('.mp3', b'ID3\x03\x00\x00', 'application/octet-stream', None),
    ('.wav', b'RIFF\x00\x00\x00\x00WAVE', 'application/octet-stream', None),
    ('.mp4', b'\x00\x00\x00\x14ftypisom', 'application/octet-stream', None),
    ('.m4a', b'\x00\x00\x00\x14ftypM4A ', 'application/octet-stream', None),
    ('.mov', b'\x00\x00\x00\x14ftypqt  ', 'application/octet-stream', None),
])
def test_type_detection_for_additional_attachment_formats(extension, payload, mime, filename):
    headers = Message()
    headers['Content-Type'] = mime
    if filename:
        headers.add_header('Content-Disposition', 'attachment', filename=filename)
    url = 'https://files.example.test/download'
    assert file_extension(payload, headers, url) == extension


def test_attachment_detection_rejects_html_and_unrecognized_binary_disguised_as_documents():
    headers = Message()
    headers['Content-Type'] = 'text/plain'
    with pytest.raises(DownloadError, match='opened a web page'):
        file_extension(' <html>Login</html>'.encode('utf-16'), headers, 'https://files.example.test/download.csv')
    with pytest.raises(DownloadError, match='supported attachment format'):
        file_extension(b'MZ\x90\x00', headers, 'https://files.example.test/document.docx')
    with pytest.raises(DownloadError, match='JSON response instead of the Word document'):
        file_extension(b'{"errors":[{"message":"Access denied"}]}', headers, 'https://files.example.test/document.docx')
    with pytest.raises(DownloadError, match='empty response instead of the Word document'):
        file_extension(b'', headers, 'https://files.example.test/document.docx')


@pytest.mark.parametrize('extension, rar_header', [
    ('.zip', None), ('.rar', b'Rar!\x1a\x07\x00'), ('.rar', b'Rar!\x1a\x07\x01\x00'),
])
def test_archive_attachments_are_saved_in_original_format(tmp_path, extension, rar_header):
    if rar_header is None:
        buffer = io.BytesIO()
        with ZipFile(buffer, 'w') as archive:
            archive.writestr('note.txt', 'synthetic archive')
        payload = buffer.getvalue()
        empty = io.BytesIO()
        with ZipFile(empty, 'w'):
            pass
        assert file_extension(empty.getvalue(), Message(), 'https://files.example.test/empty') == '.zip'
    else:
        payload = rar_header + b'synthetic archive data'

    direct = 'https://files.example.test/archive' + extension
    opaque = 'https://files.example.test/attachment?id=1'
    preview, = preview_pasted_links(direct)
    assert preview['filename'] == 'archive' + extension

    @contextmanager
    def transport(url, headers):
        yield Response(payload, Content_Type='application/octet-stream'), url

    queue = make_queue(tmp_path / 'state', transport)
    try:
        attachment = row(2, opaque)
        item, = queue.submit(str(tmp_path), 3, [attachment], compress=True, keep_original=True, convert_to='webp')['items']
        result, = wait_for(queue, lambda items: items[0]['status'] == 'completed')
        saved = queue.completed_path(item['id'])
        assert saved.suffix == extension
        assert saved.read_bytes() == payload
        assert result['compression']['status'] == 'skipped'
        assert not (tmp_path / 'Original Files').exists()
        assert not (tmp_path / 'note.txt').exists()
        assert file_extension(payload, Message(), 'https://files.example.test/mislabeled.png') == extension
    finally:
        queue.close()


def test_queue_limit_order_and_no_overwrites(tmp_path):
    gate = Event()
    lock = Lock()
    in_flight = 0
    peak = 0

    @contextmanager
    def transport(url, headers):
        nonlocal in_flight, peak
        with lock:
            in_flight += 1
            peak = max(peak, in_flight)
        try:
            assert gate.wait(5)
            yield Response(PNG), url
        finally:
            with lock:
                in_flight -= 1

    folder = tmp_path / 'files'
    folder.mkdir()
    existing = folder / '0080888 - محمد أحمد.png'
    existing.write_bytes(b'existing')
    queue = make_queue(tmp_path / 'state', transport)
    try:
        queue.submit(str(folder), 3, [row(index) for index in range(1, 7)])
        assert [item['status'] for item in queue.snapshot()['items']] == ['downloading'] * 3 + ['queued'] * 3
        gate.set()
        items = wait_for(queue, lambda entries: all(item['status'] == 'completed' for item in entries))
        assert peak <= 3
        assert existing.read_bytes() == b'existing'
        assert {item['filename'] for item in items} == {f'0080888 - محمد أحمد ({index}).png' for index in range(2, 8)}
        assert all(queue.completed_path(item['id']).read_bytes() == PNG for item in items)
        queue.action('clear', [])
        assert not queue.snapshot()['items'] and len(list(folder.iterdir())) == 7
    finally:
        gate.set()
        queue.close()


@pytest.mark.parametrize('supports_range', [True, False])
def test_interrupted_download_resumes_after_restart(tmp_path, supports_range):
    waiting = Event()
    gate = Event()
    requests = []

    class SlowResponse(Response):
        def read1(self, size):
            waiting.set()
            assert gate.wait(5)
            return super().read1(size)

    @contextmanager
    def transport(url, headers):
        requests.append(headers)
        if len(requests) == 1:
            yield SlowResponse(PNG, ETag='"1"'), url
        elif supports_range:
            yield Response(PNG[64:], 206, ETag='"1"', Content_Range=f'bytes 64-{len(PNG) - 1}/{len(PNG)}'), url
        else:
            yield Response(PNG, ETag='"new"'), url

    folder = tmp_path / 'files'
    folder.mkdir()
    root = tmp_path / 'state'
    queue = make_queue(root, transport)
    try:
        item, = queue.submit(str(folder), 3, [row(1)])['items']
        assert waiting.wait(5)
        queue.action('pauseAll', [])
        gate.set()
        paused, = wait_for(queue, lambda entries: entries[0]['status'] == 'paused')
        assert paused['received'] == 64
    finally:
        gate.set()
        queue.close()

    restored = make_queue(root, transport)
    try:
        assert restored.snapshot()['paused']
        assert restored.snapshot()['items'][0]['status'] == 'paused'
        restored.action('continueAll', [])
        completed, = wait_for(restored, lambda entries: entries[0]['status'] == 'completed')
        assert requests[1] == {'Range': 'bytes=64-', 'If-Range': '"1"'}
        assert restored.completed_path(item['id']).read_bytes() == PNG
        assert ('Restarted from the beginning' in completed['message']) is not supports_range
    finally:
        restored.close()


def test_cancel_and_replace_failed_link(tmp_path):
    @contextmanager
    def transport(url, headers):
        if url.endswith('/expired'):
            yield Response(b'', 403), url
        else:
            yield Response(PDF), url

    folder = tmp_path / 'files'
    folder.mkdir()
    queue = make_queue(tmp_path / 'state', transport)
    try:
        with pytest.raises(ValueError, match='existing download folder'):
            queue.submit(str(folder / 'missing'), 3, [row(1)])
        queue.action('pauseAll', [])
        first, second = queue.submit(str(folder), 3, [row(1, 'https://files.example.test/expired'), row(2)])['items']
        queue.action('cancel', [second['id']])
        queue.action('continueAll', [])
        failed, cancelled = wait_for(queue, lambda items: items[0]['status'] == 'failed')
        assert cancelled['status'] == 'cancelled'
        assert 'HTTP 403' in failed['message']
        assert 'replace the link' in failed['nextAction']
        queue.action('retry', [first['id']], 'https://files.example.test/valid')
        assert wait_for(queue, lambda items: items[0]['status'] == 'completed')[0]['filename'].endswith('.pdf')
        assert len(list(folder.iterdir())) == 1
    finally:
        queue.close()


def test_failed_download_export_keeps_retry_columns_and_plain_text(tmp_path, monkeypatch):
    @contextmanager
    def transport(url, headers):
        if '/missing' in url:
            yield Response(b'', 404), url
        else:
            yield Response(PNG), url

    queue = make_queue(tmp_path / 'state', transport)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    export = '/api/legal/downloads/failed.xlsx'
    failed_url = 'https://files.example.test/missing?signature=synthetic'
    try:
        with TestClient(app) as client:
            assert client.get(export).status_code == 404
            batch = queue.submit(str(tmp_path), 3, [row(2, failed_url, name='=1+1'), row(3)], 'First.xlsx', 'Sheet 1')
            attachment = row(4, 'https://files.example.test/missing-second').model_copy(update={
                'attachmentColumn': 3, 'attachmentField': 'File 2 : URL', 'attachmentLabel': 'Court order',
            })
            queue.submit(str(tmp_path), 3, [attachment], 'Second.xlsx', 'Sheet 2')
            wait_for(queue, lambda entries: [item['status'] for item in entries] == ['failed', 'completed', 'failed'])
            assert len(queue.failed_rows()) == 2
            response = client.get(export, params={'batchId': batch['submittedBatchId']})
            assert response.status_code == 200
            assert response.headers['Cache-Control'] == 'no-store'
            sheet = load_workbook(io.BytesIO(response.content)).active
            assert sheet.freeze_panes == 'A2'
            assert sheet.auto_filter.ref == 'A1:I2'
            assert [cell.value for cell in sheet[1]][:3] == ['Case ID', 'Name', 'URL']
            assert [cell.value for cell in sheet[2]][:4] == ['0080888', '=1+1', failed_url, 2]
            assert sheet['B2'].data_type == 's'
            assert 'HTTP 404' in sheet['G2'].value
            assert 'replace the link' in sheet['H2'].value
            failed, completed, second_failed = client.get('/api/legal/downloads').json()['items']
            assert failed['url'] == failed_url
            assert 'url' not in completed
            assert second_failed['url'] == attachment.url
            retry_rows = preview_source(response.content, 'failed.xlsx', sheet.title, {'caseId': 0, 'name': 1, 'url': 2})['rows']
            assert [(item['caseId'], item['url'], item['error']) for item in retry_rows] == [('0080888', failed_url, '')]
            assert inspect_source(response.content, 'failed.xlsx')['sheets'][0]['filenameColumn'] == 8
            report = load_workbook(io.BytesIO(client.get(export).content)).active
            assert report['J1'].value == 'Attachment field'
            assert report['J3'].value == 'Court order'
            assert report['J2'].value is None
            assert queue.snapshot()['items'][2]['attachmentField'] == 'File 2 : URL'
            assert queue.snapshot()['items'][2]['attachmentLabel'] == 'Court order'
    finally:
        queue.close()

    reopened = make_queue(tmp_path / 'state', transport)
    try:
        assert reopened.snapshot()['items'][2]['attachmentLabel'] == 'Court order'
    finally:
        reopened.close()


def test_batch_results_and_duplicate_detection_survive_clearing_and_restart(tmp_path, monkeypatch):
    @contextmanager
    def transport(url, headers):
        yield Response(PNG), url

    root = tmp_path / 'state'
    download = row(2)
    queue = make_queue(root, transport)
    worker_finishing = Event()
    allow_worker_to_finish = Event()

    def hold_final_worker_save(_job):
        worker_finishing.set()
        allow_worker_to_finish.wait(5)

    monkeypatch.setattr(queue, '_unlock_saved_attachment', hold_final_worker_save)
    try:
        batch = queue.submit(str(tmp_path), 3, [download], 'Cases.xlsx', 'Attachments')
        wait_for(queue, lambda entries: entries[0]['status'] == 'completed')
        assert worker_finishing.wait(5)
        queue.action('clear', [], batch_id=batch['submittedBatchId'])
        assert not queue.snapshot()['items']
    finally:
        allow_worker_to_finish.set()
        queue.close()

    reopened = make_queue(root, transport)
    try:
        result, = reopened.snapshot()['batches']
        assert result['downloadedBytes'] == len(PNG)
        assert result['completedBytes'] == len(PNG)
        assert result['downloadBytesPerSecond'] == 0
        assert (result['source'], result['sheet'], result['completed'], result['remaining']) == ('Cases.xlsx', 'Attachments', 1, 0)
        candidates = [
            {'caseId': download.caseId, 'url': download.url, 'error': ''},
            {'caseId': 'another case', 'url': download.url, 'error': ''},
            {'caseId': download.caseId, 'url': download.url + '?another=1', 'error': ''},
        ]
        reopened.mark_duplicates(candidates)
        assert [item['alreadyDownloaded'] for item in candidates] == [True, False, False]
        duplicate = reopened.submit(str(tmp_path), 3, [download])
        assert duplicate['submittedBatchId'] != batch['submittedBatchId']
        assert wait_for(reopened, lambda entries: entries[0]['status'] == 'completed')[0]['filename'].endswith(' (2).png')
    finally:
        reopened.close()


def test_clear_actions_archive_only_the_requested_status_and_batch(tmp_path, monkeypatch):
    @contextmanager
    def transport(url, headers):
        yield Response(PNG), url

    queue = make_queue(tmp_path / 'state', transport)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    try:
        queue.action('pauseAll', [])
        batch = queue.submit(str(tmp_path), 3, [row(2), row(3)])
        complete, cancel = batch['items']
        queue.action('cancel', [cancel['id']])
        queue.action('continueAll', [])
        wait_for(queue, lambda items: items[0]['status'] == 'completed')
        saved_file = queue.completed_path(complete['id'])
        queue.action('pauseAll', [])
        other, = queue.submit(str(tmp_path), 3, [row(4)])['items'][-1:]
        queue.action('cancel', [other['id']])
        route = '/api/legal/downloads/actions'
        with TestClient(app) as client:
            data = {'action': 'clear', 'batchId': batch['submittedBatchId']}
            response = client.post(route, json={**data, 'clearStatus': 'cancelled'})
            assert response.status_code == 200
            assert {item['id'] for item in response.json()['items']} == {complete['id'], other['id']}
            response = client.post(route, json={**data, 'clearStatus': 'completed'})
            assert response.status_code == 200
            assert {item['id'] for item in response.json()['items']} == {other['id']}
        assert saved_file.read_bytes() == PNG
    finally:
        queue.close()


def test_relocation_restarts_paused_files_and_leaves_completed_files_in_place(tmp_path):
    @contextmanager
    def transport(url, headers):
        assert not headers
        yield Response(PNG), url

    changed = tmp_path / 'new-folder'
    changed.mkdir()
    queue = make_queue(tmp_path / 'state', transport)
    try:
        original, = queue.submit(str(tmp_path), 3, [row(2)])['items']
        wait_for(queue, lambda entries: entries[0]['status'] == 'completed')
        queue.action('pauseAll', [])
        later = queue.submit(str(tmp_path), 3, [row(3, name='Other')])['items'][1]
        queue.action('pause', [later['id']])
        part = queue.jobs[later['id']].part
        part.write_bytes(PNG[:64])
        with pytest.raises(ValueError, match='queued, paused, or failed'):
            queue.relocate(str(changed), [original['id'], later['id']])
        assert part.exists()
        queue.relocate(str(changed), [later['id']])
        assert not part.exists()
        first, second = queue.snapshot()['items']
        assert first['folder'] == str(tmp_path) and second['folder'] == str(changed)
        assert second['status'] == 'paused' and second['received'] == 0
        queue.action('continueAll', [])
        wait_for(queue, lambda entries: all(item['status'] == 'completed' for item in entries))
        assert queue.completed_path(later['id']).parent == changed
    finally:
        queue.close()


def test_download_host_errors_are_rechecked_once(tmp_path):
    attempts = {}

    @contextmanager
    def transport(url, headers):
        attempts[url] = attempts.get(url, 0) + 1
        if url.endswith('/permanent'):
            yield Response(b'', 403), url
        elif url.endswith('/persistent') or attempts[url] < 2:
            yield Response(b'', 503), url
        else:
            yield Response(PNG), url

    source = 'https://files.example.test/'
    queue = make_queue(tmp_path / 'state', transport, retry_delays=(.08, .08))
    try:
        queue.submit(str(tmp_path), 3, [row(2, source + 'temporary'), row(3, source + 'permanent'), row(4, source + 'persistent')])
        wait_for(queue, lambda entries: [item['status'] for item in entries] == ['completed', 'failed', 'failed'])
        assert attempts == {source + 'temporary': 2, source + 'permanent': 2, source + 'persistent': 2}
    finally:
        queue.close()


def test_attachment_limit_can_be_overridden_and_oversized_output_warns(tmp_path, monkeypatch):
    monkeypatch.setattr(legal_download_queue, 'FILE_LIMIT', 100)

    @contextmanager
    def transport(url, headers):
        yield Response(PDF + b'x' * 300), url

    def optimize(kind, source, output, *args, **kwargs):
        output.write_bytes(source.read_bytes()[:150])
        return 'optimized', ''

    monkeypatch.setattr(legal_download_queue, 'optimize_attachment', optimize)
    queue = make_queue(tmp_path / 'state', transport)
    try:
        item, = queue.submit(str(tmp_path), 15, [row(2)], compress=True)['items']
        failed, = wait_for(queue, lambda entries: entries[0]['status'] == 'failed')
        assert failed['sizeLimitExceeded'] and not failed['retryAt']
        queue.action('retry', [item['id']], allow_large_files=True)
        completed, = wait_for(queue, lambda entries: entries[0]['status'] == 'completed')
        assert completed['sizeWarning'] and 'sizeLimitExceeded' not in completed
        assert completed['compression']['savedBytes'] == 150
        assert queue.compression_preview(row(2).url, 'smaller', lambda: False, allow_large_files=True)['sizeWarning']
    finally:
        queue.close()


def test_clear_failed_preserves_batch_history_and_excludes_archived_failures(tmp_path):
    @contextmanager
    def transport(url, headers):
        yield Response(b'', 404), url

    queue = make_queue(tmp_path / 'state', transport, retry_delays=())
    try:
        first = queue.submit(str(tmp_path), 20, [row(1)])['submittedBatchId']
        queue.submit(str(tmp_path), 20, [row(2)])
        wait_for(queue, lambda entries: all(item['status'] == 'failed' for item in entries))
        snapshot = queue.action('clear', [], batch_id=first, clear_status='failed')
        assert [item['row'] for item in snapshot['items']] == [2]
        assert next(batch for batch in snapshot['batches'] if batch['id'] == first)['failed'] == 1
        assert not queue.failed_rows(first)
    finally:
        queue.close()


def test_large_upload_is_cached_and_previews_rows_after_100000(tmp_path, monkeypatch):
    @contextmanager
    def transport(url, headers):
        yield Response(PNG), url

    csv_path = tmp_path / 'large.csv'
    with csv_path.open('wb') as file:
        file.write(b'Case ID,Name,URL\n')
        file.write(b'0001,' + b'a' * 510 + b',https://files.example.test/sample.png\n')
        for _ in range(100_000):
            file.write(b'0002,' + b'a' * 510 + b',https://files.example.test/sample.png\n')
        file.write(b'0003,Final,https://files.example.test/final.png\n')
    assert csv_path.stat().st_size > 50 * 1024 * 1024
    queue = make_queue(tmp_path / 'state', transport)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    try:
        with TestClient(app) as client, csv_path.open('rb') as file:
            imported = client.post('/api/legal/downloads/inspect', files={'file': ('large.csv', file, 'text/csv')})
            assert imported.status_code == 200, imported.text
            source_id = imported.json()['id']
            result = client.post('/api/legal/downloads/preview', data={
                'sourceId': source_id, 'sheet': 'large', 'rowOffset': '100000',
                'mapping': json.dumps({'caseId': 0, 'name': 1, 'url': 2}),
            })
            assert result.status_code == 200, result.text
            data = result.json()
            assert data['window'] == {'offset': 100_000, 'size': 5000, 'count': 2, 'hasMore': False}
            assert data['rows'][-1]['caseId'] == '0003' and data['rows'][-1]['row'] == 100_003
    finally:
        queue.close()


def test_large_workbook_preview_streams_the_chosen_sheet(tmp_path):
    path = tmp_path / 'large.xlsx'
    book = Workbook(write_only=True)
    first = book.create_sheet('First')
    first.append(['Case ID', 'Name', 'URL'])
    sheet = book.create_sheet('Attachments')
    sheet.append(['Case ID', 'Name', 'URL'])
    for number in range(1, 100_003):
        sheet.append([number, 'Person', 'https://files.example.test/attachment.pdf'])
    book.save(path)
    with path.open('rb') as file:
        assert [sheet['name'] for sheet in inspect_source(file, path.name)['sheets']] == ['First', 'Attachments']
        result = preview_source(file, path.name, 'Attachments', {'caseId': 0, 'name': 1, 'url': 2}, row_offset=100_000, row_limit=1)
    assert result['window'] == {'offset': 100_000, 'size': 1, 'count': 1, 'hasMore': True}
    assert result['rows'][0]['caseId'] == '100001'


def test_whole_sheet_selection_queues_more_than_20000_urls(tmp_path, monkeypatch):
    @contextmanager
    def transport(url, headers):
        raise AssertionError('A paused queue must not start any downloads.')
        yield

    linked = 27_302
    raw = ('Case ID,Name,URL\n' + ''.join(f'{number},Sample,https://files.example.test/{number}.pdf\n'
                                         for number in range(1, linked + 1)) + '27303,No attachment,\n').encode()
    queue = make_queue(tmp_path / 'state', transport)
    queue.action('pauseAll', [])
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    try:
        with TestClient(app) as client:
            imported = client.post('/api/legal/downloads/inspect', files={'file': ('contacts.csv', raw, 'text/csv')}).json()
            form = {'sourceId': imported['id'], 'sheet': 'contacts', 'mapping': json.dumps({'caseId': 0, 'name': 1, 'url': 2})}
            window = client.post('/api/legal/downloads/preview', data=form).json()
            assert len(window['rows']) == 5000 and window['window']['hasMore']
            whole = client.post('/api/legal/downloads/preview', data={**form, 'wholeSheet': 'true', 'includeSourceValues': 'true'}).json()
            assert len(whole['rows']) == linked and 'sourceValues' not in whole['rows'][-1]
            assert whole['rows'][-1]['row'] == linked + 1
            rows = [{key: row[key] for key in ('row', 'caseId', 'name', 'url')} for row in whole['rows']]
            skipped = [{'row': row['row'], 'caseId': row['caseId'], 'reason': 'Not selected'} for row in rows[1:]]
            selection = client.post('/api/legal/downloads', json={'folder': str(tmp_path), 'source': 'contacts.csv',
                                    'sheet': 'contacts', 'rows': rows[:1], 'skipped': skipped})
            assert selection.status_code == 200
            selection_id = selection.json()['submittedBatchId']
            assert len(queue.batches[selection_id]['skipped']) == linked - 1
            added = client.post('/api/legal/downloads', json={'folder': str(tmp_path), 'source': 'contacts.csv', 'sheet': 'contacts', 'rows': rows})
            assert added.status_code == 200
            result = added.json()
            assert len(result['items']) == linked + 1
            assert next(batch for batch in result['batches'] if batch['id'] == result['submittedBatchId'])['total'] == linked
            assert all(item['status'] == 'queued' for item in result['items'])
            ids = [item['id'] for item in result['items']]
            resumed = client.post('/api/legal/downloads/actions?view=page', json={'action': 'resume', 'ids': ids})
            assert resumed.status_code == 200
            partial = queue.jobs[ids[-1]].part
            partial.write_bytes(b'partial bytes')
            writes = Mock(wraps=queue._write)
            monkeypatch.setattr(queue, '_write', writes)
            reset = client.post('/api/legal/downloads/actions?view=page', json={'action': 'newSession'})
            assert reset.status_code == 200 and reset.json()['items'] == [] and reset.json()['matched'] == 0
            assert not partial.exists()
            assert writes.call_count == len(ids) + 1
    finally:
        queue.close()


def test_current_queue_keeps_unfinished_work_and_persists_resumed_batch(tmp_path, monkeypatch):
    root = tmp_path / 'state'
    queue = make_queue(root, None)
    monkeypatch.setattr(queue, '_dispatch', lambda: None)
    try:
        first = queue.submit(str(tmp_path), 3, [row(1), row(2), row(3)])['submittedBatchId']
        second = queue.submit(str(tmp_path), 3, [row(4), row(5)])['submittedBatchId']
        for job in queue.jobs.values():
            job.status = {1: 'completed', 2: 'paused', 3: 'failed', 4: 'cancelled', 5: 'completed'}[job.row]
            job.resume_on_reopen = job.row == 2
            if job.status == 'completed':
                job.received = 100
            queue._save(job)
        current = queue.snapshot(current_only=True)
        assert current['currentBatchId'] == second
        assert [item['row'] for item in current['items']] == [2, 3, 4, 5]
        cleared = queue.action('clear', [], clear_status='completed', current_only=True)
        assert [item['row'] for item in cleared['items']] == [2, 3, 4]
        assert sum(batch['downloadedBytes'] for batch in cleared['batches']) == 200
        assert [item['row'] for item in queue.snapshot()['items']] == [1, 2, 3, 4]
        resumed = queue.action('resumeBatch', [], batch_id=first, current_only=True)
        assert resumed['currentBatchId'] == first
        assert [item['row'] for item in resumed['items']] == [1, 2, 3]
        completed = next(job for job in queue.jobs.values() if job.row == 1)
        saved = tmp_path / completed.filename
        saved.write_bytes(PNG)
        app = FastAPI()
        app.include_router(legal_download_api.router)
        monkeypatch.setattr(legal_download_api, 'get_queue', lambda: queue)
        with TestClient(app) as client:
            response = client.post('/api/legal/downloads/actions?view=page', json={'action': 'clear', 'clearStatus': 'all'})
            assert response.status_code == 200
            assert [item['row'] for item in response.json()['items']] == [2]
        assert saved.read_bytes() == PNG
        assert queue.totals()['completed'] == 2
        assert [item['row'] for item in queue.snapshot()['items']] == [2]
    finally:
        queue.close()
    queue = make_queue(root, None)
    try:
        assert queue.snapshot(current_only=True)['currentBatchId'] == first
    finally:
        queue.close()


def test_renamed_source_preserves_original_filename_and_lazy_values(tmp_path, monkeypatch):
    raw = b'Case ID,Name,URL,Project\n0001,Sample,https://files.example.test/sample.pdf,Intake\n'
    root = tmp_path / 'state'
    queue = make_queue(root, None)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    try:
        with TestClient(app) as client:
            source = client.post('/api/legal/downloads/inspect', files={'file': ('work.csv', raw, 'text/csv')}).json()
            source_url = f"/api/legal/downloads/sources/{source['id']}"
            assert client.patch(source_url, json={'displayName': ' '}).status_code == 400
            renamed = client.patch(source_url, json={'displayName': ' Renamed workbook '}).json()
            assert renamed['name'] == 'work.csv' and renamed['displayName'] == 'Renamed workbook'
            assert renamed['fingerprint'] == source['fingerprint'] and renamed['sheets'] == source['sheets']
            result = client.post('/api/legal/downloads/preview/source-values', json={'sourceId': source['id'], 'sheet': 'work', 'column': 3})
            assert result.json() == {'values': {'2': 'Intake'}}
    finally:
        queue.close()
    queue = make_queue(root, None)
    try:
        assert queue.list_sources()[0]['displayName'] == 'Renamed workbook'
        assert queue.remember_source('work.csv', raw, source['sheets']) == source['id']
        assert queue.source_details(source['id'])['displayName'] == 'Renamed workbook'
    finally:
        queue.close()


def test_pending_retry_respects_pause_all(tmp_path):
    attempted_again = Event()
    attempts = 0

    @contextmanager
    def transport(url, headers):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            yield Response(b'', 503), url
        else:
            attempted_again.set()
            yield Response(PNG), url

    queue = make_queue(tmp_path / 'state', transport, retry_delays=(.35,))
    try:
        queue.submit(str(tmp_path), 3, [row(2)])
        wait_for(queue, lambda entries: bool(entries[0]['retryAt']))
        queue.action('pauseAll', [])
        assert not attempted_again.wait(.4)
        assert queue.snapshot()['items'][0]['status'] == 'paused'
        queue.action('continueAll', [])
        wait_for(queue, lambda entries: entries[0]['status'] == 'completed')
        assert attempts == 2
    finally:
        queue.close()


def test_cancelling_an_active_download_removes_its_partial_file(tmp_path):
    waiting = Event()
    gate = Event()

    class SlowResponse(Response):
        def read1(self, size):
            waiting.set()
            assert gate.wait(5)
            return super().read1(size)

    @contextmanager
    def transport(url, headers):
        yield SlowResponse(PNG), url

    folder = tmp_path / 'files'
    folder.mkdir()
    queue = make_queue(tmp_path / 'state', transport)
    try:
        job, = queue.submit(str(folder), 3, [row(1)])['items']
        assert waiting.wait(5)
        assert list(folder.glob('*.part'))
        queue.action('cancel', [job['id']])
        gate.set()
        wait_for(queue, lambda items: items[0]['status'] == 'cancelled')
        assert not list(folder.iterdir())
    finally:
        gate.set()
        queue.close()


def test_download_routes_with_live_queue(tmp_path, monkeypatch):
    unnamed = 'https://files.example.test/folder%2F%20CSV%20?signature=three'
    csv_attachment = b'Id,Label\n001,Synthetic\n'

    @contextmanager
    def transport(url, headers):
        if url == unnamed:
            yield Response(csv_attachment, Content_Type='application/octet-stream'), url
        else:
            yield Response(PNG), url

    downloads = make_queue(tmp_path / 'state', transport)
    monkeypatch.setattr(legal_download_api, 'queue', downloads)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    base = '/api/legal/downloads'
    source = {'file': ('batch.csv', b'Case ID,Name,URL\n0007,Synthetic,https://files.example.test/.png\n', 'text/csv')}
    try:
        with TestClient(app) as client:
            sheet, = client.post(base + '/inspect', files=source).json()['sheets']
            preview, = client.post(base + '/preview', files=source, data={
                'sheet': sheet['name'], 'mapping': '{"caseId":0,"name":1,"url":2}',
            }).json()['rows']
            queued = client.post(base, json={'folder': str(tmp_path), 'rows': [preview]})
            assert queued.status_code == 200
            completed, = wait_for(downloads, lambda items: items[0]['status'] == 'completed')
            response = client.get(base).json()
            assert response['items'][0] == completed
            assert 'url' not in completed
            assert client.get(base, params={'revision': response['revision']}).json() == {'revision': response['revision']}
            assert (tmp_path / '0007 - Synthetic.png').read_bytes() == PNG
            direct = 'https://files.example.test/.png?signature=one,two'
            pasted = client.post(base + '/pasted-links', json={'text': f'{direct}\n\ninvalid\n{direct}\n{unnamed}\nhttps://files.example.test/Quarterly.pdf'})
            assert pasted.status_code == 200
            link, invalid, duplicate, unnamed_link, named_link = pasted.json()['rows']
            assert (link['url'], link['filenameStem'], link['extension']) == (direct, 'Attachment 001', '.png')
            assert unnamed_link['filename'] == 'Attachment 004.csv'
            assert named_link['filename'] == 'Quarterly.pdf'
            assert [entry['row'] for entry in (link, invalid, duplicate)] == [1, 3, 4]
            assert invalid['error']
            assert duplicate['duplicate'] and 'already' in duplicate['error']
            assert link['websiteFolder'] == 'files.example.test'
            link['filenameStem'] = 'Edited attachment'
            link['groupFolder'] = link['websiteFolder']
            setup = {'grouping': 'website', 'subfolder': '', 'naming': 'original', 'prefix': 'Attachment', 'skipDuplicates': True}
            submitted = client.post(base, json={'folder': str(tmp_path), 'source': 'Pasted URLs', 'rows': [link, unnamed_link], 'pasteSetup': setup})
            assert submitted.status_code == 200
            wait_for(downloads, lambda items: len(items) == 3 and all(item['status'] == 'completed' for item in items))
            assert (tmp_path / link['websiteFolder'] / 'Edited attachment.png').read_bytes() == PNG
            assert (tmp_path / 'Attachment 004.csv').read_bytes() == csv_attachment
            batch = next(batch for batch in submitted.json()['batches'] if batch['source'] == 'Pasted URLs')
            assert client.get(f"{base}/batches/{batch['id']}/settings").json()['pasteSetup'] == setup
    finally:
        downloads.close()


def test_imported_spreadsheets_can_be_reopened_after_restart(tmp_path, monkeypatch):
    @contextmanager
    def transport(url, headers):
        yield Response(PNG), url

    root = tmp_path / 'state'
    queue = make_queue(root, transport)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    base = '/api/legal/downloads'
    upload = {'file': ('batch.csv', b'Case ID,Name,URL\n0007,Synthetic,https://files.example.test/.png\n', 'text/csv')}
    try:
        with TestClient(app) as client:
            assert client.get(base + '/sources').json() == {'sources': []}
            original = client.post(base + '/inspect', files=upload).json()
            assert client.post(base + '/inspect', files=upload).json()['id'] == original['id']
            assert len(client.get(base + '/sources').json()['sources']) == 1
    finally:
        queue.close()

    queue = make_queue(root, transport)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    try:
        with TestClient(app) as client:
            source, = client.get(base + '/sources').json()['sources']
            assert (source['id'], source['name']) == (original['id'], 'batch.csv')
            assert client.get(base + '/sources/' + source['id']).json() == original
            options = {'sourceId': source['id'], 'sheet': 'batch', 'mapping': '{"caseId":0,"name":1,"url":2}'}
            response = client.post(base + '/preview', data=options)
            assert response.json()['rows'][0]['filename'] == '0007 - Synthetic.png'
            assert client.post(base + '/preview', data={**options, 'sourceId': 'missing'}).status_code == 404
    finally:
        queue.close()


def test_current_legal_platform_spreadsheets_can_be_used_without_uploading(tmp_path, monkeypatch):
    @contextmanager
    def transport(url, headers):
        yield Response(PNG), url

    local_queue = make_queue(tmp_path / 'state', transport)
    monkeypatch.setattr(legal_download_api, 'queue', local_queue)
    csv = b'Beneficiary ID,Secured documents Files: URL,Service Status\n0011,https://files.example.test/.png,Completed\n0012,,Pending\n'
    workspace = SimpleNamespace(data_revision='first', source_files={'legalservices': csv, 'assessments': b'Case ID\n0011\n'})
    app = FastAPI()
    app.state.legal_download_workspace = lambda: workspace
    app.include_router(legal_download_api.router)
    base = '/api/legal/downloads'
    try:
        with TestClient(app) as client:
            options = client.get(base + '/sources').json()['sources']
            assert [(item['name'], item['origin']) for item in options] == [('legalservices.csv', 'workspace'), ('assessments.csv', 'workspace')]
            source_id = options[0]['id']
            details = client.get(base + '/sources/' + source_id).json()
            sheet, = details['sheets']
            assert sheet['mapping'] == {'caseId': 0, 'name': None, 'url': 1}
            data = {'sourceId': source_id, 'sheet': sheet['name'], 'mapping': '{"caseId":0,"name":null,"url":1}', 'filenameColumns': '[0]',
                    'includeSourceValues': 'true'}
            response = client.post(base + '/preview', data=data)
            linked, without_link = response.json()['rows']
            assert linked['filename'] == '0011.png'
            assert linked['sourceValues'] == {'0': '0011', '1': 'https://files.example.test/.png', '2': 'Completed'}
            assert 'sourceValues' not in without_link
            assert local_queue.list_sources() == []
            workspace = SimpleNamespace(data_revision='second', source_files={'legalservices': csv})
            assert client.post(base + '/preview', data=data).status_code == 404
            assert client.get(base + '/sources').json()['sources'][0]['id'] != source_id
    finally:
        local_queue.close()


def test_legal_services_names_come_from_matching_beneficiary_cases(tmp_path, monkeypatch):
    @contextmanager
    def transport(url, headers):
        yield Response(PNG), url

    queue = make_queue(tmp_path / 'state', transport)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    frame = DataFrame({'Case ID': ['0011', '0011.0', '11', '0012', '0012'],
                       'Name (Filter Color Red)': ['اسم تجريبي', 'اسم تجريبي', 'Different case', 'First name', 'Second name']})
    text = ('Beneficiary ID,Name,Secured documents Files: URL\n'
            '0011.0,Old name,https://files.example.test/.png\n'
            '0012,,https://files.example.test/.png\n'
            '0013,,https://files.example.test/.png\n')
    app = FastAPI()
    app.state.legal_download_workspace = lambda: SimpleNamespace(data_revision='paired', frames={'beneficiaries': frame},
                                                                 source_files={'legalservices': text.encode('utf-8')})
    app.include_router(legal_download_api.router)
    base = '/api/legal/downloads'
    try:
        with TestClient(app) as client:
            source_id = 'workspace:paired:legalservices'
            details = client.get(base + '/sources/' + source_id).json()
            sheet, = details['sheets']
            assert sheet['mapping'] == {'caseId': 0, 'name': -1, 'url': 2}
            data = {'sourceId': source_id, 'sheet': sheet['name'], 'mapping': '{"caseId":0,"name":-1,"url":2}'}
            matched, conflicting, missing = client.post(base + '/preview', data=data).json()['rows']
            assert matched['filename'] == '0011 - اسم تجريبي.png'
            assert matched['name'] == 'اسم تجريبي'
            assert conflicting['filenameStem'] == '0012' and 'Conflicting names' in conflicting['warning']
            assert missing['filenameStem'] == '0013' and 'No beneficiary name found' in missing['warning']
            custom = client.post(base + '/preview', data={**data, 'filenameColumns': '[-1,0]'}).json()['rows']
            assert custom[0]['filename'] == 'اسم تجريبي - 0011.png'
            filename_pattern = json.dumps({'parts': [
                {'kind': 'field', 'field': 'name'}, {'kind': 'text', 'text': 'File'}, {'kind': 'field', 'field': 'caseId'},
            ], 'separator': '_'})
            patterned = client.post(base + '/preview', data={**data, 'filenamePattern': filename_pattern}).json()['rows']
            assert patterned[0]['filename'] == '\u0627\u0633\u0645 \u062a\u062c\u0631\u064a\u0628\u064a_File_0011.png'
            assert patterned[1]['filename'] == 'File_0012.png'
            upload = client.post(base + '/inspect', files={'file': ('Legal Services (2).csv', text.encode('utf-8'), 'text/csv')})
            assert upload.json()['sheets'][0]['mapping']['name'] == -1
    finally:
        queue.close()


@pytest.mark.skipif(os.name != 'nt', reason='Windows desktop bridge')
def test_native_download_bridge_uses_folder_picker_and_resolves_completed_id(tmp_path, monkeypatch):
    import desktop_launcher
    import webview

    file = tmp_path / '0007 - Synthetic.png'
    file.write_bytes(PNG)
    dialog = Mock(return_value=[str(tmp_path)])
    monkeypatch.setattr(webview, 'windows', [Mock(create_file_dialog=dialog)])
    queue = Mock()
    queue.completed_path.return_value = file
    monkeypatch.setattr(legal_download_api, 'get_queue', lambda: queue)
    start = Mock()
    reveal = Mock()
    monkeypatch.setattr(desktop_launcher.os, 'startfile', start)
    monkeypatch.setattr(desktop_launcher.subprocess, 'Popen', reveal)

    bridge = desktop_launcher.DesktopApi(None)
    assert bridge.choose_legal_download_folder(str(tmp_path)) == str(tmp_path)
    dialog.assert_called_once_with(webview.FileDialog.FOLDER, str(tmp_path))
    bridge.open_legal_download('download-id')
    queue.completed_path.assert_called_with('download-id', original=False, prefer_unlocked=True)
    bridge.open_legal_download('download-id', True)
    queue.completed_path.assert_called_with('download-id', original=False, prefer_unlocked=False)
    start.assert_called_once_with(str(file))
    reveal.assert_called_once_with(['explorer.exe', f'/select,{file}'])


def test_cancel_for_exit_preserves_completed_and_explicitly_paused_files(tmp_path):
    root = tmp_path / 'state'

    @contextmanager
    def transport(url, headers):
        yield Response(PNG), url

    queue = make_queue(root, transport)
    try:
        queue.submit(str(tmp_path), 3, [row(1)])
        done, = wait_for(queue, lambda items: items[0]['status'] == 'completed')
        saved = queue.completed_path(done['id'])
        queue.action('pauseAll', [])
        queue.submit(str(tmp_path), 3, [row(2), row(3)])
        paused = queue.snapshot()['items'][2]
        queue.action('pause', [paused['id']])
        assert queue.pending_on_exit() == 1
        with pytest.raises(ValueError, match='preparing to close'):
            queue.cancel_for_exit(confirmed=False)
        assert queue.pending_on_exit() == 1
        queue.cancel_for_exit(confirmed=True)
        assert [item['status'] for item in queue.snapshot()['items']] == ['completed', 'cancelled', 'paused']
        assert saved.read_bytes() == PNG
        with pytest.raises(ValueError, match='app is closing'):
            queue.submit(str(tmp_path), 3, [row(4)])
    finally:
        queue.close()

    reopened = make_queue(root, transport)
    try:
        assert [item['status'] for item in reopened.snapshot()['items']] == ['completed', 'cancelled', 'paused']
    finally:
        reopened.close()


@pytest.mark.parametrize('download_limit, optimization_limit', [(5, 7), (7, 10), (10, 5), (15, 20), (20, 15)])
def test_download_and_optimization_use_separate_worker_limits(tmp_path, monkeypatch, download_limit, optimization_limit):
    release = Event()
    state_timeout = 30
    worker_timeout = 4 * state_timeout

    @contextmanager
    def transport(url, headers):
        if 'held-' in url:
            assert release.wait(worker_timeout)
        yield Response(PNG), url

    def optimize(*args, **kwargs):
        assert release.wait(worker_timeout)
        return 'unchanged', ''

    monkeypatch.setattr(legal_download_queue, 'optimize_attachment', optimize)
    queue = make_queue(tmp_path / 'state', transport)
    try:
        total = optimization_limit + 1
        queue.action('optimizationConcurrency', [], optimization_concurrency=5)
        queue.submit(str(tmp_path), download_limit, [row(i, f'https://files.example.test/{i}.png') for i in range(1, total + 1)], compress=True)
        wait_for(queue, lambda items: sum(i['status'] == 'optimizing' for i in items) == 5
                 and sum(i['readyToOptimize'] for i in items) == total - 5, timeout=state_timeout)
        queue.action('optimizationConcurrency', [], optimization_concurrency=optimization_limit)
        wait_for(queue, lambda items: sum(i['status'] == 'optimizing' for i in items) == optimization_limit,
                 timeout=state_timeout)
        processing, = queue.snapshot()['batches']
        assert processing['stagedDownloads'] == total
        assert processing['stagedBytes'] == total * len(PNG)
        assert processing['readyToOptimize'] == 1
        assert processing['readyToOptimizeBytes'] == len(PNG)
        assert processing['optimizing'] == optimization_limit
        lowered = queue.action('optimizationConcurrency', [], optimization_concurrency=5)
        assert lowered['batches'][0]['optimizing'] == optimization_limit
        queue.submit(str(tmp_path), download_limit, [row(i, f'https://files.example.test/held-{i}.png') for i in range(total + 1, total + download_limit + 2)])
        wait_for(queue, lambda items: sum(i['status'] == 'optimizing' for i in items) == optimization_limit
                 and sum(i['status'] == 'downloading' for i in items) == download_limit, timeout=state_timeout)
        waiting = queue.snapshot()['items'][-1]
        assert waiting['status'] == 'queued' and not waiting['readyToOptimize']
        release.set()
        wait_for(queue, lambda items: all(i['status'] == 'completed' for i in items), timeout=state_timeout)
    finally:
        release.set()
        queue.close()


def test_optimization_limit_upgrades_legacy_preferences_and_survives_restart(tmp_path, monkeypatch):
    @contextmanager
    def transport(url, headers):
        yield Response(PNG), url

    root = tmp_path / 'state'
    root.mkdir()
    db = sqlite3.connect(root / 'queue.sqlite3')
    try:
        with db:
            db.execute('CREATE TABLE preferences (id INTEGER PRIMARY KEY, concurrency INTEGER NOT NULL, paused INTEGER NOT NULL)')
            db.execute('INSERT INTO preferences VALUES (1, 4, 1)')
    finally:
        db.close()

    queue = make_queue(root, transport)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    try:
        with TestClient(app) as client:
            initial = client.get('/api/legal/downloads').json()
            assert (initial['concurrency'], initial['optimizationConcurrency'], initial['paused']) == (4, 10, True)
            actions = '/api/legal/downloads/actions'
            assert client.post(actions, json={'action': 'optimizationConcurrency', 'optimizationConcurrency': 4}).status_code == 422
            assert client.post(actions, json={'action': 'optimizationConcurrency'}).status_code == 400
            changed = client.post(actions, json={'action': 'optimizationConcurrency', 'optimizationConcurrency': 7}).json()
            assert changed['revision'] != initial['revision']
            assert (changed['concurrency'], changed['optimizationConcurrency'], changed['paused']) == (4, 7, True)
            queue.submit(str(tmp_path), 10, [row(1)])
    finally:
        queue.close()

    reopened = make_queue(root, transport)
    try:
        restored = reopened.snapshot()
        assert (restored['concurrency'], restored['optimizationConcurrency'], restored['paused']) == (10, 7, True)
    finally:
        reopened.close()


def test_resume_batch_reuses_verified_original_after_closing(tmp_path, monkeypatch):
    started = Event()
    root = tmp_path / 'state'
    fingerprint = 'a' * 64

    @contextmanager
    def transport(url, headers):
        yield Response(PNG), url

    def interrupted(kind, source, output, should_continue, *args, **kwargs):
        started.set()
        deadline = time.monotonic() + 5
        while should_continue() and time.monotonic() < deadline:
            time.sleep(.01)
        assert not should_continue()
        return 'interrupted', ''

    monkeypatch.setattr(legal_download_queue, 'optimize_attachment', interrupted)
    queue = make_queue(root, transport)
    try:
        result = queue.submit(str(tmp_path), 5, [row(1).model_copy(update={'filenameStem': 'original-name'})],
                              source_fingerprint=fingerprint, compress=True, convert_to='webp')
        batch = result['submittedBatchId']
        assert started.wait(5)
        queue.pause_for_exit()
        assert queue.snapshot()['batches'][0]['resumable'] == 1
        assert queue.snapshot()['items'][0]['status'] == 'paused'
    finally:
        queue.close()

    def no_transfer(*args):
        pytest.fail('The verified original was downloaded again')

    def complete(kind, source, output, should_continue, *args, **kwargs):
        assert kwargs['convert_to'] == 'webp'
        assert source.read_bytes() == PNG
        return 'unchanged', ''

    monkeypatch.setattr(legal_download_queue, 'optimize_attachment', complete)
    reopened = make_queue(root, no_transfer)
    try:
        summary, = reopened.snapshot()['batches']
        assert (summary['sourceFingerprint'], summary['resumable']) == (fingerprint, 1)
        reopened.action('resumeBatch', [], batch_id=batch)
        saved, = wait_for(reopened, lambda items: items[0]['status'] == 'completed')
        assert saved['filename'] == 'original-name.png'
    finally:
        reopened.close()


def test_legacy_queue_adopts_visible_entries_into_session(tmp_path):
    root = tmp_path / 'state'
    queue = make_queue(root, Mock())
    try:
        queue.action('pauseAll', [])
        queue.submit(str(tmp_path), 20, [row(1), row(2)])
        queue.submit(str(tmp_path), 20, [row(3)])
        with queue.db:
            for job in queue.jobs.values():
                job.session_id = ''
                job.status = 'paused' if job.row == 2 else 'completed'
                queue._write(job)
            queue.db.execute("UPDATE preferences SET session_id = '' WHERE id = 1")
    finally:
        queue.close()

    queue = make_queue(root, Mock())
    try:
        current = queue.snapshot_page()
        assert [item['row'] for item in current['items']] == [2, 3]
        assert current['paused'] and current['concurrency'] == 20
        assert current['batches'][0]['resumable'] == 1
        assert len(queue.snapshot()['items']) == 3
    finally:
        queue.close()


def test_clear_continue_and_resume_save_outputs_in_one_session(tmp_path, monkeypatch):
    root = tmp_path / 'state'
    requests = []
    optimized = PNG[:80]

    @contextmanager
    def transport(url, headers):
        requests.append((url, headers))
        offset = 64
        assert headers == {'Range': f'bytes={offset}-', 'If-Range': '"v1"'}
        yield Response(PNG[offset:], status=206, ETag='"v1"', Content_Range=f'bytes {offset}-{len(PNG)-1}/{len(PNG)}'), url

    def optimize(kind, source, output, should_continue, *args, **kwargs):
        assert should_continue() and source.read_bytes() == PNG
        output.write_bytes(optimized)
        return 'optimized', ''

    monkeypatch.setattr(legal_download_queue, 'optimize_attachment', optimize)
    queue = make_queue(root, transport)
    page = (0, 'all')
    try:
        initial = queue.snapshot_page()
        assert (initial['concurrency'], initial['optimizationConcurrency']) == (10, 10)
        queue.action('pauseAll', [])
        for number in range(1, 4):
            queue.submit(str(tmp_path), 7, [row(number).model_copy(update={'filenameStem': f'file-{number}'})], compress=True)
        jobs = {job.row: job for job in queue.jobs.values()}
        first_batch = jobs[1].batch_id
        for number in (1, 2):
            job = jobs[number]
            content = PNG if number == 1 else PNG[:64]
            job.part.write_bytes(content)
            job.status = 'paused'
            job.resume_on_reopen = True
            job.received, job.total = len(content), len(PNG)
            job.extension, job.validator = '.png', ['ETag', '"v1"']
            if number == 1:
                job.downloaded_digest = legal_download_queue.file_digest(job.part)
            queue._save(job)
        old_output = tmp_path / 'saved.png'
        old_output.write_bytes(PNG)
        jobs[3].status, jobs[3].filename, jobs[3].received = 'completed', old_output.name, len(PNG)
        queue._save(jobs[3])
        queue.action('optimizationConcurrency', [], optimization_concurrency=15)
    finally:
        queue.close()

    queue = make_queue(root, transport)
    try:
        restored = queue.snapshot_page()
        assert (restored['concurrency'], restored['optimizationConcurrency'], restored['paused']) == (7, 15, True)
        cleared = queue.action('clear', [], clear_status='all', current_only=True, page_view=page)
        assert cleared['counts'] == {'all': 2, 'paused': 2}
        assert old_output.read_bytes() == PNG
        resumed = queue.action('resumeBatch', [], batch_id=first_batch, current_only=True, page_view=page)
        assert not resumed['paused'] and resumed['counts']['paused'] == 1
        queue.action('continueAll', [], current_only=True, page_view=page)
        completed = wait_for(queue, lambda items: len(items) == 2 and all(item['status'] == 'completed' for item in items))
        assert len(requests) == 1
        assert all(queue.completed_path(item['id']).read_bytes() == optimized for item in completed)
        snapshot = queue.snapshot_page(status='active')
        assert snapshot['counts'] == {'all': 2, 'completed': 2}
        assert snapshot['sizes'] == {'downloadedBytes': len(PNG) * 2, 'completedOriginalBytes': len(PNG) * 2, 'finalBytes': len(optimized) * 2}
        assert snapshot['transfers'] == snapshot['speed'] == 0
    finally:
        queue.close()

    queue = make_queue(root, transport)
    try:
        assert queue.snapshot_page()['counts']['completed'] == 2
    finally:
        queue.close()


def test_queue_events_push_changed_pages_and_release_idle_subscription(tmp_path, monkeypatch):
    queue = make_queue(tmp_path / 'state', Mock())
    monkeypatch.setattr(legal_download_api, 'get_queue', lambda: queue)

    async def check_events():
        queue.action('pauseAll', [])
        queue.submit(str(tmp_path), 10, [row(1)])
        response = await legal_download_api.download_events(page=0, status='all')
        assert response.media_type == 'application/x-ndjson'
        stream = response.body_iterator
        assert await anext(stream) == '\n'
        first = json.loads(await anext(stream))
        assert first['counts']['active'] == 1
        queue.action('pause', [first['items'][0]['id']])
        changed = json.loads(await asyncio.wait_for(anext(stream), .9))
        assert changed['counts'] == {'all': 1, 'paused': 1}
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(stream), .4)
        assert not queue.change_listeners

    try:
        asyncio.run(check_events())
    finally:
        queue.close()


def test_saved_batch_settings_restore_source_and_processing_options(tmp_path, monkeypatch):
    root = tmp_path / 'state'
    queue = make_queue(root, Mock())
    app = FastAPI()
    app.include_router(legal_download_api.router)
    monkeypatch.setattr(legal_download_api, 'get_queue', lambda: queue)
    try:
        queue.action('pauseAll', [])
        with TestClient(app) as client:
            resource = '/api/legal/downloads'
            source = client.post(resource + '/inspect', files={'file': ('cases.csv', b'Case ID,Name,URL\n10,Test,https://files.example.test/file.pdf\n', 'text/csv')}).json()
            setup = {'sourceId': source['id'], 'mapping': {'caseId': 0, 'name': 1, 'url': 2}, 'manual': True,
                     'pattern': {'parts': [{'kind': 'column', 'column': 0}], 'separator': '_'}, 'groupBy': 1,
                     'attachments': {'columns': [{'column': 2, 'label': 'Report'}], 'includeField': True}}
            queued = client.post(resource + '?view=page', json={'folder': str(tmp_path), 'source': 'cases.csv',
                                 'sourceFingerprint': source['fingerprint'], 'sheet': 'cases', 'importSetup': setup,
                                 'rows': [row(1).model_copy(update={'groupFolder': 'Test', 'filenameStem': 'Custom name'}).model_dump()],
                                 'compress': True, 'compressionMode': 'extra_small', 'keepOriginal': True, 'convertTo': 'webp', 'allowLargeFiles': True})
            assert queued.status_code == 200
            workbook = queued.json()['submittedBatchId']
            automatic = queue.submit(str(tmp_path), 5, [
                row(3).model_copy(update={'filenameStem': 'Bulk name', 'nameOverridden': True}),
                row(4).model_copy(update={'filenameStem': 'From pattern'}),
            ], 'cases.csv', 'cases', import_setup={**setup, 'manual': False})['submittedBatchId']
            direct = queue.submit(str(tmp_path), 10, [row(2).model_copy(update={'filenameStem': 'Saved link'})], 'Pasted URLs')['submittedBatchId']
    finally:
        queue.close()

    queue = make_queue(root, Mock())
    try:
        with TestClient(app) as client:
            current = client.get(resource + '?view=page').json()
            assert [batch['id'] for batch in current['batches']] == [direct]
            assert 'setup' not in current['batches'][0]
            settings = client.get(f'{resource}/batches/{workbook}/settings').json()
            assert settings['sourceId'] == source['id'] and settings['sourceFingerprint'] == source['fingerprint']
            assert settings['setup'] == setup and settings['folder'] == str(tmp_path)
            assert settings['compress'] and settings['allowLargeFiles'] and settings['keepOriginal']
            assert settings['compressionMode'] == 'extra_small' and settings['convertTo'] == 'webp'
            assert settings['names'][0]['stem'] == 'Custom name'
            automatic_settings = client.get(f'{resource}/batches/{automatic}/settings').json()
            assert automatic_settings['names'] == [
                {'row': 3, 'attachmentColumn': None, 'url': row(3).url, 'stem': 'Bulk name'},
            ]
            links = client.get(f'{resource}/batches/{direct}/settings').json()
            assert links['links'] == [{'url': row(2).url, 'stem': 'Saved link'}]
            cleared = client.post(resource + '/actions?view=page', json={'action': 'newSession'}).json()
            assert cleared['items'] == []
            assert client.get(f'{resource}/batches/{workbook}/settings').status_code == 404
    finally:
        queue.close()


@pytest.mark.parametrize('stage', ['transfer', 'optimization'])
def test_new_session_cancels_active_work_without_deleting_saved_file(tmp_path, monkeypatch, stage):
    root = tmp_path / 'state'
    blocked, release = Event(), Event()

    class SlowResponse(Response):
        def read1(self, size):
            blocked.set()
            assert release.wait(5)
            return super().read1(size)

    @contextmanager
    def transport(url, headers):
        yield SlowResponse(PNG) if stage == 'transfer' and url.endswith('slow.png') else Response(PNG), url

    if stage == 'optimization':
        def optimize(kind, source, output, should_continue, *args, **kwargs):
            blocked.set()
            assert release.wait(5)
            assert not should_continue()
            return 'interrupted', ''

        monkeypatch.setattr(legal_download_queue, 'optimize_attachment', optimize)

    queue = make_queue(root, transport)
    try:
        queue.submit(str(tmp_path), 10, [row(1)])
        saved, = wait_for(queue, lambda items: items[0]['status'] == 'completed')
        path = queue.completed_path(saved['id'])
        queue.submit(str(tmp_path), 10, [row(2, 'https://files.example.test/slow.png')], compress=True)
        assert blocked.wait(5)
        active = next(job for job in queue.jobs.values() if job.row == 2)
        result = queue.action('newSession', [], current_only=True, page_view=(0, 'all'))
        assert result['items'] == [] and result['transfers'] == 0 and not result['paused']
        release.set()
        with queue.worker_finished:
            assert queue.worker_finished.wait_for(lambda: active.id not in queue.running, timeout=5)
        assert active.status == 'cancelled' and active.hidden and not active.part.exists()
        assert path.read_bytes() == PNG and queue.totals()['completed'] == 1
    finally:
        release.set()
        queue.close()

    queue = make_queue(root, transport)
    try:
        assert queue.snapshot_page()['items'] == [] and queue.snapshot_page()['batches'] == []
    finally:
        queue.close()


@pytest.mark.parametrize('password, expected', [('', 'unlocked'), ('test-opening-password', 'password_required')])
def test_download_reports_automatic_pdf_unlock_outcome(tmp_path, password, expected):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.encrypt(password, 'test-owner-password', algorithm='AES-256')
    buffer = io.BytesIO()
    writer.write(buffer)
    data = buffer.getvalue()

    @contextmanager
    def transport(url, headers):
        yield Response(data), url

    queue = make_queue(tmp_path / 'state', transport)
    try:
        queue.submit(str(tmp_path), 10, [row(1, 'https://files.example.test/protected.pdf')])
        item, = wait_for(queue, lambda items: items and items[0].get('encryptionStatus') == expected)
        source = queue.completed_path(item['id'])
        output = queue.completed_path(item['id'], prefer_unlocked=True)
        assert source.read_bytes() == data
        if expected == 'unlocked':
            assert output != source and not PdfReader(output).is_encrypted
        else:
            assert output == source
    finally:
        queue.close()


def test_unlocked_attachment_copies_accept_open_passwords_and_preserve_originals(tmp_path, monkeypatch):
    publish = legal_download_queue.publish_file
    pdf = tmp_path / 'permission.pdf'
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.encrypt('', 'synthetic-owner-password', algorithm='AES-256')
    writer.write(pdf)
    original = pdf.read_bytes()
    collision = tmp_path / 'permission (unlocked).pdf'
    collision.write_bytes(b'existing')
    queue = make_queue(tmp_path / 'state', Mock())
    try:
        job = legal_download_queue.Download('protected', 1, '', '', '', str(tmp_path), pdf.stem, pdf.name, status='completed')
        queue.jobs[job.id] = job
        monkeypatch.setattr(legal_download_api, 'get_queue', lambda: queue)
        app = FastAPI()
        app.include_router(legal_download_api.router)
        with TestClient(app) as client:
            url = '/api/legal/downloads/files/protected/unlocked-copy'
            response = client.post(url)
            assert response.status_code == 200
            output = tmp_path / response.json()['filename']
            assert output.name == 'permission (unlocked) (2).pdf'
            assert job.public()['unlockedFilename'] == output.name
            assert not PdfReader(output).is_encrypted and len(PdfReader(output).pages) == 1
            locked = tmp_path / 'locked.pdf'
            password = ' synthetic-open-password '
            writer.encrypt(password, algorithm='AES-256')
            writer.write(locked)
            locked_original = locked.read_bytes()
            job.filename = locked.name
            response = client.post(url)
            assert response.status_code == 400 and 'Password required' in response.json()['detail']
            response = client.post(url, json={'password': 'wrong'})
            assert response.status_code == 400 and 'Incorrect password' in response.json()['detail']
            assert not (tmp_path / 'locked (unlocked).pdf').exists()
            response = client.post(url, json={'password': password})
            assert response.status_code == 200
            assert not PdfReader(tmp_path / response.json()['filename']).is_encrypted
            assert locked.read_bytes() == locked_original
        assert pdf.read_bytes() == original and collision.read_bytes() == b'existing'
    finally:
        queue.close()

    xlsx = tmp_path / 'sheets.xlsx'
    book = Workbook()
    book.security.lockStructure = True
    book.active.protection.sheet = True
    book.active['A1'] = '=1+1'
    book.save(xlsx)
    original = xlsx.read_bytes()
    copy = load_workbook(create_unlocked_copy(xlsx, publish))
    assert copy.security is None and not copy.active.protection.sheet and copy.active['A1'].value == '=1+1'
    copy.close()
    assert xlsx.read_bytes() == original

    docx = tmp_path / 'document.docx'
    word = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    with ZipFile(docx, 'w') as document:
        document.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        document.writestr('word/document.xml', f'<w:document xmlns:w="{word}"><w:body><w:p><w:r><w:t>{"Test " * 1200}</w:t></w:r></w:p></w:body></w:document>')
        document.writestr('word/settings.xml', f'<w:settings xmlns:w="{word}"><w:documentProtection w:enforcement="1"/><w:trackRevisions/></w:settings>')
    original = docx.read_bytes()
    with ZipFile(create_unlocked_copy(docx, publish)) as copy:
        settings = copy.read('word/settings.xml')
        assert b'documentProtection' not in settings and b'trackRevisions' in settings
    assert docx.read_bytes() == original

    for plain in (docx, xlsx):
        locked = tmp_path / f'encrypted{plain.suffix}'
        with plain.open('rb') as source, locked.open('wb') as destination:
            OOXMLFile(source).encrypt(password, destination)
        encrypted = locked.read_bytes()
        with pytest.raises(ValueError, match='Password required'):
            create_unlocked_copy(locked, publish)
        with pytest.raises(ValueError, match='Incorrect password'):
            create_unlocked_copy(locked, publish, password='wrong')
        result = create_unlocked_copy(locked, publish, password=password)
        assert result.read_bytes() == plain.read_bytes()
        assert locked.read_bytes() == encrypted
    with ZipFile(docx, 'a') as document:
        document.writestr('_xmlsignatures/sig1.xml', '<Signature/>')
    with pytest.raises(ValueError, match='digital signature'):
        create_unlocked_copy(docx, publish)
    encrypted_office = tmp_path / 'corrupt.xlsx'
    encrypted_office.write_bytes(bytes.fromhex('D0CF11E0A1B11AE1'))
    with pytest.raises(ValueError, match='unsupported protection'):
        create_unlocked_copy(encrypted_office, publish)
    assert not list(tmp_path.glob('.intersos-unlock-*'))


def test_batch_speed_counts_transferred_bytes_and_expires_without_progress(tmp_path, monkeypatch):
    blocked, release = Event(), Event()
    clock = [20]
    monkeypatch.setattr(legal_download_queue, 'time', SimpleNamespace(time=time.time, monotonic=lambda: clock[0]))

    class SlowResponse(Response):
        def read1(self, size):
            blocked.set()
            assert release.wait(5)
            return super().read1(size)

    @contextmanager
    def transport(url, headers):
        yield SlowResponse(PNG), url

    queue = make_queue(tmp_path / 'state', transport)
    try:
        queue.submit(str(tmp_path), 3, [row(1)])
        assert blocked.wait(5)
        active = queue.snapshot()
        assert active['batches'][0]['downloadBytesPerSecond'] == 64 // 3
        page = queue.snapshot_page()
        assert page['speed'] == 64 // 3 and page['transfers'] == 1 and page['sizes']['downloadedBytes'] == 64
        assert active['batches'][0]['completedBytes'] == 0
        assert active['batches'][0]['downloadedBytes'] == 0
        assert active['batches'][0]['unfinishedBytes'] == 64
        clock[0] += 3
        stalled = queue.snapshot(known=active['revision'])
        assert stalled['batches'][0]['downloadBytesPerSecond'] == 0
        release.set()
        wait_for(queue, lambda items: items[0]['status'] == 'completed')
        summary, = queue.snapshot()['batches']
        assert summary['completedBytes'] == summary['downloadedBytes'] == len(PNG)
        assert summary['unfinishedBytes'] == 0
    finally:
        release.set()
        queue.close()


def test_queue_page_and_case_files_preserve_legacy_queue(tmp_path, monkeypatch):
    queue = make_queue(tmp_path / 'state', Mock())
    app = FastAPI()
    app.include_router(legal_download_api.router)
    monkeypatch.setattr(legal_download_api, 'get_queue', lambda: queue)
    try:
        queue.action('pauseAll', [])
        queue.submit(str(tmp_path), 3, [row(number) for number in range(1, 26)])
        with TestClient(app) as client:
            root = '/api/legal/downloads'
            first = client.get(root, params={'view': 'page'}).json()
            assert [item['row'] for item in first['items']] == list(range(1, 21))
            assert first['counts'] == {'all': 25, 'active': 25}
            assert first['matched'] == 25
            assert first['transfers'] == first['speed'] == 0
            assert client.get(root, params={'view': 'page', 'revision': first['revision']}).json() == {'revision': first['revision']}
            second = client.get(root, params={'view': 'page', 'page': 1, 'status': 'active', 'revision': first['revision']}).json()
            assert [item['row'] for item in second['items']] == list(range(21, 26))
            ids = [first['items'][0]['id'], second['items'][0]['id']]
            paused = client.post(root + '/actions?view=page&status=paused', json={'action': 'pause', 'ids': ids}).json()
            assert [item['id'] for item in paused['items']] == ids
            assert len(client.get(root + '/case-files', params={'caseId': '0080888.0'}).json()) == 25
            assert len(client.get(root + '?view=current').json()['items']) == 25
            for job in queue.jobs.values():
                if job.row in (1, 21):
                    job.received = 20 if job.row == 1 else 5
                elif job.row >= 22:
                    job.status = 'completed'
                    job.received, job.saved_bytes = {22: (300, 200), 23: (100, 40), 24: (10, 14), 25: (30, None)}[job.row]
                    if job.row == 22:
                        job.batch_id = 'previous'
                        job.session_id = ''
                    if job.row == 23:
                        job.original_filename = 'retained.pdf'
                queue._save(job)
            sizes = {'downloadedBytes': 165, 'completedOriginalBytes': 140, 'finalBytes': 84}
            assert client.get(root + '?view=page').json()['sizes'] == sizes
            assert client.get(root + '?view=page&status=active&page=1').json()['sizes'] == sizes
            assert client.post(root + '/totals/reset').json()['downloaded'] == 0
            assert client.get(root + '?view=page&status=completed').json()['sizes'] == sizes
            cleared = client.post(root + '/actions?view=page', json={'action': 'clear', 'clearStatus': 'completed'}).json()
            assert cleared['sizes'] == {'downloadedBytes': 25, 'completedOriginalBytes': 0, 'finalBytes': 0}
    finally:
        queue.close()


def test_paused_queue_sources_survive_restart_and_follow_each_batch(tmp_path, monkeypatch):
    root = tmp_path / 'state'
    link = 'https://files.example.test/file.pdf?signature=synthetic%2Fvalue'
    queue = make_queue(root, Mock())
    monkeypatch.setattr(queue, '_dispatch', lambda: None)
    try:
        workbook = queue.submit(str(tmp_path), 3, [row(1), row(2)], 'Cases.xlsx', 'Legal Services')
        app = FastAPI()
        app.include_router(legal_download_api.router)
        monkeypatch.setattr(legal_download_api, 'get_queue', lambda: queue)
        with TestClient(app) as client:
            response = client.post('/api/legal/downloads?view=page', json={
                'folder': str(tmp_path), 'rows': [row(5).model_dump()], 'source': 'Dataset.csv',
                'sheet': 'Cases', 'sourceOrigin': 'workspace',
            })
            assert response.status_code == 200
            dataset_id = response.json()['submittedBatchId']
        pasted = queue.submit(str(tmp_path), 3, [row(3, link=link)], 'Pasted URLs')
        legacy = queue.submit(str(tmp_path), 3, [row(4)])
        manual = [item['id'] for item in legacy['items'] if item['row'] in (2, 4)]
        queue.action('pause', manual)
    finally:
        queue.close()

    queue = make_queue(root, Mock())
    monkeypatch.setattr(queue, '_dispatch', lambda: None)
    try:
        snapshot = queue.snapshot_page(status='paused')
        by_row = {item['row']: item for item in snapshot['items']}
        assert by_row[1]['pausedSource'] == by_row[2]['pausedSource'] == {
            'kind': 'spreadsheet', 'name': 'Cases.xlsx', 'sheet': 'Legal Services',
        }
        assert 'url' not in by_row[1]
        assert by_row[3]['pausedSource'] == {'kind': 'links', 'url': link}
        assert 'pausedSource' not in by_row[4]
        assert by_row[5]['pausedSource'] == {'kind': 'workspace', 'name': 'Dataset.csv', 'sheet': 'Cases'}
        assert snapshot['batches'] == [{'id': pasted['submittedBatchId'], 'source': 'Pasted URLs', 'sheet': '', 'resumable': 1}]
        assert snapshot['restorableBatch']['id'] == legacy['submittedBatchId']
        resumed = queue.action('resumeBatch', [], batch_id=pasted['submittedBatchId'], current_only=True, page_view=(0, 'all'))
        active = next(item for item in resumed['items'] if item['row'] == 3)
        assert active['status'] == 'queued' and 'pausedSource' not in active
        assert resumed['batches'] == [{'id': dataset_id, 'source': 'Dataset.csv', 'sheet': 'Cases', 'sourceOrigin': 'workspace', 'resumable': 1}]
        resumed = queue.action('resumeBatch', [], batch_id=dataset_id, current_only=True, page_view=(0, 'all'))
        assert resumed['batches'] == [{'id': workbook['submittedBatchId'], 'source': 'Cases.xlsx', 'sheet': 'Legal Services', 'resumable': 1}]
    finally:
        queue.close()


def test_finished_history_cache_reuses_protected_records_and_expires_after_write(tmp_path):
    state = tmp_path / 'state'
    decrypt = Mock(side_effect=lambda data: data)

    def open_queue():
        return DownloadQueue(state, encrypt=lambda data: data, decrypt=decrypt)

    queue = open_queue()
    try:
        with queue.db:
            for number in range(25):
                queue._write(legal_download_queue.Download(str(number), number, '', '', '', str(tmp_path), 'test', 'test.pdf',
                                                           status='completed', received=32))
    finally:
        queue.close()

    queue = open_queue()
    assert queue.totals()['completed'] == 25
    queue.close()

    decrypt.reset_mock()
    queue = open_queue()
    try:
        assert decrypt.call_count == 1
        assert queue.totals()['downloaded'] == 800
        queue.action('clear', [], clear_status='completed')
    finally:
        queue.close()

    queue = open_queue()
    try:
        assert queue.snapshot()['items'] == []
        assert queue.totals()['completed'] == 25
    finally:
        queue.close()


def test_totals_reset_during_transfer_and_persists_through_restart_and_retry(tmp_path, monkeypatch):
    blocked, release = Event(), Event()
    calls = []

    class SlowResponse(Response):
        def read1(self, size):
            blocked.set()
            assert release.wait(5)
            return super().read1(size)

    @contextmanager
    def transport(url, headers):
        calls.append(headers)
        if len(calls) == 2:
            yield Response(b'', status=404), url
        else:
            yield SlowResponse(PNG) if not headers and len(calls) == 1 else Response(PNG), url

    state = tmp_path / 'state'
    queue = make_queue(state, transport, retry_delays=())
    app = FastAPI()
    app.include_router(legal_download_api.router)
    monkeypatch.setattr(legal_download_api, 'get_queue', lambda: queue)
    try:
        queue.submit(str(tmp_path), 3, [row(1)])
        assert blocked.wait(5)
        with TestClient(app) as client:
            root = '/api/legal/downloads/totals'
            assert client.get(root).json()['downloaded'] == 64
            reset = client.post(root + '/reset').json()
            epoch = reset.pop('resetAt')
            assert epoch and all(value == 0 for value in reset.values())
        release.set()
        items = wait_for(queue, lambda items: items[0]['status'] == 'completed')
        saved = queue.completed_path(items[0]['id'])
        queue.action('clear', [], clear_status='completed')
    finally:
        release.set()
        queue.close()

    queue = make_queue(state, transport, retry_delays=())
    try:
        totals = queue.totals()
        assert totals['resetAt'] == epoch
        assert totals['downloaded'] == len(PNG) - 64
        assert totals['completed'] == 1
        assert totals['original'] == totals['final'] == len(PNG)
        assert saved.read_bytes() == PNG
        queue.submit(str(tmp_path), 3, [row(2, link='https://files.example.test/other.png')])
        items = wait_for(queue, lambda items: any(item['status'] == 'failed' for item in items))
        assert queue.totals()['failed'] == 1
        failed = next(item for item in items if item['status'] == 'failed')
        queue.action('retry', [failed['id']])
        wait_for(queue, lambda items: all(item['status'] == 'completed' for item in items))
        assert queue.totals()['downloaded'] == len(PNG) * 2 - 64
        assert queue.totals()['completed'] == 2
        assert queue.totals()['failed'] == 0
    finally:
        queue.close()
