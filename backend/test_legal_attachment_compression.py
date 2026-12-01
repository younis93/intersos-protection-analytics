from __future__ import annotations

import errno
import io
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier, Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Link
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from . import legal_attachment_compression, legal_download_api, legal_download_queue
from .legal_attachment_compression import jpegtran_path, optimize_attachment, optimize_png
from .test_legal_downloads import Response, make_queue, row, wait_for


def png_bytes():
    picture = Image.new('RGBA', (256, 128), (20, 40, 60, 75))
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text('Description', 'Synthetic attachment')
    output = io.BytesIO()
    picture.save(output, 'PNG', pnginfo=metadata, compress_level=0)
    return output.getvalue()


def test_optimizer_allows_twenty_active_files(tmp_path, monkeypatch):
    started = Barrier(20, timeout=3)

    def optimize(*args):
        started.wait()
        return 'unchanged', ''

    monkeypatch.setattr(legal_attachment_compression, '_run_managed', optimize)
    with ThreadPoolExecutor(max_workers=20) as executor:
        jobs = [executor.submit(optimize_attachment, '.png', tmp_path / 'original.png', tmp_path / f'{index}.png', lambda: not started.broken)
                for index in range(20)]
        assert all(job.result() == ('unchanged', '') for job in jobs)


def pdf_bytes(*, protected=False, encrypted=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=300)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    content = DecodedStreamObject()
    content.set_data(b'BT /F1 12 Tf 20 100 Td (Synthetic attachment) Tj ET\n' + b'1 1 m 2 2 l S\n' * 300)
    page.replace_contents(content)
    writer.add_outline_item(title='Attachment', page_number=0)
    writer.add_annotation(0, Link(rect=(10, 10, 40, 30), url='https://example.test/document'))
    writer.add_metadata({'/Title': 'Synthetic attachment'})
    if protected:
        writer.root_object[NameObject('/Perms')] = DictionaryObject()
    if encrypted:
        writer.encrypt('fixture password')
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.mark.parametrize('extension', ['.png', '.jpg', '.pdf'])
def test_lossless_codecs_preserve_content(tmp_path, extension):
    if extension == '.jpg' and not jpegtran_path():
        pytest.skip('Local jpegtran is not staged')
    source = tmp_path / f'input{extension}'
    output = tmp_path / f'output{extension}'
    if extension == '.jpg':
        picture = Image.new('RGB', (256, 128), (10, 30, 100))
        exif = Image.Exif()
        exif[274] = 3
        picture.save(source, quality=90, optimize=False, exif=exif, comment=b'attachment fixture')
    else:
        source.write_bytes(png_bytes() if extension == '.png' else pdf_bytes())
    assert optimize_attachment(extension, source, output, lambda: True) == ('optimized', '')
    assert output.stat().st_size < source.stat().st_size
    if extension == '.pdf':
        original, actual = PdfReader(source), PdfReader(output)
        assert len(actual.pages) == 1
        assert actual.pages[0].extract_text() == original.pages[0].extract_text() == 'Synthetic attachment'
        assert actual.pages[0]['/Annots'][0].get_object()['/A']['/URI'] == 'https://example.test/document'
        assert actual.outline[0].title == 'Attachment'
        assert actual.metadata.title == original.metadata.title
    else:
        with Image.open(source) as original, Image.open(output) as result:
            assert original.size == result.size and original.mode == result.mode
            assert original.tobytes() == result.tobytes()
            if extension == '.png':
                assert result.info['Description'] == original.info['Description']
            else:
                assert result.getexif()[274] == original.getexif()[274]
                assert result.info['comment'] == original.info['comment']


@pytest.mark.parametrize('extension', ['.jpg', '.png', '.pdf', '.rgba.png'])
@pytest.mark.parametrize('mode, width', [('smaller', 1280), ('extra_small', 960)])
def test_smaller_presets_can_reduce_raster_resolution(tmp_path, extension, mode, width):
    source = tmp_path / f'input{extension}'
    output = tmp_path / f'output{extension}'
    source_image = Image.effect_noise((2600, 1750), 45).convert('RGB')
    if extension == '.rgba.png':
        source_image.putalpha(94)
    if extension.endswith('.png'):
        source_image.save(source, compress_level=1)
    else:
        source_image.save(source, quality=96)
    kind = source.suffix
    assert optimize_attachment(kind, source, output, lambda: True, mode) == ('optimized', '')
    assert output.stat().st_size < source.stat().st_size * .65
    if extension == '.pdf':
        original, result = PdfReader(source), PdfReader(output)
        assert result.pages[0].mediabox == original.pages[0].mediabox
        assert result.pages[0].images[0].image.width == width
    else:
        with Image.open(output) as result:
            assert result.width == width
            if extension == '.rgba.png':
                assert result.convert('RGBA').getpixel((10, 10))[3] == 94


@pytest.mark.parametrize('already_compressed', [False, True])
@pytest.mark.parametrize('mode, width', [('smaller', 1280), ('extra_small', 960)])
def test_sample_measurement_matches_the_same_preset_in_queue(tmp_path, monkeypatch, already_compressed, mode, width):
    source = io.BytesIO()
    if already_compressed:
        Image.effect_noise((925, 610), 24).save(source, 'JPEG', quality=50, optimize=True)
    else:
        Image.effect_noise((1800, 1200), 40).save(source, 'JPEG', quality=96)
    data = source.getvalue()

    @contextmanager
    def transport(url, headers):
        yield Response(data), url

    queue = make_queue(tmp_path / 'state', transport)
    monkeypatch.setattr(legal_download_api, 'queue', queue)
    app = FastAPI()
    app.include_router(legal_download_api.router)
    url = 'https://files.example.test/sample.jpg'
    try:
        with TestClient(app) as client:
            endpoint = '/api/legal/downloads'
            options = {'url': url, 'convertTo': 'jpeg'}
            balanced = client.post(endpoint + '/compression-preview', json={**options, 'mode': 'balanced'}).json()
            smaller = client.post(endpoint + '/compression-preview', json={**options, 'mode': mode}).json()
            assert smaller['originalBytes'] == balanced['originalBytes'] == len(data)
            assert 0 < smaller['savedBytes'] < balanced['savedBytes'] <= len(data)
            if already_compressed:
                assert 100_000 < len(data) < 130_000
                assert balanced['status'] == 'unchanged'
                assert smaller['outputExtension'] == '.jpg'
            else:
                assert balanced['status'] == 'optimized'
            assert not queue.snapshot()['items']
            response = client.post(endpoint, json={'folder': str(tmp_path), 'rows': [row(2, url).model_dump()],
                                                   'compress': True, 'compressionMode': mode, 'convertTo': 'jpeg'})
            assert response.status_code == 200
            completed, = wait_for(queue, lambda entries: entries[0]['status'] == 'completed')
            assert completed['compression']['mode'] == mode
            assert completed['compression']['savedBytes'] == smaller['savedBytes']
            saved = queue.completed_path(completed['id'])
            assert saved.stat().st_size == smaller['savedBytes']
            with Image.open(saved) as optimized:
                assert optimized.width <= (925 if already_compressed else width)
    finally:
        queue.close()


def test_extra_small_keeps_original_when_conversion_does_not_save_space(tmp_path, monkeypatch):
    source, output = tmp_path / 'source.jpg', tmp_path / 'candidate.webp'
    source.write_bytes(b'original')

    def larger_candidate(kind, source_path, output_path, should_continue, mode, target):
        assert (mode, target) == ('extra_small', 'webp')
        output_path.write_bytes(b'larger candidate')
        return 'candidate', ''

    monkeypatch.setattr(legal_attachment_compression, '_run_managed', larger_candidate)
    status, message = optimize_attachment('.jpg', source, output, lambda: True, 'extra_small', convert_to='webp')
    assert status == 'unchanged' and 'Using the source file' in message
    assert source.read_bytes() == b'original'


@pytest.mark.parametrize('processed', [False, True])
def test_preview_can_use_a_verified_saved_original_when_the_link_stops_working(tmp_path, processed):
    data = png_bytes()
    url = 'https://files.example.test/sample.png'
    link_available = True

    @contextmanager
    def transport(link, headers):
        yield Response(data if link_available else b'attachment no longer available'), link

    queue = make_queue(tmp_path / 'state', transport)
    try:
        expected = queue.compression_preview(url, 'smaller', lambda: False)
        item, = queue.submit(str(tmp_path), 3, [row(2, url)], compress=processed, keep_original=processed)['items']
        wait_for(queue, lambda entries: entries[0]['status'] == 'completed')
        link_available = False
        result = queue.compression_preview(url, 'smaller', lambda: False)
        assert result == {**expected, 'source': 'saved-original'}
        original = queue.completed_path(item['id'], original=processed)
        original.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        with pytest.raises(legal_download_queue.DownloadError, match='did not return a supported attachment format'):
            queue.compression_preview(url, 'smaller', lambda: False)
    finally:
        queue.close()


@pytest.mark.parametrize('reason', ['encrypted', 'protected', 'unsupported', 'invalid'])
def test_nonoptimizable_files_are_saved_byte_for_byte(tmp_path, reason):
    extension = '.pdf' if reason != 'unsupported' else '.gif'
    if reason == 'invalid':
        data = b'%PDF-1.4\ninvalid'
    elif reason == 'unsupported':
        data = b'GIF89a unsupported fixture'
    else:
        data = pdf_bytes(encrypted=reason == 'encrypted', protected=reason == 'protected')

    @contextmanager
    def transport(url, headers):
        yield Response(data), url

    queue = make_queue(tmp_path / 'state', transport)
    try:
        download = row(2, 'https://files.example.test/attachment' + extension)
        item, = queue.submit(str(tmp_path), 3, [download], compress=True, keep_original=True)['items']
        result, = wait_for(queue, lambda entries: entries[0]['status'] == 'completed')
        assert result['compression']['status'] == ('fallback' if reason == 'invalid' else 'skipped')
        assert not result['compression']['originalFilename']
        assert queue.completed_path(item['id']).read_bytes() == data
    finally:
        queue.close()


@pytest.mark.parametrize('keep_original, group', [(True, None), (True, 'Project A'), (False, None)])
def test_queue_saves_smaller_file_and_optional_original(tmp_path, keep_original, group):
    data = png_bytes()

    @contextmanager
    def transport(url, headers):
        yield Response(data), url

    destination = tmp_path / group if group else tmp_path
    original_folder = destination / 'Original Files'
    original_folder.mkdir(parents=True)
    existing = original_folder / '0080888 - Synthetic.png'
    existing.write_bytes(b'an existing file')
    queue = make_queue(tmp_path / 'state', transport)
    try:
        attachment = row(2, name='Synthetic').model_copy(update={'groupFolder': group})
        item, = queue.submit(str(tmp_path), 3, [attachment], compress=True, keep_original=keep_original)['items']
        result, = wait_for(queue, lambda entries: entries[0]['status'] == 'completed')
        assert result['folder'] == str(destination)
        assert result['received'] == len(data)
        assert result['compression']['status'] == 'optimized'
        assert result['compression']['savedBytes'] < len(data)
        summary, = queue.snapshot()['batches']
        assert summary['downloadedBytes'] == len(data)
        assert summary['completedBytes'] == result['compression']['savedBytes']
        assert summary['unfinishedBytes'] == 0
        assert summary['originalCopyBytes'] == (len(data) if keep_original else 0)
        assert existing.read_bytes() == b'an existing file'
        if keep_original:
            assert queue.completed_path(item['id']).name.endswith(' (2).png')
            original = queue.completed_path(item['id'], original=True)
            assert original.parent == original_folder
            assert original.read_bytes() == data
        else:
            assert not result['compression']['originalFilename']
    finally:
        queue.close()


def test_no_savings_keeps_one_original(tmp_path):
    source, output = tmp_path / 'fixture.png', tmp_path / 'small.png'
    source.write_bytes(png_bytes())
    optimize_png(source, output)
    data = output.read_bytes()

    @contextmanager
    def transport(url, headers):
        yield Response(data), url

    queue = make_queue(tmp_path / 'state', transport)
    try:
        item, = queue.submit(str(tmp_path), 3, [row(2)], compress=True, keep_original=True)['items']
        result, = wait_for(queue, lambda entries: entries[0]['status'] == 'completed')
        assert result['compression']['status'] == 'unchanged'
        assert result['compression']['savedBytes'] == len(data)
        assert not result['compression']['originalFilename']
        assert queue.completed_path(item['id']).read_bytes() == data
    finally:
        queue.close()


@pytest.mark.parametrize('source_format,target,extension', [('PNG', 'webp', '.webp'), ('HEIF', 'png', '.png'), ('JPEG', 'png', '.png')])
def test_image_conversion_matches_preview_and_keeps_the_source(tmp_path, source_format, target, extension):
    from pillow_heif import register_heif_opener

    register_heif_opener()
    image = Image.new('RGBA', (96, 64), (20, 40, 60, 75)) if source_format == 'PNG' else Image.effect_noise((96, 64), 75).convert('RGB')
    content = io.BytesIO()
    image.save(content, source_format, **({'quality': 10} if source_format == 'JPEG' else {}))
    data = content.getvalue()
    source_extension = {'PNG': '.png', 'HEIF': '.heic', 'JPEG': '.jpg'}[source_format]
    download = row(2, 'https://files.example.test/attachment' + source_extension)

    @contextmanager
    def transport(url, headers):
        yield Response(data), url

    queue = make_queue(tmp_path / 'state', transport)
    try:
        preview = queue.compression_preview(download.url, 'lossless', lambda: False, convert_to=target, compress=False)
        assert preview['status'] == 'converted'
        assert preview['outputExtension'] == extension
        if source_format == 'JPEG':
            assert preview['savedBytes'] > len(data)
        item, = queue.submit(str(tmp_path), 3, [download], convert_to=target, keep_original=True)['items']
        result, = wait_for(queue, lambda entries: entries[0]['status'] == 'completed')
        output = queue.completed_path(item['id'])
        original = queue.completed_path(item['id'], original=True)
        assert output.suffix == extension
        assert output.stat().st_size == preview['savedBytes'] == result['compression']['savedBytes']
        assert original.suffix == source_extension
        assert original.parent.name == 'Original Files'
        assert original.read_bytes() == data
        with Image.open(output) as converted:
            assert converted.format == target.upper()
            if source_format == 'PNG':
                assert converted.getpixel((0, 0)) == (20, 40, 60, 75)
    finally:
        queue.close()


@pytest.mark.parametrize('action', ['pause', 'cancel'])
def test_optimization_can_pause_or_cancel_without_downloading_again(tmp_path, monkeypatch, action):
    data = png_bytes()
    optimizing = Event()
    release = Event()
    network_calls = []

    @contextmanager
    def transport(url, headers):
        network_calls.append(url)
        yield Response(data), url

    def wait_in_optimizer(kind, source, output, should_continue, mode, **options):
        optimize_png(source, output)
        optimizing.set()
        assert release.wait(5)
        return ('optimized', '') if should_continue() else ('interrupted', '')

    monkeypatch.setattr(legal_download_queue, 'optimize_attachment', wait_in_optimizer)
    root = tmp_path / 'state'
    queue = make_queue(root, transport)
    try:
        item, = queue.submit(str(tmp_path), 3, [row(2)], compress=True)['items']
        assert optimizing.wait(5)
        assert queue.snapshot()['items'][0]['status'] == 'optimizing'
        queue.action(action, [item['id']])
        release.set()
        status = 'paused' if action == 'pause' else 'cancelled'
        wait_for(queue, lambda entries: entries[0]['status'] == status)
        assert bool(list(tmp_path.glob('*.part'))) is (action == 'pause')
        assert not list(tmp_path.glob('*.optimized.part'))
    finally:
        release.set()
        queue.close()
    if action == 'pause':
        reopened = make_queue(root, transport)
        try:
            reopened.action('resume', [item['id']])
            wait_for(reopened, lambda entries: entries[0]['status'] == 'completed')
            assert len(network_calls) == 1
        finally:
            reopened.close()


def test_restart_finishes_original_copy_after_optimized_file_was_published(tmp_path, monkeypatch):
    data = png_bytes()

    @contextmanager
    def transport(url, headers):
        yield Response(data), url

    move = legal_download_queue.publish_file

    def deny_original(source, destination):
        if destination.parent.name == 'Original Files':
            raise PermissionError(errno.EACCES, 'fixture permission error', str(destination))
        move(source, destination)

    root = tmp_path / 'state'
    queue = make_queue(root, transport)
    monkeypatch.setattr(legal_download_queue, 'publish_file', deny_original)
    try:
        item, = queue.submit(str(tmp_path), 3, [row(2)], compress=True, keep_original=True)['items']
        wait_for(queue, lambda entries: entries[0]['status'] == 'failed')
        assert len(list(tmp_path.glob('*.png'))) == 1
    finally:
        queue.close()
    monkeypatch.setattr(legal_download_queue, 'publish_file', move)
    reopened = make_queue(root, transport)
    try:
        assert reopened.snapshot()['items'][0]['status'] == 'completed'
        assert reopened.completed_path(item['id'], original=True).read_bytes() == data
        assert len(list(tmp_path.glob('*.png'))) == 1
        assert len(list((tmp_path / 'Original Files').glob('*.png'))) == 1
    finally:
        reopened.close()
