from __future__ import annotations

import csv
import io
import re
import unicodedata
from contextlib import contextmanager
from itertools import islice
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

from openpyxl import load_workbook
from openpyxl.packaging.relationship import get_dependents, get_rels_path
from openpyxl.utils.cell import range_boundaries
from openpyxl.xml.functions import iterparse

from .file_security import validate_xlsx_archive


MAX_ROWS = 20_000
PREVIEW_WINDOW_ROWS = 5_000
MAX_COLUMNS = 512
ATTACHMENT_COLUMN_SCAN_VERSION = 2
ARCHIVE_EXTENSIONS = {'.zip', '.rar', '.7z', '.gz'}
EXTENSIONS = ({'.pdf', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.tif', '.tiff', '.bmp', '.heic', '.heif', '.avif',
               '.docx', '.xlsx', '.pptx', '.docm', '.xlsm', '.pptm', '.doc', '.xls', '.ppt', '.odt', '.ods', '.odp',
               '.rtf', '.csv', '.tsv', '.txt', '.mp3', '.wav', '.mp4', '.m4a', '.mov'} | ARCHIVE_EXTENSIONS)
FIELDS = ('caseId', 'name', 'url')
BENEFICIARY_NAME_COLUMN = -1
ATTACHMENT_FIELD_GROUP = -2
BENEFICIARY_NAME_HEADER = {'index': BENEFICIARY_NAME_COLUMN, 'label': 'Name from Beneficiaries'}
UNSAFE_FILENAME_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')
LITERAL_HYPERLINK = re.compile(r'^=\s*(?:_xlfn\.)?HYPERLINK\s*\(\s*"((?:[^"]|"")*)"\s*[,;)]', re.IGNORECASE)


def parse_link(value):
    try:
        if len(value) > 8192 or re.search(r'[\s\x00-\x1f\x7f\\]', value):
            raise ValueError
        parts = urlsplit(value)
        port = parts.port
        if (parts.scheme in ('http', 'https') and parts.hostname and parts.username is None
                and parts.password is None and not parts.fragment and port != 0):
            return parts
    except ValueError:
        pass
    raise ValueError('Enter a valid HTTP(S) file link.')


def extension_hint(filename, *, allow_bare=False):
    name = filename.replace('\\', '/').rsplit('/', 1)[-1].lower()
    if allow_bare and '.' + name in EXTENSIONS:
        return '.' + name
    extension = name if name in EXTENSIONS else Path(name).suffix
    return extension if extension in EXTENSIONS else ''


def url_attachment_name(path):
    return unquote(path).replace('\\', '/').rsplit('/', 1)[-1].strip()


def clean_filename_stem(value):
    stem = unicodedata.normalize('NFC', value)
    stem = UNSAFE_FILENAME_CHARACTERS.sub('_', stem).strip(' .')[:100].rstrip(' .')
    device = stem.split('.', 1)[0].rstrip(' ')
    if re.fullmatch(r'(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9\u00b9\u00b2\u00b3])', device, re.IGNORECASE):
        stem = ('_' + stem)[:100].rstrip(' .')
    return stem


def filename_stem(case_id, name):
    return clean_filename_stem(f'{case_id} - {name}')


def custom_filename_stem(values):
    label = ' - '.join(value for value in values if value)
    extension = extension_hint(label)
    if extension:
        label = label[:-len(extension)]
    return clean_filename_stem(label)


def group_folder_names(values):
    bases = {value: clean_filename_stem(value) or 'Unspecified' for value in values}
    reserved = {base.casefold() for base in bases.values()}
    used = set()
    next_number = {}
    folders = {}
    for value in sorted(bases, key=lambda value: (value.casefold(), value)):
        base = bases[value]
        folder = base
        key = base.casefold()
        if key in used:
            number = next_number.get(key, 2)
            while True:
                suffix = f' ({number})'
                folder = base[:100 - len(suffix)].rstrip(' .') + suffix
                if folder.casefold() not in used and folder.casefold() not in reserved:
                    break
                number += 1
            next_number[key] = number + 1
        used.add(folder.casefold())
        folders[value] = folder
    return folders


def preview_pasted_links(text):
    rows, seen = [], set()
    for number, line in enumerate(text.splitlines(), 1):
        url = line.strip()
        if not url:
            continue
        if len(rows) >= MAX_ROWS:
            raise ValueError(f'Paste up to {MAX_ROWS:,} links at a time.')
        stem, extension, error = '', '', ''
        duplicate, website_folder = False, ''
        try:
            parsed = parse_link(url)
            website_folder = clean_filename_stem(parsed.hostname or '')
            name = url_attachment_name(parsed.path)
            extension = extension_hint(name, allow_bare=True)
            stem = clean_filename_stem(name[:-len(extension)] if extension else name)
            if not stem or stem == '-':
                stem = f'Attachment {len(rows) + 1:03d}'
            duplicate = url in seen
            if duplicate:
                error = 'This link is already in the pasted list.'
            seen.add(url)
        except ValueError as exc:
            error = str(exc)
        rows.append({'row': number, 'caseId': '', 'name': '', 'url': url, 'filename': stem + extension,
                     'filenameStem': stem, 'extension': extension, 'error': error,
                     'duplicate': duplicate, 'websiteFolder': website_folder})
    return rows


def download_key(case_id, url, stem):
    return ('case', case_id, url) if case_id else ('filename', stem.casefold(), url)


def cell_text(cell, role=None):
    if not hasattr(cell, 'value'):
        return str(cell or '').strip()
    if role == 'url' and getattr(cell, 'hyperlink', None) and cell.hyperlink.target:
        return cell.hyperlink.target.strip()
    value = cell.value
    if role == 'url' and cell.data_type == 'f' and isinstance(value, str):
        match = LITERAL_HYPERLINK.match(value)
        return match[1].replace('""', '"').strip() if match else ''
    if value is None or cell.data_type == 'f':
        return ''
    if role == 'caseId' and isinstance(value, (int, float)) and not isinstance(value, bool):
        if int(value) == value:
            return str(int(value)).zfill(len(cell.number_format)) if re.fullmatch(r'0+', cell.number_format) else str(int(value))
    return str(value).strip()


def header_mapping(headers):
    scores = {field: {} for field in FIELDS}
    for column in headers:
        label = ' '.join(unicodedata.normalize('NFKC', column['label']).casefold().split())
        english = label.split('/', 1)[0].strip()
        if label in ('case id', 'caseid') or english == 'case id':
            scores['caseId'][column['index']] = 2
        elif english == 'beneficiary id':
            scores['caseId'][column['index']] = 1
        if english in ('name', 'full name', 'beneficiary name') and ':' not in label:
            scores['name'][column['index']] = 1
        if re.match(r'^secured documents files\b.*:\s*url$', label):
            scores['url'][column['index']] = 2
        elif label in ('url', 'file url', 'attachment url', 'download url'):
            scores['url'][column['index']] = 1
    result = {}
    for field, options in scores.items():
        best = [index for index, score in options.items() if score == max(options.values())]
        result[field] = best[0] if len(best) == 1 else None
    return result


@contextmanager
def source_sheets(raw, filename):
    source = io.BytesIO(raw) if isinstance(raw, bytes) else raw
    source.seek(0)
    suffix = Path(filename).suffix.lower()
    if suffix == '.csv':
        encoding = 'utf-16' if source.read(2) in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig'
        source.seek(0)
        text = io.TextIOWrapper(source, encoding=encoding, errors='surrogateescape', newline='')
        def repair(line):
            return re.sub(r'[\udc80-\udcff]+', lambda value: value[0].encode('utf-8', 'surrogateescape').decode('cp1252'), line)
        try:
            try:
                dialect = csv.Sniffer().sniff(repair(text.read(16384)), delimiters=',;\t')
            except csv.Error:
                dialect = csv.excel
            text.seek(0)
            # Sniffer can infer doublequote=False from a sample without escaped
            # quotes, which breaks quoted notes with escaped quotes later on.
            yield [(Path(filename).stem, csv.reader(map(repair, text), dialect, doublequote=True))]
        finally:
            text.detach()
    elif suffix == '.xlsx':
        validate_xlsx_archive(source, limit_expanded_size=False)
        source.seek(0)
        book = load_workbook(source, read_only=True, keep_links=False)
        try:
            def workbook_rows(sheet):
                if sheet.max_column and sheet.max_column > MAX_COLUMNS:
                    raise ValueError(f'Use a worksheet with {MAX_COLUMNS} columns or fewer.')
                links, ranges = workbook_hyperlinks(book._archive, sheet._worksheet_path)
                for number, cells in enumerate(sheet.iter_rows(), 1):
                    if len(cells) > MAX_COLUMNS:
                        raise ValueError(f'Use a worksheet with {MAX_COLUMNS} columns or fewer.')
                    row_links = links.get(number, {})
                    if ranges:
                        row_links = dict(row_links)
                        for first_row, last_row, first_col, last_col, target in ranges:
                            if first_row <= number <= last_row:
                                row_links.update((column, target) for column in range(first_col, min(last_col, len(cells)) + 1))
                    if row_links:
                        cells = list(cells)
                        for column, target in row_links.items():
                            if column <= len(cells):
                                cell = cells[column - 1]
                                cells[column - 1] = SimpleNamespace(value=cell.value, data_type=cell.data_type, number_format=getattr(cell, 'number_format', ''), hyperlink=SimpleNamespace(target=target))
                    yield cells

            yield [(sheet.title, workbook_rows(sheet)) for sheet in book.worksheets if sheet.sheet_state == 'visible']
        finally:
            book.close()
    else:
        raise ValueError('Choose an .xlsx workbook or .csv file.')


def workbook_hyperlinks(archive, sheet_path):
    rels_path = get_rels_path(sheet_path)
    if rels_path not in archive.namelist():
        return {}, []
    relationships = get_dependents(archive, rels_path)
    targets = {rel.Id: rel.Target for rel in relationships if rel.Type.endswith('/hyperlink') and rel.TargetMode == 'External'}
    if not targets:
        return {}, []
    links = {}
    ranges = []
    namespace = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    with archive.open(sheet_path) as source:
        group = None
        for event, node in iterparse(source, events=('start', 'end')):
            tag = node.tag.rsplit('}', 1)[-1]
            if event == 'start' and tag in ('sheetData', 'hyperlinks'):
                group = node
            if event != 'end':
                continue
            if tag == 'hyperlink' and (reference := node.get('ref')) and (target := targets.get(node.get(f'{{{namespace}}}id'))):
                first_col, first_row, last_col, last_row = range_boundaries(reference)
                if first_row == last_row and first_col == last_col:
                    links.setdefault(first_row, {})[first_col] = target
                elif first_row and first_col and last_row and last_col:
                    ranges.append((first_row, last_row, first_col, last_col, target))
            if group is not None and tag in ('row', 'hyperlink'):
                group.clear()
            node.clear()
    return links, ranges


def sheet_headers(rows):
    for number, cells in enumerate(rows, 1):
        labels = [cell_text(cell) for cell in cells]
        if any(labels):
            headers = [{'index': index, 'label': label} for index, label in enumerate(labels) if label]
            return number, headers
    return 0, []


def detect_attachment_columns(rows, headers):
    remaining = {header['index'] for header in headers}
    detected = set()
    for cells in rows:
        if not remaining:
            break
        found = set()
        for index in remaining:
            if index >= len(cells):
                continue
            value = cell_text(cells[index], 'url')
            if value.lower().startswith(('https://', 'http://')):
                try:
                    parse_link(value)
                except ValueError:
                    continue
                found.add(index)
        remaining.difference_update(found)
        detected.update(found)
    return sorted(detected)


def inspect_source(raw, filename):
    with source_sheets(raw, filename) as sheets:
        if not sheets:
            raise ValueError('The workbook has no visible sheets.')
        result = []
        for title, rows in sheets:
            _, headers = sheet_headers(rows)
            filename_columns = [column['index'] for column in headers if column['label'].strip().casefold() == 'filename base']
            result.append({'name': title, 'headers': headers, 'mapping': header_mapping(headers),
                           'attachmentColumns': detect_attachment_columns(rows, headers),
                           'attachmentColumnScanVersion': ATTACHMENT_COLUMN_SCAN_VERSION,
                           'filenameColumn': filename_columns[0] if len(filename_columns) == 1 else None})
        return {'sheets': result}


def preview_source_values(raw, filename, sheet, column, role=None):
    with source_sheets(raw, filename) as sheets:
        rows = next((rows for title, rows in sheets if title == sheet), None)
        if rows is None:
            raise ValueError('Choose a visible sheet.')
        header_row, headers = sheet_headers(rows)
        if not any(header['index'] == column for header in headers):
            raise ValueError('Choose a spreadsheet column.')
        return {number: value for number, cells in enumerate(rows, header_row + 1)
                if column < len(cells) and (value := cell_text(cells[column], role))}


def attachment_filename(stem, label, separator):
    label = clean_filename_stem(label)
    if not stem:
        return label
    if not label:
        return stem
    if len(stem) + len(separator) + len(label) <= 100:
        return clean_filename_stem(separator.join((stem, label)))
    label = label[:50].rstrip(' .')
    separator = separator[:100 - len(label) - 1]
    stem = stem[:100 - len(separator) - len(label)].rstrip(' .')
    return clean_filename_stem(separator.join((stem, label)))


def preview_source(raw, filename, sheet, mapping, filename_columns=None, beneficiary_names=None, include_source_values=False,
                   manual_filename=False, *, filename_parts=None, separator=' - ', group_by=None, group_columns=None,
                   attachment_columns=None, include_attachment_field=False, row_offset=0, row_limit=None, whole_sheet=False):
    with source_sheets(raw, filename) as sheets:
        rows = next((rows for title, rows in sheets if title == sheet), None)
        if rows is None:
            raise ValueError('Choose a visible sheet.')
        header_row, headers = sheet_headers(rows)
        header_labels = {column['index']: column['label'] for column in headers}
        columns = set(header_labels)
        multi = attachment_columns is not None
        url_columns = {part.column: part.label for part in attachment_columns} if multi else {mapping.get('url'): ''}
        if multi and (not url_columns or len(url_columns) != len(attachment_columns) or not url_columns.keys() <= columns):
            raise ValueError('Choose one or more distinct attachment columns.')
        scoped = multi and (len(url_columns) > 1 or include_attachment_field)
        field_labels = {index: label.strip() or header_labels[index] for index, label in url_columns.items()} if multi else {}
        if beneficiary_names is not None:
            columns.add(BENEFICIARY_NAME_COLUMN)
        folder_columns = group_columns if group_columns is not None else ([] if group_by is None else [group_by])
        allowed_group_columns = columns - url_columns.keys() - {BENEFICIARY_NAME_COLUMN}
        if multi:
            allowed_group_columns.add(ATTACHMENT_FIELD_GROUP)
        if (len(folder_columns) > 5 or len(set(folder_columns)) != len(folder_columns)
                or not set(folder_columns) <= allowed_group_columns):
            raise ValueError('Choose up to five distinct spreadsheet columns for folders.')
        if (filename_parts is not None or multi) and UNSAFE_FILENAME_CHARACTERS.search(separator):
            raise ValueError('Choose a separator without characters Windows forbids in filenames.')
        pattern_columns = [part.column for part in filename_parts or [] if part.kind == 'column']
        if filename_parts is not None:
            expected = 'column' if manual_filename else 'field'
            if any(part.kind not in (expected, 'text') for part in filename_parts):
                raise ValueError('Choose filename parts for the selected naming mode.')
            if not manual_filename and sorted(part.field for part in filename_parts if part.kind == 'field') != ['caseId', 'name']:
                raise ValueError('Include Case ID and Name once each in the automatic filename.')
            filename_columns = pattern_columns if manual_filename else None
        assigned = [mapping.get(role) for role in ('caseId', 'name') if mapping.get(role) is not None]
        custom = manual_filename or filename_columns is not None
        if (set(mapping) != set(FIELDS) or len(set(assigned)) != len(assigned) or not set(assigned) <= columns
                or not url_columns.keys() <= columns or any(index in url_columns for index in assigned) or (not custom and len(assigned) != 2)):
            raise ValueError('Choose a different column for each required field.')
        if filename_columns is not None and (not (filename_columns or manual_filename) or len(set(filename_columns)) != len(filename_columns)
                                             or not set(filename_columns) <= columns or any(index in url_columns for index in filename_columns)):
            raise ValueError('Choose one or more distinct filename columns, separate from the URL column.')
        linked_name = mapping['name'] == BENEFICIARY_NAME_COLUMN or BENEFICIARY_NAME_COLUMN in (filename_columns or [])
        if BENEFICIARY_NAME_COLUMN in (mapping['caseId'], mapping['url']) or (linked_name and mapping['caseId'] is None):
            raise ValueError('Choose a Case ID column to match names from Beneficiaries.')
        if linked_name:
            from .legal_platform import clean_id
        filename_base = len(filename_columns or []) == 1 and any(
            column['index'] == filename_columns[0] and column['label'].strip().casefold() == 'filename base' for column in headers)
        preview = []
        grouped = []
        sibling_values = {}
        window = min(row_limit or PREVIEW_WINDOW_ROWS, MAX_ROWS // len(url_columns))
        records = enumerate(rows, header_row + 1)
        if not folder_columns and not whole_sheet:
            records = islice(records, row_offset, row_offset + window + 1)
        count = 0
        has_more = False
        for number, cells in records:
            def read_column(index, role):
                return cell_text(cells[index], role) if index is not None and 0 <= index < len(cells) else ''

            links = [(index, read_column(index, 'url')) for index in url_columns]
            folder_columns_values = tuple(read_column(index, 'caseId') for index in folder_columns)
            folders_by_attachment = {}
            if folder_columns:
                for index, url in links:
                    if not url:
                        continue
                    values = tuple(field_labels[index] if column == ATTACHMENT_FIELD_GROUP else value
                                   for column, value in zip(folder_columns, folder_columns_values))
                    folders_by_attachment[index] = values
                    for depth, value in enumerate(values):
                        sibling_values.setdefault(values[:depth], set()).add(value)
            if number <= header_row + row_offset:
                continue
            if not whole_sheet and count == window:
                has_more = True
                if not folder_columns:
                    break
                continue
            count += 1
            case_id = read_column(mapping['caseId'], 'caseId')
            if linked_name:
                case_id = clean_id(case_id)
            key = case_id if linked_name else ''
            linked = beneficiary_names.get(key) if linked_name else ''
            name = (linked or '') if mapping['name'] == BENEFICIARY_NAME_COLUMN else read_column(mapping['name'], 'name')
            if whole_sheet and not any(url for _, url in links):
                continue
            if multi:
                links = [(index, url) for index, url in links if url]
                if not links:
                    continue
            values = {'caseId': case_id, 'name': name}
            parts = [(linked or '') if index == BENEFICIARY_NAME_COLUMN else case_id if index == mapping['caseId'] else read_column(index, 'caseId')
                     for index in (filename_columns or [])]
            if not any(values.values()) and not any(url for _, url in links) and not any(parts) and not any(cell_text(cell) for cell in cells):
                continue
            id_fallback = not custom and mapping['name'] == BENEFICIARY_NAME_COLUMN and not name
            required = () if custom else ('caseId',) if id_fallback else ('caseId', 'name')
            missing_fields = [field for field in required if not values[field]]
            if filename_parts is not None:
                columns_by_index = dict(zip(filename_columns or [], parts))
                pieces = []
                for part in filename_parts:
                    if part.kind == 'text':
                        value = part.text.strip()
                    elif part.kind == 'field':
                        value = values[part.field]
                    else:
                        value = columns_by_index[part.column]
                    if value:
                        pieces.append((part.kind, value))
                label = separator.join(value for _, value in pieces)
                if custom and pieces and pieces[-1][0] == 'column' and not filename_base:
                    extension_in_label = extension_hint(label)
                    if extension_in_label:
                        label = label[:-len(extension_in_label)]
                base_stem = clean_filename_stem(label)
            elif filename_base:
                base_stem = clean_filename_stem(parts[0])
            elif custom:
                base_stem = custom_filename_stem(parts)
            elif id_fallback:
                base_stem = clean_filename_stem(case_id)
            else:
                base_stem = filename_stem(case_id, name)
            if base_stem == '-':
                base_stem = ''

            source_values = {}
            if include_source_values and any(url for _, url in links):
                for index in header_labels:
                    role = 'url' if index in url_columns else 'caseId' if index == mapping['caseId'] else None
                    value = read_column(index, role)
                    if value:
                        source_values[str(index)] = value

            for index, url in links:
                missing = missing_fields if url else [*missing_fields, 'url']
                error = 'Missing ' + ', '.join({'caseId': 'Case ID', 'name': 'Name', 'url': 'URL'}[field] for field in missing) + '.' if missing else ''
                extension = ''
                if not error:
                    try:
                        extension = extension_hint(unquote(parse_link(url).path))
                        if len(case_id) > 1024 or len(name) > 1024:
                            error = 'Case ID and Name must each be 1,024 characters or fewer.'
                    except ValueError as exc:
                        error = str(exc)
                original_field = header_labels[index] if multi else ''
                field_label = field_labels.get(index, '')
                stem = base_stem
                if include_attachment_field and multi:
                    safe_field = clean_filename_stem(field_label) or f'Attachment {index + 1}'
                    stem = attachment_filename(stem, safe_field, separator)
                if not error and not stem and not manual_filename:
                    error = 'The selected filename columns have no usable value.' if custom else 'The Case ID and Name must make a usable filename.'
                row = {'row': number, **values, 'url': url, 'filename': stem + extension if stem and not error else '', 'error': error}
                if multi:
                    row.update(attachmentColumn=index, attachmentField=original_field, fieldScoped=scoped)
                if include_source_values and url:
                    row['sourceValues'] = source_values
                if extension and not error:
                    row['extension'] = extension
                if (custom or id_fallback or filename_parts is not None or multi) and not error:
                    row['filenameStem'] = stem
                if linked_name and not linked and key and url:
                    warning = 'Conflicting names for this Case ID in Beneficiaries.' if key in beneficiary_names else 'No beneficiary name found for this Case ID.'
                    row['warning'] = warning + (' Using Case ID for the filename.' if id_fallback and not error else '')
                if index in folders_by_attachment:
                    grouped.append((row, folders_by_attachment[index]))
                preview.append(row)
        if grouped:
            folders = {parent: group_folder_names(values) for parent, values in sibling_values.items()}
            for row, values in grouped:
                row['groupFolder'] = '/'.join(folders[values[:depth]][value] for depth, value in enumerate(values))
        result = {'rows': preview}
        if not whole_sheet and (row_limit is not None or has_more):
            result['window'] = {'offset': row_offset, 'size': window, 'count': count, 'hasMore': has_more}
        return result
