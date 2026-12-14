from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import os
import sqlite3
from threading import Event, Lock
from typing import Literal
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, Field, SecretStr, StrictInt, ValidationError
from starlette.concurrency import run_in_threadpool

from .legal_download_import import ATTACHMENT_COLUMN_SCAN_VERSION, BENEFICIARY_NAME_COLUMN, BENEFICIARY_NAME_HEADER, MAX_COLUMNS, PREVIEW_WINDOW_ROWS, inspect_source, parse_link, preview_pasted_links, preview_source, preview_source_values
from .legal_attachment_unlock import create_unlocked_copy
from .legal_download_queue import DEFAULT_DOWNLOAD_LIMIT, DownloadQueue, publish_file, transfer_failure


router = APIRouter(prefix='/api/legal/downloads')
queue_lock = Lock()
queue = None
_queue_root = None
_queue_protection = {}
WORKSPACE_SOURCE_PREFIX = 'workspace:'
CompressionMode = Literal['lossless', 'balanced', 'smaller', 'extra_small']
ConversionFormat = Literal['webp', 'jpeg', 'png']


def set_download_root(root, *, protection=None):
    global _queue_root, _queue_protection
    with queue_lock:
        if queue is not None:
            raise RuntimeError('Configure the download root before opening the queue.')
        _queue_root = root
        _queue_protection = protection or {}


def download_root():
    if _queue_root is not None:
        return _queue_root
    from .legal_workspace import app_data_dir
    return app_data_dir() / 'downloads'


def get_queue():
    global queue
    with queue_lock:
        if queue is None:
            if os.name != 'nt' and not _queue_protection:
                raise HTTPException(503, 'The Downloads queue requires the desktop app.')
            try:
                queue = DownloadQueue(download_root(), **_queue_protection)
            except Exception:
                raise HTTPException(503, 'The local Downloads queue could not be opened for this user.') from None
        return queue


def current_download_queue():
    with queue_lock:
        return queue


def warm_saved_download_queue():
    if os.name == 'nt' and (download_root() / 'queue.sqlite3').is_file():
        try:
            get_queue()
        except HTTPException:
            pass  # The Downloads page can retry and report a connection error.


def close_queue():
    global queue
    with queue_lock:
        if queue is not None:
            queue.close()
            queue = None


def current_workspace(request):
    load_workspace = getattr(request.app.state, 'legal_download_workspace', None)
    return load_workspace() if load_workspace else None


def workspace_spreadsheets(workspace):
    if workspace is None:
        return {}
    datasets = sorted(workspace.source_files, key=lambda dataset: (dataset != 'legalservices', dataset))
    return {f'{WORKSPACE_SOURCE_PREFIX}{workspace.data_revision}:{dataset}': (f'{dataset}.csv', workspace.source_files[dataset])
            for dataset in datasets}


def read_workspace_spreadsheet(workspace, source_id):
    source = workspace_spreadsheets(workspace).get(source_id)
    if source is None:
        raise HTTPException(404, 'The Legal Platform data source changed. Choose a spreadsheet from the current source.')
    return source


def beneficiary_name_source(workspace, filename):
    if workspace is None:
        return None
    from .legal_platform import versioned_dataset_name
    dataset = versioned_dataset_name(filename)
    if not dataset or dataset[0] != 'legalservices':
        return None
    frame = getattr(workspace, 'frames', {}).get('beneficiaries')
    case, name = 'Case ID', 'Name (Filter Color Red)'
    return (frame, case, name) if frame is not None and {case, name}.issubset(frame.columns) else None


def include_beneficiary_name(details, workspace):
    if beneficiary_name_source(workspace, details['name']) is None:
        return details
    return {**details, 'sheets': [
        {**sheet, 'headers': [*sheet['headers'], BENEFICIARY_NAME_HEADER], 'mapping': {
            **sheet['mapping'], 'name': BENEFICIARY_NAME_COLUMN if sheet['mapping']['caseId'] is not None else sheet['mapping']['name'],
        }} for sheet in details['sheets']
    ]}


def beneficiary_name_lookup(source):
    from pandas import isna
    from .legal_platform import clean_id
    frame, case_column, name_column = source
    names = {}
    for case, name in frame[[case_column, name_column]].itertuples(index=False, name=None):
        case, name = clean_id(case), '' if isna(name) else str(name).strip()
        if not case or not name:
            continue
        if case not in names:
            names[case] = name
        elif names[case] is not None and ' '.join(names[case].casefold().split()) != ' '.join(name.casefold().split()):
            names[case] = None
    return names


async def parse_source(parser, *args, **kwargs):
    try:
        return await run_in_threadpool(parser, *args, **kwargs)
    except (UnicodeError, csv.Error, BadZipFile, InvalidFileException, ParseError, KeyError, OverflowError):
        raise HTTPException(400, 'Unable to read this spreadsheet. Save it as an intact .xlsx or .csv file and try again.') from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(503, 'The spreadsheet could not be opened locally. Check available space or import it again.') from None


def parse_cached_source(local_queue, source_id, parser, *args, **kwargs):
    with local_queue.open_source(source_id) as (raw, name):
        return parser(raw, name, *args, **kwargs)


@router.post('/inspect')
async def inspect_download_source(request: Request, file: UploadFile = File(...)):
    name = file.filename or ''
    try:
        result = await parse_source(inspect_source, file.file, name)
        local_queue = await run_in_threadpool(get_queue)
        source_id = await run_in_threadpool(local_queue.remember_source, name, file.file, result['sheets'])
    except (OSError, sqlite3.Error):
        raise HTTPException(503, 'The spreadsheet could not be saved locally. Check available space and try again.') from None
    finally:
        await file.close()
    return include_beneficiary_name(local_queue.source_details(source_id), current_workspace(request))


@router.get('/sources')
def imported_spreadsheets(request: Request):
    workspace = [{'id': source_id, 'name': name, 'origin': 'workspace'}
                 for source_id, (name, _) in workspace_spreadsheets(current_workspace(request)).items()]
    return {'sources': workspace + get_queue().list_sources()}


@router.get('/sources/{source_id}')
async def imported_spreadsheet(source_id: str, request: Request):
    workspace = current_workspace(request)
    if source_id.startswith(WORKSPACE_SOURCE_PREFIX):
        name, raw = read_workspace_spreadsheet(workspace, source_id)
        details = await parse_source(inspect_source, raw, name)
        return include_beneficiary_name({'id': source_id, 'name': name, 'origin': 'workspace', 'fingerprint': hashlib.sha256(raw).hexdigest(), **details}, workspace)
    try:
        local_queue = await run_in_threadpool(get_queue)
        details = await run_in_threadpool(local_queue.source_details, source_id)
        if any('attachmentColumns' not in sheet or sheet.get('attachmentColumnScanVersion') != ATTACHMENT_COLUMN_SCAN_VERSION
               for sheet in details['sheets']):
            refreshed = await parse_source(parse_cached_source, local_queue, source_id, inspect_source)
            await run_in_threadpool(local_queue.update_source_sheets, source_id, refreshed['sheets'])
            details = {**details, **refreshed}
        return include_beneficiary_name(details, workspace)
    except KeyError:
        raise HTTPException(404, 'This imported spreadsheet is no longer available.') from None


class SpreadsheetRename(BaseModel):
    displayName: str = Field(max_length=120)


@router.patch('/sources/{source_id}')
def rename_imported_spreadsheet(source_id: str, body: SpreadsheetRename):
    name = body.displayName.strip()
    if not name or any(ord(character) < 32 or ord(character) == 127 for character in name):
        raise HTTPException(400, 'Enter a spreadsheet name.')
    try:
        return get_queue().rename_source(source_id, name)
    except KeyError:
        raise HTTPException(404, 'This imported spreadsheet is no longer available.') from None


class FilenameColumn(BaseModel):
    kind: Literal['column']
    column: StrictInt


class FilenameField(BaseModel):
    kind: Literal['field']
    field: Literal['caseId', 'name']


class FilenameText(BaseModel):
    kind: Literal['text']
    text: str = Field(max_length=100)


class PreviewNaming(BaseModel):
    parts: list[FilenameColumn | FilenameField | FilenameText] = Field(max_length=1024)
    separator: str = Field(default=' - ', max_length=100)


class AttachmentColumn(BaseModel):
    column: StrictInt
    label: str = Field(default='', max_length=100)


class AttachmentSelection(BaseModel):
    columns: list[AttachmentColumn] = Field(min_length=1, max_length=MAX_COLUMNS)
    includeField: bool | None = None


@router.post('/preview')
async def preview_download_source(request: Request, sheet: str = Form(...), mapping: str = Form(...), filenameColumns: str | None = Form(None),
                                  sourceId: str | None = Form(None), file: UploadFile | None = File(None),
                                  includeSourceValues: bool = Form(False), manualFilename: bool = Form(False),
                                  filenamePattern: str | None = Form(None), groupBy: int | None = Form(None), groupColumns: str | None = Form(None),
                                  attachmentSelection: str | None = Form(None), rowOffset: int = Form(0, ge=0),
                                  rowLimit: int = Form(PREVIEW_WINDOW_ROWS, ge=1, le=PREVIEW_WINDOW_ROWS), wholeSheet: bool = Form(False)):
    try:
        fields = json.loads(mapping)
        naming = json.loads(filenameColumns) if filenameColumns is not None else None
        if not isinstance(fields, dict) or not all(index is None or type(index) is int for index in fields.values()):
            raise ValueError
        if filenameColumns is not None and (not isinstance(naming, list) or not all(type(index) is int for index in naming)):
            raise ValueError
    except ValueError:
        raise HTTPException(400, 'Choose a column for each required field.') from None
    try:
        pattern = PreviewNaming.model_validate_json(filenamePattern) if filenamePattern is not None else None
    except ValidationError:
        raise HTTPException(400, 'Choose a valid filename pattern and separator.') from None
    try:
        attachments = AttachmentSelection.model_validate_json(attachmentSelection) if attachmentSelection is not None else None
    except ValidationError:
        raise HTTPException(400, 'Choose valid attachment columns and filename labels.') from None
    try:
        folder_columns = json.loads(groupColumns) if groupColumns is not None else None
        if groupColumns is not None and (not isinstance(folder_columns, list) or any(type(index) is not int for index in folder_columns)):
            raise ValueError
    except ValueError:
        raise HTTPException(400, 'Choose valid folder columns.') from None
    local_queue = await run_in_threadpool(get_queue)
    workspace = current_workspace(request)
    parser = preview_source
    if sourceId and file is None:
        if sourceId.startswith(WORKSPACE_SOURCE_PREFIX):
            name, raw = read_workspace_spreadsheet(workspace, sourceId)
            source_args = (raw, name)
        else:
            try:
                name = (await run_in_threadpool(local_queue.source_details, sourceId))['name']
            except KeyError:
                raise HTTPException(404, 'This imported spreadsheet is no longer available.') from None
            parser = parse_cached_source
            source_args = (local_queue, sourceId, preview_source)
    elif file is not None and not sourceId:
        name = file.filename or ''
        source_args = (file.file, name)
    else:
        raise HTTPException(400, 'Choose one spreadsheet to preview.')
    linked = (fields.get('name') == BENEFICIARY_NAME_COLUMN or BENEFICIARY_NAME_COLUMN in (naming or [])
              or any(part.kind == 'column' and part.column == BENEFICIARY_NAME_COLUMN for part in (pattern.parts if pattern else [])))
    source = beneficiary_name_source(workspace, name) if linked else None
    if linked and source is None:
        raise HTTPException(400, 'Load the Beneficiaries file in Legal Platform to match names by Case ID.')
    names = await run_in_threadpool(beneficiary_name_lookup, source) if source is not None else None
    include_attachment_field = False
    if attachments:
        include_attachment_field = attachments.includeField if attachments.includeField is not None else len(attachments.columns) > 1
    try:
        result = await parse_source(parser, *source_args, sheet, fields, naming, names, includeSourceValues and not wholeSheet, manualFilename,
                                    filename_parts=pattern.parts if pattern else None,
                                    separator=pattern.separator if pattern else ' - ', group_by=groupBy, group_columns=folder_columns,
                                    attachment_columns=attachments.columns if attachments else None,
                                    include_attachment_field=include_attachment_field, row_offset=0 if wholeSheet else rowOffset, row_limit=rowLimit, whole_sheet=wholeSheet)
    finally:
        if file is not None:
            await file.close()
    await run_in_threadpool(local_queue.mark_duplicates, result['rows'])
    return result


class SpreadsheetSourceColumn(BaseModel):
    sourceId: str
    sheet: str
    column: int = Field(ge=0, lt=MAX_COLUMNS)
    role: Literal['caseId', 'url'] | None = None


@router.post('/preview/source-values')
async def download_source_values(body: SpreadsheetSourceColumn, request: Request):
    if body.sourceId.startswith(WORKSPACE_SOURCE_PREFIX):
        name, raw = read_workspace_spreadsheet(current_workspace(request), body.sourceId)
        values = await parse_source(preview_source_values, raw, name, body.sheet, body.column, body.role)
    else:
        local_queue = await run_in_threadpool(get_queue)
        try:
            await run_in_threadpool(local_queue.source_details, body.sourceId)
        except KeyError:
            raise HTTPException(404, 'This imported spreadsheet is no longer available.') from None
        values = await parse_source(parse_cached_source, local_queue, body.sourceId, preview_source_values, body.sheet, body.column, body.role)
    return {'values': values}


class DownloadRow(BaseModel):
    row: StrictInt = Field(ge=1)
    caseId: str = Field(default='', max_length=1024)
    name: str = Field(default='', max_length=1024)
    url: str = Field(min_length=1, max_length=8192)
    filenameStem: str | None = Field(default=None, max_length=100)
    nameOverridden: bool = False
    groupFolder: str | None = Field(default=None, min_length=1, max_length=504)
    attachmentColumn: StrictInt | None = Field(default=None, ge=0)
    attachmentField: str = Field(default='', max_length=32_767)
    attachmentLabel: str = Field(default='', max_length=32_767)
    fieldScoped: bool = False


class SpreadsheetDownloadSetup(BaseModel):
    mapping: dict[Literal['caseId', 'name', 'url'], StrictInt | None]
    manual: bool = False
    pattern: PreviewNaming
    groupBy: StrictInt | None = None
    groupColumns: list[StrictInt] | None = Field(default=None, max_length=5)
    attachments: AttachmentSelection | None = None


class SavedImportSetup(SpreadsheetDownloadSetup):
    sourceId: str = Field(max_length=1024)


class ProfileHeader(BaseModel):
    index: StrictInt
    label: str


class DownloadProfile(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    headers: list[ProfileHeader] = Field(min_length=1, max_length=MAX_COLUMNS + 1)
    setup: SpreadsheetDownloadSetup
    folder: str = Field(default='', max_length=4096)
    compress: bool
    compressionMode: CompressionMode
    keepOriginal: bool
    convertTo: ConversionFormat | None = None
    allowLargeFiles: bool = False


class SkippedDownload(BaseModel):
    row: StrictInt = Field(ge=1)
    caseId: str = Field(default='', max_length=1024)
    attachmentField: str = Field(default='', max_length=32_767)
    filename: str = Field(default='', max_length=1024)
    reason: str = Field(min_length=1, max_length=1024)


class PasteSetup(BaseModel):
    grouping: Literal['none', 'website', 'custom'] = 'none'
    subfolder: str = Field(default='', max_length=100)
    naming: Literal['original', 'sequence'] = 'original'
    prefix: str = Field(default='Attachment', max_length=80)
    skipDuplicates: bool = True


class Batch(BaseModel):
    folder: str = Field(min_length=1, max_length=4096)
    concurrency: Literal[3, 4, 5, 7, 10, 15, 20] = DEFAULT_DOWNLOAD_LIMIT
    rows: list[DownloadRow] = Field(min_length=1)
    source: str = Field(default='Imported files', max_length=1024)
    sourceFingerprint: str = Field(default='', pattern=r'^(?:[a-f0-9]{64})?$')
    sourceOrigin: Literal['workspace'] | None = None
    sheet: str = Field(default='', max_length=1024)
    compress: bool = False
    keepOriginal: bool = False
    compressionMode: CompressionMode = 'lossless'
    convertTo: ConversionFormat | None = None
    allowLargeFiles: bool = False
    importSetup: SavedImportSetup | None = None
    pasteSetup: PasteSetup | None = None
    skipped: list[SkippedDownload] = Field(default_factory=list)


class CompressionPreview(BaseModel):
    url: str = Field(min_length=1, max_length=8192)
    mode: CompressionMode = 'lossless'
    convertTo: ConversionFormat | None = None
    compress: bool = True
    allowLargeFiles: bool = False


class PastedLinks(BaseModel):
    text: str = Field(min_length=1, max_length=8 * 1024 * 1024)


class Action(BaseModel):
    action: Literal['pause', 'resume', 'retry', 'cancel', 'pauseAll', 'continueAll', 'retryFailed', 'clear', 'resumeBatch', 'newSession', 'concurrency', 'optimizationConcurrency', 'relocate']
    ids: list[str] = Field(default_factory=list)
    url: str | None = Field(default=None, max_length=8192)
    concurrency: Literal[3, 4, 5, 7, 10, 15, 20] | None = None
    optimizationConcurrency: Literal[5, 7, 10, 15, 20] | None = None
    batchId: str | None = Field(default=None, max_length=64)
    clearStatus: Literal['all', 'completed', 'cancelled', 'failed'] | None = None
    allowLargeFiles: bool = False
    folder: str | None = Field(default=None, max_length=4096)


@router.get('')
def download_status(revision: str | None = None, view: Literal['current', 'all', 'page'] = 'all',
                    page: int = Query(0, ge=0), status: Literal['all', 'active', 'paused', 'completed', 'failed', 'cancelled'] = 'all'):
    local_queue = get_queue()
    if view == 'page':
        return local_queue.snapshot_page(revision, page=page, status=status)
    return local_queue.snapshot(revision, current_only=view == 'current')


@router.get('/case-files')
def queue_case_files(caseId: str):
    return get_queue().case_downloads(caseId)


@router.get('/events')
async def download_events(revision: str | None = None, page: int = Query(0, ge=0),
                          status: Literal['all', 'active', 'paused', 'completed', 'failed', 'cancelled'] = 'all'):
    local_queue = await run_in_threadpool(get_queue)

    async def stream():
        known = revision
        loop = asyncio.get_running_loop()
        ready = asyncio.Event()
        notification_pending = Event()

        def changed():
            if not notification_pending.is_set():
                notification_pending.set()
                try:
                    loop.call_soon_threadsafe(ready.set)
                except RuntimeError:
                    pass  # The web view can close while a worker is reporting its last change.

        local_queue.subscribe_changes(changed)
        try:
            yield '\n'
            while not local_queue.closed:
                ready.clear()
                notification_pending.clear()
                state = await run_in_threadpool(local_queue.snapshot_page, known, page=page, status=status)
                if 'items' in state:
                    known = state['revision']
                    yield json.dumps(state, ensure_ascii=False, separators=(',', ':')) + '\n'
                    # Coalesce changes from concurrent transfers into at most four updates a second.
                    await asyncio.sleep(.25)
                expires = await run_in_threadpool(local_queue.next_speed_expiry)
                try:
                    await asyncio.wait_for(ready.wait(), 15 if expires is None else expires)
                except TimeoutError:
                    if expires is None:
                        yield '\n'
        finally:
            local_queue.unsubscribe_changes(changed)

    return StreamingResponse(stream(), media_type='application/x-ndjson', headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})


@router.get('/totals')
def queue_totals():
    return get_queue().totals()


@router.post('/totals/reset')
def reset_queue_totals():
    return get_queue().reset_totals()


@router.post('/compression-preview')
async def compression_preview(body: CompressionPreview, request: Request):
    queue = await run_in_threadpool(get_queue)
    cancelled = Event()
    task = asyncio.create_task(run_in_threadpool(queue.compression_preview, body.url, body.mode, cancelled.is_set,
                                                 convert_to=body.convertTo, compress=body.compress, allow_large_files=body.allowLargeFiles))
    try:
        while not task.done():
            await asyncio.wait((task,), timeout=.2)
            if not task.done() and await request.is_disconnected():
                cancelled.set()
        return task.result()
    except Exception as exc:
        issue = transfer_failure(exc)
        raise HTTPException(400, f'{issue} {issue.next_action}') from None
    finally:
        cancelled.set()


@router.post('/pasted-links')
def preview_direct_downloads(body: PastedLinks):
    try:
        rows = preview_pasted_links(body.text)
        get_queue().mark_duplicates(rows)
        return {'rows': rows}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get('/failed.xlsx')
def export_failed_downloads(batchId: str | None = None):
    rows = get_queue().failed_rows(batchId)
    if not rows:
        raise HTTPException(404, 'There are no failed downloads to export.')
    headers = ['Case ID', 'Name', 'URL', 'Spreadsheet Row', 'Filename', 'Save Folder', 'Failure Reason', 'What to Try', 'Filename Base']
    widths = [17, 26, 46, 20, 30, 32, 45, 54, 34]
    if any(row[-1] for row in rows):
        headers.append('Attachment field')
        widths.append(28)
    else:
        rows = [row[:-1] for row in rows]
    return download_report('Failed Downloads', headers, rows, widths, 'failed-attachment-downloads.xlsx')


def download_report(title, headers, rows, widths, filename):
    book = Workbook()
    sheet = book.active
    sheet.title = title
    sheet.append(headers)
    plain = Alignment(vertical='top')
    wrapped = Alignment(vertical='top', wrap_text=True)
    for index, row in enumerate(rows, 2):
        sheet.append([ILLEGAL_CHARACTERS_RE.sub('', value) if isinstance(value, str) else value for value in row])
        for cell in sheet[index]:
            if isinstance(cell.value, str):
                cell.data_type = 's'
            cell.alignment = wrapped if cell.column in (2, 5, 6, 7, 8) else plain
    for cell in sheet[1]:
        cell.fill = PatternFill('solid', fgColor='16486C')
        cell.font = Font(bold=True, color='FFFFFF')
        cell.alignment = Alignment(vertical='center')
    sheet.row_dimensions[1].height = 24
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    buffer = io.BytesIO()
    book.save(buffer)
    return Response(buffer.getvalue(), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"', 'Cache-Control': 'no-store'})


@router.get('/profiles')
def download_profiles():
    return get_queue().download_profiles()


@router.post('/profiles')
def save_download_profile(profile: DownloadProfile):
    name = profile.name.strip()
    if not name:
        raise HTTPException(400, 'Enter a profile name.')
    try:
        get_queue().save_download_profile(profile.model_dump() | {'name': name})
    except sqlite3.IntegrityError:
        raise HTTPException(409, 'A profile with that name already exists.') from None
    return {'name': name}


@router.delete('/profiles')
def delete_download_profile(name: str = Query(min_length=1, max_length=100)):
    get_queue().delete_download_profile(name)
    return {'name': name}


@router.get('/report-batches')
def report_batches():
    return get_queue().report_batches()


@router.get('/batches/{batch_id}/report.xlsx')
def export_batch_report(batch_id: str):
    try:
        source, sheet, rows = get_queue().batch_report(batch_id)
    except KeyError:
        raise HTTPException(404, 'This batch is no longer available.') from None
    headers = ['Source', 'Sheet', 'Source Row', 'Case ID', 'Attachment Field', 'Filename', 'Saved Location',
               'Status', 'Reason', 'What to Try']
    return download_report('Batch Report', headers,
                           ((source, sheet, *row[:5], row[5].capitalize(), *row[6:]) for row in rows),
                           [30, 22, 14, 18, 29, 34, 60, 18, 45, 45], 'attachment-batch-report.xlsx')


@router.post('')
def submit_downloads(body: Batch, view: Literal['current', 'all', 'page'] = 'all'):
    try:
        return get_queue().submit(body.folder, body.concurrency, sorted(body.rows, key=lambda row: row.row), body.source, body.sheet,
                                  compress=body.compress, keep_original=body.keepOriginal, compression_mode=body.compressionMode,
                                  convert_to=body.convertTo, source_fingerprint=body.sourceFingerprint, source_origin=body.sourceOrigin, allow_large_files=body.allowLargeFiles,
                                  import_setup=body.importSetup.model_dump(exclude={'groupColumns'} if body.importSetup.groupColumns is None else None)
                                  if body.importSetup else None,
                                  paste_setup=body.pasteSetup.model_dump() if body.pasteSetup else None,
                                  skipped=[row.model_dump() for row in body.skipped],
                                  current_only=view != 'all', page_view=(0, 'all') if view == 'page' else None)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get('/batches/{batch_id}/settings')
def saved_batch_settings(batch_id: str, request: Request):
    try:
        settings = get_queue().batch_settings(batch_id)
    except KeyError:
        raise HTTPException(404, 'The saved batch is no longer in the current session.') from None
    if settings['sourceOrigin'] == 'workspace':
        available = workspace_spreadsheets(current_workspace(request))
        if settings['sourceId'] not in available:
            matches = [key for key, (name, _) in available.items() if name == settings['source']]
            settings['sourceId'] = matches[0] if len(matches) == 1 and settings['sourceFingerprint'] else None
    return settings


class UnlockCopy(BaseModel):
    password: SecretStr | None = None


@router.post('/files/{download_id}/unlocked-copy')
def unlock_download(download_id: str, body: UnlockCopy | None = None):
    try:
        password = body.password.get_secret_value() if body and body.password else ''
        if len(password) > 1024:
            raise ValueError('The opening password is too long.')
        queue = get_queue()
        source = queue.completed_path(download_id)
        output = create_unlocked_copy(source, publish_file, password=password)
        queue.record_unlocked_copy(download_id, output.name)
        return {'filename': output.name}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(400, 'The unlocked copy could not be saved. Check that the file and save folder are available.') from None


@router.post('/actions')
def change_downloads(body: Action, view: Literal['current', 'all', 'page'] = 'all', page: int = Query(0, ge=0),
                     status: Literal['all', 'active', 'paused', 'completed', 'failed', 'cancelled'] = 'all'):
    try:
        page_view = (page, status) if view == 'page' else None
        if body.clearStatus is not None and body.action != 'clear':
            raise ValueError('A clear status is only available when clearing downloads.')
        if body.allowLargeFiles and (body.action != 'retry' or len(body.ids) != 1):
            raise ValueError('Choose one failed download to retry without a size limit.')
        if body.action == 'relocate':
            if not body.folder or not body.ids:
                raise ValueError('Select unfinished files and an existing save folder.')
            return get_queue().relocate(body.folder, body.ids, current_only=view != 'all', page_view=page_view)
        if body.url is not None:
            if body.action != 'retry' or len(body.ids) != 1:
                raise ValueError('Choose one failed download to replace its link.')
            parse_link(body.url)
        if body.action == 'concurrency' and body.concurrency is None:
            raise ValueError('Choose a limit of 3, 4, 5, 7, 10, 15, or 20 downloads.')
        if body.batchId and body.action not in ('retryFailed', 'clear', 'resumeBatch'):
            raise ValueError('This action does not apply to an entire batch.')
        return get_queue().action(body.action, body.ids, body.url, body.concurrency, body.batchId,
                                  clear_status=body.clearStatus, optimization_concurrency=body.optimizationConcurrency,
                                  allow_large_files=body.allowLargeFiles, current_only=view != 'all', page_view=page_view)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
