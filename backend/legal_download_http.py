from __future__ import annotations

import codecs
import http.client
import ipaddress
import re
import socket
import struct
import time
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

from .legal_download_import import extension_hint, parse_link, url_attachment_name


MEDIA_EXTENSIONS = {
    'image/jpeg': '.jpg', 'image/tiff': '.tif', 'image/heic': '.heic', 'image/heif': '.heif',
    'application/msword': '.doc', 'application/vnd.ms-excel': '.xls', 'application/vnd.ms-powerpoint': '.ppt',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': '.xlsx',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation': '.pptx',
    'text/csv': '.csv', 'application/csv': '.csv', 'text/tab-separated-values': '.tsv', 'text/plain': '.txt',
    'audio/mpeg': '.mp3', 'audio/mp4': '.m4a', 'video/mp4': '.mp4', 'video/quicktime': '.mov',
}
TEXT_EXTENSIONS = {'.csv', '.tsv', '.txt'}
ISO_MEDIA_EXTENSIONS = {'.mp4', '.m4a', '.mov'}
# Legacy Office files and password-protected modern Office documents use the same compound container.
COMPOUND_OFFICE_EXTENSIONS = {'.doc', '.xls', '.ppt', '.docx', '.xlsx', '.pptx', '.docm', '.xlsm', '.pptm'}
OPEN_DOCUMENT_TYPES = {b'application/vnd.oasis.opendocument.' + name: extension for name, extension in (
    (b'text', '.odt'), (b'spreadsheet', '.ods'), (b'presentation', '.odp'),
)}
OFFICE_PARTS = {
    b'word/document.xml': ('.docx', b'word/vbaProject.bin', '.docm'),
    b'xl/workbook.xml': ('.xlsx', b'xl/vbaProject.bin', '.xlsm'),
    b'ppt/presentation.xml': ('.pptx', b'ppt/vbaProject.bin', '.pptm'),
}


class DownloadError(Exception):
    def __init__(self, reason, next_action, *, temporary=False, recheck=False, retry_after=0, size_limit=False):
        super().__init__(reason)
        self.next_action = next_action
        self.temporary = temporary
        self.recheck = recheck
        self.retry_after = retry_after
        self.size_limit = size_limit


def http_download_error(status, retry_after=None):
    reason, next_action = {
        401: ('The file host requires sign-in', 'Get a fresh direct attachment link that can be opened without signing in.'),
        403: ('The file host denied access', 'Check that you can open the attachment and replace the link if it has expired.'),
        404: ('The attachment could not be found', 'Check that the attachment still exists and replace the link.'),
        410: ('The attachment is no longer available at this link', 'Get a new link from the source record and use Replace link.'),
        408: ('The file host timed out', 'Wait briefly, then retry.'),
        429: ('The file host is limiting requests', 'Wait a few minutes, then retry. Use 3 simultaneous downloads if the limit persists.'),
    }.get(status, ('The file host returned an error', 'Open the link to check that it still downloads the attachment, then retry.'))
    if 500 <= status <= 599:
        reason, next_action = 'The file host reported a server error', 'Wait for the file host to recover, then retry.'
    delay = 0
    if retry_after:
        try:
            delay = int(retry_after) if retry_after.isdecimal() else parsedate_to_datetime(retry_after).timestamp() - time.time()
        except (ValueError, OverflowError, OSError):
            pass
    temporary = status in (408, 429, 500, 502, 503, 504)
    return DownloadError(f'{reason} (HTTP {status}).', next_action, temporary=temporary, recheck=400 <= status < 600, retry_after=max(0, delay))


def public_connection(parts):
    host = parts.hostname.encode('idna').decode('ascii')
    port = parts.port or (443 if parts.scheme == 'https' else 80)
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise DownloadError('The file host name could not be resolved.', 'Check the link and your internet connection, then retry.', recheck=True) from exc
    if not addresses or any(not ipaddress.ip_address(address[4][0].split('%', 1)[0]).is_global for address in addresses):
        raise DownloadError('The link must point to a public file host.', 'Use a direct HTTP or HTTPS attachment link from the source record.')

    def connect_to_validated_address(_origin, timeout, source_address):
        for family, socktype, protocol, _, address in addresses:
            connection = socket.socket(family, socktype, protocol)
            try:
                connection.settimeout(timeout)
                if source_address:
                    connection.bind(source_address)
                connection.connect(address)
                return connection
            except OSError as exc:
                last_error = exc
                connection.close()
        raise last_error

    connection_type = http.client.HTTPSConnection if parts.scheme == 'https' else http.client.HTTPConnection
    connection = connection_type(host, port, timeout=8)
    connection._create_connection = connect_to_validated_address
    return connection


@contextmanager
def open_attachment(url, headers):
    for _ in range(6):
        parts = parse_link(url)
        connection = public_connection(parts)
        try:
            target = parts.path or '/'
            if parts.query:
                target += '?' + parts.query
            connection.request('GET', target, headers={
                'User-Agent': 'INTERSOS-Legal-Platform', 'Accept-Encoding': 'identity', **headers,
            })
            with connection.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308):
                    location = response.headers.get('Location')
                    if not location:
                        raise DownloadError('The file host redirected without a destination.', 'Replace the link with a direct attachment link.')
                    url = urljoin(url, location)
                    continue
                yield response, url
                return
        finally:
            connection.close()
    raise DownloadError('The file link redirected too many times.', 'Replace the link with a direct attachment link.')


def text_sample(data):
    try:
        encoding = 'utf-16' if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else 'utf-8-sig'
        text = codecs.getincrementaldecoder(encoding)().decode(data)
    except UnicodeError:
        return None
    return text if all(character.isprintable() or character in '\r\n\t' for character in text) else None


def file_extension(data, headers, url, original_url=None):
    media = headers.get_content_type()
    url_extensions = [extension_hint(url_attachment_name(parse_link(link).path), allow_bare=True)
                      for link in (url, original_url) if link]
    filename_hint = extension_hint(headers.get_filename() or '')
    media_hint = MEDIA_EXTENSIONS.get(media) if headers.get('Content-Type') else None
    if media_hint == '.txt' and any(hint and hint not in TEXT_EXTENSIONS for hint in url_extensions):
        media_hint = None
    hints = [filename_hint, *url_extensions, media_hint]
    if data.startswith(b'%PDF-'):
        detected = '.pdf'
    elif data.startswith((b'PK\x03\x04', b'PK\x05\x06')):
        detected = '.zip'
    elif data.startswith((b'Rar!\x1a\x07\x00', b'Rar!\x1a\x07\x01\x00')):
        detected = '.rar'
    elif data.startswith(b'7z\xbc\xaf\x27\x1c'):
        detected = '.7z'
    elif data.startswith(b'\x1f\x8b\x08'):
        detected = '.gz'
    elif data.startswith(b'{\\rtf'):
        detected = '.rtf'
    elif data.startswith(b'\x89PNG\r\n\x1a\n'):
        detected = '.png'
    elif data.startswith(b'\xff\xd8\xff'):
        detected = '.jpg'
    elif data.startswith((b'GIF87a', b'GIF89a')):
        detected = '.gif'
    elif data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        detected = '.webp'
    elif data.startswith((b'II*\x00', b'MM\x00*', b'II+\x00', b'MM\x00+')):
        detected = '.tif'
    elif data.startswith(b'BM') and len(data) >= 26 and int.from_bytes(data[14:18], 'little') in (12, 40, 52, 56, 64, 108, 124):
        detected = '.bmp'
    elif data[4:8] == b'ftyp' and data[8:12] in (b'avif', b'avis', b'heic', b'heix', b'hevc', b'hevx', b'mif1', b'msf1'):
        detected = {b'avif': '.avif', b'avis': '.avif', b'mif1': '.heif', b'msf1': '.heif'}.get(data[8:12], '.heic')
    elif data.startswith(b'RIFF') and data[8:12] == b'WAVE':
        detected = '.wav'
    elif data.startswith(b'ID3') or (len(data) > 2 and data[0] == 0xff and data[1] & 0xe0 == 0xe0 and '.mp3' in hints):
        detected = '.mp3'
    elif data[4:8] == b'ftyp' and data[8:12] in (b'isom', b'iso2', b'mp41', b'mp42', b'avc1', b'M4A ', b'qt  '):
        detected = {b'M4A ': '.m4a', b'qt  ': '.mov'}.get(data[8:12]) or next((hint for hint in hints if hint in ISO_MEDIA_EXTENSIONS), '.mp4')
    elif data.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'):
        detected = next((hint for hint in hints if hint in COMPOUND_OFFICE_EXTENSIONS), None)
    else:
        text = text_sample(data)
        if media in ('text/html', 'application/xhtml+xml') or (text is not None and re.match(r'\s*<(?:!doctype\s+html|html\b|head\b|body\b|title\b|script\b)', text, re.I)):
            raise DownloadError('The link opened a web page instead of an attachment.', 'Copy the direct attachment link from the source record.', recheck=True)
        if '.docx' in hints and (media == 'application/json' or media.endswith('+json') or
                                (text and re.match(r'\s*\{\s*"(?:errors?|message|status)"\s*:', text, re.I))):
            raise DownloadError('The file host returned a JSON response instead of the Word document.',
                                'Use Open link to check access, then replace the link with a fresh direct download link.', recheck=True)
        if '.docx' in hints and not data:
            raise DownloadError('The file host returned an empty response instead of the Word document.',
                                'Check that the attachment still exists and retry with a fresh direct download link.', recheck=True)
        detected = next((hint for hint in hints if hint in TEXT_EXTENSIONS), None) if text is not None else None
    if not detected:
        raise DownloadError('The link did not return a supported attachment format.', 'Check the file format and replace the link with one that downloads the attachment directly.', recheck=True)

    aliases = {'.jpeg': '.jpg', '.tiff': '.tif', '.heif': '.heic'}
    for preferred in (*url_extensions, filename_hint, media_hint):
        if preferred and aliases.get(preferred, preferred) == aliases.get(detected, detected):
            return preferred
    return detected


def completed_file_extension(path, extension):
    if extension != '.zip':
        return extension
    with path.open('rb') as file:
        # OpenDocument packages store their uncompressed MIME type as the first entry.
        header = file.read(128)
        if header.startswith(b'PK\x03\x04') and len(header) >= 38:
            method = struct.unpack_from('<H', header, 8)[0]
            size, name_length, extra_length = struct.unpack_from('<IHH', header, 22)
            start = 38 + extra_length
            if method == 0 and name_length == 8 and header[30:38] == b'mimetype' and start + size <= len(header):
                extension = OPEN_DOCUMENT_TYPES.get(header[start:start + size], '.zip')
                if extension != '.zip':
                    return extension

        # Read only a bounded central directory and never extract archive members.
        length = file.seek(0, 2)
        file.seek(max(0, length - 65_557))
        tail = file.read()
        end = tail.rfind(b'PK\x05\x06')
        while end >= 0:
            if len(tail) - end >= 22:
                disk, directory_disk, local_entries, entries, size, offset, comment = struct.unpack_from('<4H2IH', tail, end + 4)
                if end + 22 + comment == len(tail):
                    break
            end = tail.rfind(b'PK\x05\x06', 0, end)
        if end == -1 or disk or directory_disk or local_entries != entries or size > 1024 * 1024 or offset + size != length - len(tail) + end:
            return '.zip'
        file.seek(offset)
        directory = file.read(size)

    names = set()
    offset = 0
    for _ in range(entries):
        if offset + 46 > len(directory) or not directory.startswith(b'PK\x01\x02', offset):
            return '.zip'
        name_length, extra_length, comment_length = struct.unpack_from('<3H', directory, offset + 28)
        offset += 46
        names.add(directory[offset:offset + name_length])
        offset += name_length + extra_length + comment_length
    if offset == len(directory) and b'[Content_Types].xml' in names:
        for main, (standard, macro_part, macro) in OFFICE_PARTS.items():
            if main in names:
                return macro if macro_part in names else standard
    return '.zip'


def response_size(headers):
    length = headers.get('Content-Length')
    if length is None:
        return None
    if not re.fullmatch(r'[0-9]{1,18}', length):
        raise DownloadError('The file host reported an invalid file size.', 'Try the link again or ask the file owner for a fresh copy.')
    return int(length)


def resume_validator(headers):
    etag = headers.get('ETag', '')
    if etag.startswith('"') and etag.endswith('"'):
        return 'ETag', etag
    return None


def resumed_size(headers, offset, validator, previous_size):
    match = re.fullmatch(r'bytes ([0-9]{1,18})-([0-9]{1,18})/([0-9]{1,18})', headers.get('Content-Range', ''))
    if headers.get(validator[0]) != validator[1] or not match:
        return None
    start, end, size = map(int, match.groups())
    length = response_size(headers)
    if start != offset or end != size - 1 or start > end or (length is not None and length != size - offset):
        return None
    return size if previous_size in (None, size) else None
