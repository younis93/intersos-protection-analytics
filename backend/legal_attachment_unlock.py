from __future__ import annotations

import shutil
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.dom import minidom
from xml.parsers.expat import ExpatError
from zipfile import BadZipFile, ZipFile, is_zipfile

from msoffcrypto.exceptions import DecryptionError, FileFormatError, InvalidKeyError
from msoffcrypto.format.ooxml import OOXMLFile
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PyPdfError


SUPPORTED_SUFFIXES = {'.pdf', '.docx', '.xlsx'}
WORD_NAMESPACES = {'http://schemas.openxmlformats.org/wordprocessingml/2006/main', 'http://purl.oclc.org/ooxml/wordprocessingml/main'}
EXCEL_NAMESPACES = {'http://schemas.openxmlformats.org/spreadsheetml/2006/main', 'http://purl.oclc.org/ooxml/spreadsheetml/main'}
OFFICE_CONTAINER = bytes.fromhex('D0CF11E0A1B11AE1')
XML_PART_LIMIT = 32 * 1024 * 1024


class OpeningPasswordRequired(ValueError):
    pass


def is_encrypted_attachment(path: Path):
    with path.open('rb') as handle:
        suffix = path.suffix.lower()
        if suffix == '.pdf':
            return PdfReader(handle).is_encrypted
        if suffix in ('.docx', '.xlsx') and handle.read(8) == OFFICE_CONTAINER:
            document = OOXMLFile(handle)
            with closing(document.file):
                return document.is_encrypted()
    return False


def _unlock_pdf(source: Path, output: Path, password: str):
    with source.open('rb') as handle:
        reader = PdfReader(handle)
        if not reader.is_encrypted:
            raise ValueError('This PDF has no password restrictions to remove.')
        if not reader.decrypt(password):
            if password:
                raise ValueError('Incorrect password. Enter the password used to open this PDF.')
            raise OpeningPasswordRequired('Password required. This PDF is encrypted with a password to open.')
        if '/Perms' in reader.root_object or any(field.get('/FT') == '/Sig' and field.get('/V') for field in (reader.get_fields() or {}).values()):
            raise ValueError('This PDF has a signature or certification that must be preserved.')
        page_count = len(reader.pages)
        PdfWriter(clone_from=reader).write(output)
    with output.open('rb') as handle:
        result = PdfReader(handle)
        if result.is_encrypted or not page_count or len(result.pages) != page_count:
            raise ValueError('The unlocked PDF could not be verified.')


def _office_protection(part, suffix):
    if suffix == '.docx' and part == 'word/settings.xml':
        return WORD_NAMESPACES, {'documentProtection', 'writeProtection'}
    if suffix == '.xlsx' and part == 'xl/workbook.xml':
        return EXCEL_NAMESPACES, {'workbookProtection'}
    if suffix == '.xlsx' and part.startswith('xl/worksheets/') and part.endswith('.xml') and '/' not in part.removeprefix('xl/worksheets/'):
        return EXCEL_NAMESPACES, {'sheetProtection', 'protectedRanges'}
    return None


def _unlock_xml(raw, namespaces, names):
    with minidom.parseString(raw) as xml:
        if xml.doctype:
            raise ValueError('This document uses an unsupported XML format.')
        root = xml.documentElement
        protections = [node for node in root.childNodes if node.namespaceURI in namespaces and node.localName in names]
        if not protections:
            return None
        for node in protections:
            root.removeChild(node)
            node.unlink()
        return xml.toxml(encoding='utf-8')


def _decrypt_office(source: Path, output: Path, password: str, expected: str):
    with source.open('rb') as handle:
        if handle.read(8) != OFFICE_CONTAINER:
            raise ValueError('This file is not a supported Word document or Excel workbook.')
        try:
            document = OOXMLFile(handle)
        except (FileFormatError, OSError) as exc:
            raise ValueError('This Office file could not be read or uses unsupported protection.') from exc
        with closing(document.file):
            if document.type not in ('agile', 'standard'):
                raise ValueError('This Office file uses unsupported encryption.')
            if not password:
                raise OpeningPasswordRequired('Password required. Enter the password used to open this Office file.')
            try:
                document.load_key(password=password, verify_password=True)
            except InvalidKeyError as exc:
                raise ValueError('Incorrect password. Enter the password used to open this Office file.') from exc
            with output.open('wb') as handle_out:
                document.decrypt(handle_out, verify_integrity=True)
    with ZipFile(output) as copy:
        if expected not in copy.namelist() or copy.testzip() is not None:
            raise ValueError('The decrypted Office copy could not be verified.')


def _unlock_office(source: Path, output: Path, password: str):
    suffix = source.suffix.lower()
    expected = 'word/document.xml' if suffix == '.docx' else 'xl/workbook.xml'
    if not is_zipfile(source):
        _decrypt_office(source, output, password, expected)
        return
    changed = False
    with ZipFile(source) as original, ZipFile(output, 'w') as copy:
        members = original.infolist()
        paths = {member.filename for member in members}
        if expected not in paths or len(paths) != len(members):
            raise ValueError('This Office file has an unsupported package structure.')
        if any(path.lower().startswith('_xmlsignatures/') for path in paths):
            raise ValueError('This Office file has a digital signature that must be preserved.')
        for member in members:
            settings = _office_protection(member.filename, suffix)
            replacement = None
            if settings:
                if member.file_size > XML_PART_LIMIT:
                    raise ValueError('A protected Office file section is too large to safely edit.')
                replacement = _unlock_xml(original.read(member), *settings)
            if replacement is not None:
                copy.writestr(member, replacement)
                changed = True
            else:
                with original.open(member) as contents, copy.open(member, 'w', force_zip64=member.file_size >= 2 ** 31) as target:
                    shutil.copyfileobj(contents, target)
        copy.comment = original.comment
    if not changed:
        raise ValueError('This Office file has no supported editing restrictions to remove.')
    with ZipFile(output) as copy:
        if copy.testzip() is not None:
            raise ValueError('The unlocked Office copy could not be verified.')


def create_unlocked_copy(source: Path, publish, *, password: str = ''):
    suffix = source.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError('Unlocked copies are available for PDF, DOCX, and XLSX files.')
    with NamedTemporaryFile(prefix='.intersos-unlock-', suffix=suffix, dir=source.parent, delete=False) as temp:
        output = Path(temp.name)
    try:
        try:
            if suffix == '.pdf':
                _unlock_pdf(source, output, password)
            else:
                _unlock_office(source, output, password)
        except (BadZipFile, DecryptionError, ExpatError, PyPdfError, RuntimeError) as exc:
            raise ValueError('This file could not be read or uses unsupported protection.') from exc
        number = 1
        while True:
            sequence = '' if number == 1 else f' ({number})'
            destination = source.with_name(f'{source.stem} (unlocked){sequence}{source.suffix}')
            try:
                publish(output, destination)
                return destination
            except FileExistsError:
                number += 1
    finally:
        output.unlink(missing_ok=True)
