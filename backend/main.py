from __future__ import annotations

import json
import asyncio
import io
import ipaddress
import os
import re
import secrets
import socket
import sys
import unicodedata
from contextlib import asynccontextmanager
from pathlib import Path
from threading import RLock
from typing import Any, Literal
from urllib.parse import unquote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from .project_encryption import ExportProtection, ProjectProtectionError, protect_backup, unlock_backup, MAGIC, OVERHEAD
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, StrictInt
from openpyxl import Workbook
from .excel_export import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .legal_platform import LegalStore, FILES, REGISTERED_RULES, clean_id, versioned_dataset_name, format_excel_dates, read_legal_csv_files
from .file_security import safe_spreadsheet_value, validate_xlsx_archive
from .duplicate_exclusions import DuplicateExclusionRegistry
from .indicator_reporting import build_indicator_report, build_indicator_workbook, build_narrative_workbook
from .indicator_reconciliation import IndicatorMasterWorkbook, build_reconciliation_workbook, reconcile as reconcile_indicators
from .activity_info_workbook import parse_activity_info_workbook
from .legal_workspace import app_data_dir, atomic_bytes
from . import updater
from .home_weather import read_home_weather
from .import_progress import legal_import_tracker, ImportBusyError, ImportCancelled
from .static_cache import static_cache_policy
from .legal_page_cache import page as cache_legal_page
from .legal_download_api import close_queue as close_legal_downloads, router as legal_download_router
from .local_file_compression import router as local_compression_router
from .pdf_editor import router as pdf_editor_router
from .column_filters import ColumnFilter, apply_column_filters, value_page


ROOT = Path(__file__).resolve().parents[1]
BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", ROOT))
STATIC_DIR = Path(os.getenv("UNHCR_STATIC_DIR", BUNDLE_ROOT / "frontend" / "dist"))
UPLOAD_ONLY = os.getenv("UNHCR_UPLOAD_ONLY", "").lower() in {"1", "true", "yes"}
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
LOCAL_SESSION_TOKEN = os.getenv("INTERSOS_LOCAL_SESSION_TOKEN", "")
SESSION_COOKIE = "intersos_session"
LEGAL_SAMPLE = ROOT / "Legal Platform Data"
REMEMBERED_LEGAL_FOLDER = Path(os.getenv("INTERSOS_LEGAL_FOLDER", "")) if os.getenv("INTERSOS_LEGAL_FOLDER") else None
REMEMBERED_LEGAL_SOURCE = os.getenv("INTERSOS_LEGAL_SOURCE", "folder")
REMEMBERED_LEGAL_SOURCE_CONFIGURED = os.getenv("INTERSOS_LEGAL_SOURCE_CONFIGURED", "").lower() in {"1", "true", "yes"}
REMEMBERED_INDICATOR_MASTER = Path(os.getenv("INTERSOS_INDICATOR_MASTER", "")) if os.getenv("INTERSOS_INDICATOR_MASTER") else None
try:
    REMEMBERED_LEGAL_FILES = [Path(value) for value in json.loads(os.getenv("INTERSOS_LEGAL_FILES", "[]"))]
except (json.JSONDecodeError, TypeError):
    REMEMBERED_LEGAL_FILES = []


def validate_attachment_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only HTTP(S) attachment links can be downloaded.")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Attachment links cannot contain credentials or fragments.")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError("Attachment link contains an invalid port.") from exc
    try:
        addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("Attachment host could not be resolved.") from exc
    if not addresses:
        raise ValueError("Attachment host could not be resolved.")
    for address in addresses:
        host = str(address[4][0]).split("%", 1)[0]
        try:
            resolved = ipaddress.ip_address(host)
        except ValueError as exc:
            raise ValueError("Attachment host resolved to an invalid address.") from exc
        if not resolved.is_global:
            raise ValueError("Attachment links cannot target local or private network addresses.")
    return url


class ValidatedAttachmentRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        validate_attachment_url(new_url)
        return super().redirect_request(request, file_pointer, code, message, headers, new_url)


ATTACHMENT_OPENER = build_opener(ValidatedAttachmentRedirectHandler())


async def read_upload_limited(file: UploadFile, limit: int = MAX_UPLOAD_BYTES) -> bytes:
    if file.size is not None and file.size > limit:
        raise HTTPException(413, "Workbook must be 100 MB or smaller.")
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > limit:
            raise HTTPException(413, "Workbook must be 100 MB or smaller.")
        chunks.append(chunk)
    return b"".join(chunks)


duplicate_exclusions = DuplicateExclusionRegistry()
legal_store: LegalStore | None = None
legal_project_lock = RLock()
indicator_master: IndicatorMasterWorkbook | None = None
indicator_master_restore_error = ""
legal_store_loading = False
legal_store_restore_error = ""
indicator_master_loading = False


def synchronize_duplicate_exclusions(store: LegalStore) -> None:
    resolver = getattr(store, "duplicate_contexts_for_exclusions", None)
    if not callable(resolver):
        return
    rows = duplicate_exclusions.exclusion_rows()
    contexts = resolver(rows)
    reconciled, changed = duplicate_exclusions.reconcile_duplicate_contexts(contexts)
    if changed:
        store.set_review_exclusions(reconciled)

def prepare_import_exclusions(store: LegalStore) -> None:
    """Prepare reviews without changing saved exclusions before publication."""
    resolver = getattr(store, "duplicate_contexts_for_exclusions", None)
    if not callable(resolver): return
    contexts = resolver(duplicate_exclusions.exclusion_rows())
    rows, changed = duplicate_exclusions.reconcile_duplicate_contexts(contexts, persist=False)
    if changed: store.set_review_exclusions(rows)
    def commit():
        reconciled, updated = duplicate_exclusions.reconcile_duplicate_contexts(contexts)
        comparable = lambda values: [{key: value for key, value in row.items() if key != "pendingSince"} for row in values]
        if comparable(reconciled) != comparable(rows): store.set_review_exclusions(reconciled)
    store._commit_import_exclusions = commit

def publish_legal_candidate(candidate, operation, before_publish=None):
    global legal_store
    operation.check_cancelled()
    if not operation.tasks.get("Reconciling exclusions"):
        operation.start("Reconciling exclusions")
        prepare_import_exclusions(candidate)
        operation.finish("Reconciling exclusions")
    operation.start("Finalizing metadata")
    metadata = candidate.metadata()
    operation.finish("Finalizing metadata")
    operation.begin_publication()
    commit = getattr(candidate, "_commit_import_exclusions", None)
    if commit: commit()
    metadata = candidate.metadata()
    if before_publish is not None: before_publish()
    operation.start("Publishing")
    legal_store = candidate
    operation.finish("Publishing")
    operation.complete()
    return metadata


def load_initial_legal_store(*, source_selection: dict[str, Any] | None = None) -> None:
    """Restore the remembered Legal data outside the desktop window startup path."""
    global legal_store, legal_store_loading, legal_store_restore_error
    global REMEMBERED_LEGAL_FOLDER, REMEMBERED_LEGAL_FILES, REMEMBERED_LEGAL_SOURCE, REMEMBERED_LEGAL_SOURCE_CONFIGURED
    legal_store_loading = True
    operation = None
    try:
        operation = legal_import_tracker.begin(source="startup")
        if source_selection is not None:
            # A desktop restore is authoritative. Never expose a store created
            # from sample data during an earlier backend import.
            legal_store = None
            if source_selection.get("error"):
                raise ValueError(source_selection["error"])
            REMEMBERED_LEGAL_SOURCE = source_selection["kind"]
            if REMEMBERED_LEGAL_SOURCE not in {"folder", "files"}:
                raise ValueError("Invalid saved Legal source type.")
            folder = source_selection.get("folder", "")
            REMEMBERED_LEGAL_FOLDER = Path(folder) if folder else None
            REMEMBERED_LEGAL_FILES = [Path(path) for path in source_selection.get("files", [])]
            REMEMBERED_LEGAL_SOURCE_CONFIGURED = True
        use_files=REMEMBERED_LEGAL_SOURCE=="files"
        if REMEMBERED_LEGAL_SOURCE_CONFIGURED:
            if use_files:
                candidate = LegalStore.from_files(read_legal_csv_files(REMEMBERED_LEGAL_FILES, operation), "Selected Legal Platform CSV files", exclusions=duplicate_exclusions.exclusion_rows(), operation=operation, reconcile_exclusions=prepare_import_exclusions) if REMEMBERED_LEGAL_FILES and all(path.is_file() for path in REMEMBERED_LEGAL_FILES) else None
                unavailable = "The last selected Legal Platform CSV files are unavailable: " + ", ".join(map(str, REMEMBERED_LEGAL_FILES)) + ". Choose a new source."
            else:
                candidate = LegalStore.from_folder(REMEMBERED_LEGAL_FOLDER, exclusions=duplicate_exclusions.exclusion_rows(), operation=operation, reconcile_exclusions=prepare_import_exclusions) if REMEMBERED_LEGAL_FOLDER and REMEMBERED_LEGAL_FOLDER.is_dir() else None
                unavailable = f"The last selected Legal Platform folder is unavailable: {REMEMBERED_LEGAL_FOLDER or '(no folder saved)'}. Choose a new source."
        elif UPLOAD_ONLY:
            candidate = None
            unavailable = "Choose a Legal Platform source folder or CSV files first."
        else:
            candidate = LegalStore.from_folder(LEGAL_SAMPLE, exclusions=duplicate_exclusions.exclusion_rows(), operation=operation, reconcile_exclusions=prepare_import_exclusions) if LEGAL_SAMPLE.exists() else None
            unavailable = ""
        if candidate is None and unavailable:
            legal_store = None
            legal_store_restore_error = unavailable
            operation.fail(unavailable)
            return
        if candidate:
            publish_legal_candidate(candidate, operation)
        elif operation:
            operation.fail("No remembered Legal Platform source is available.")
        legal_store_restore_error = ""
    except ImportCancelled as exc:
        if operation: operation.fail(exc)
        legal_store_restore_error = ""
    except Exception as exc:
        if operation: operation.fail(exc)
        legal_store_restore_error = f"Unable to restore the last Legal Platform source: {exc}"
    finally:
        legal_store_loading = False

if os.getenv("INTERSOS_DEFER_LEGAL_LOAD", "").lower() in {"1", "true", "yes"}:
    legal_store_loading = True
else:
    load_initial_legal_store()

def load_initial_indicator_master() -> None:
    global indicator_master, indicator_master_restore_error, indicator_master_loading
    indicator_master_loading = True
    try:
        indicator_master = IndicatorMasterWorkbook.from_path(REMEMBERED_INDICATOR_MASTER) if REMEMBERED_INDICATOR_MASTER else None
        indicator_master_restore_error = ""
    except Exception as exc:
        indicator_master = None
        indicator_master_restore_error = f"Unable to restore the selected master workbook: {exc}"
    finally:
        indicator_master_loading = False


if os.getenv("INTERSOS_DEFER_LEGAL_LOAD", "").lower() not in {"1", "true", "yes"}:
    load_initial_indicator_master()

@asynccontextmanager
async def app_lifespan(_app: FastAPI):
    try:
        yield
    finally:
        close_legal_downloads()


app = FastAPI(title="Iraq Data Analysis API", version="1.0.0", lifespan=app_lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.include_router(legal_download_router)
app.include_router(local_compression_router)
app.include_router(pdf_editor_router)
app.state.legal_download_workspace = lambda: legal_store


@app.middleware("http")
async def prevent_stale_api_state(request, call_next):
    path = request.url.path.split('/')
    if path[:4] == ['', 'api', 'legal', 'downloads'] or path[:3] == ['', 'api', 'pdf-editor']:
        origin = request.headers.get('origin')
        local_origins = {str(request.base_url).rstrip('/'), 'http://localhost:5173', 'http://127.0.0.1:5173'}
        if request.url.hostname not in {'localhost', '127.0.0.1', '::1'} or (origin and origin not in local_origins):
            return Response(status_code=403, content='File tools are available in the local application.', headers={'Cache-Control': 'no-store'})
    if path[:3] == ['', 'api', 'assistant'] or (len(path) == 6 and path[-1] == 'assistant' and path[2] in {'custom', 'kobo'}):
        host = request.url.hostname
        origin = request.headers.get('origin')
        local_origins = {str(request.base_url).rstrip('/'), 'http://localhost:5173', 'http://127.0.0.1:5173'}
        if host not in {'localhost', '127.0.0.1', '::1'} or (origin and origin not in local_origins):
            return Response(status_code=403, content="The assistant is available in the local application.",
                            headers={"Cache-Control": "no-store"})
    if request.url.path.startswith("/api/") and LOCAL_SESSION_TOKEN:
        supplied_token = request.cookies.get(SESSION_COOKIE, "")
        if not secrets.compare_digest(supplied_token, LOCAL_SESSION_TOKEN):
            return Response(status_code=403, content="Local application session required.", headers={"Cache-Control":"no-store"})
    response = await call_next(request)
    response.headers["Cache-Control"] = static_cache_policy(request.url.path, response.status_code, response.headers.get("content-type", ""), STATIC_DIR)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    elif LOCAL_SESSION_TOKEN and 'immutable' not in response.headers["Cache-Control"]:
        response.set_cookie(SESSION_COOKIE, LOCAL_SESSION_TOKEN, httponly=True, samesite="strict", path="/")
    if not request.url.path.startswith("/api/") and response.headers.get("content-type", "").split(";", 1)[0] == "text/html":
        # The entry document names build-specific assets. Reusing it after an
        # update can point the webview at files removed by the new build.
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


class LegalQuery(BaseModel):
    columnFilters: list[ColumnFilter] = Field(default_factory=list)
    dataset: str = "beneficiaries"
    search: str = ""
    rule: str = ""
    page: int = 1
    pageSize: int = 100
    nameCompareChars: int = 15
    allowNameVariations: bool = False
    exactMatchesOnly: bool = False
    filterColumn: str = ""
    filterValue: str = ""
    severity: str = ""
    lawyer: str = ""
    project: str = ""
    location: str = ""
    date: str = ""
    filters: dict[str, list[str]] = {}
    comparisonMonth: str = ""
    sortColumn: str = ""
    sortDirection: str = "asc"

class LegalStudioRequest(BaseModel):
    dataset: str
    rowDimension: str
    columnDimension: str = ""
    secondColumnDimension: str = ""
    filters: dict[str, list[str]] = {}
    measure: str = "records"

class LegalAnalyticsDashboardRequest(BaseModel):
    columnFilters: list[ColumnFilter] = Field(default_factory=list)
    dataset: str
    filters: dict[str, list[str]] = {}
    search: str = ""
    page: int = 1
    pageSize: int = 100
    sortColumn: str = ""
    sortDirection: str = "asc"


class SamplingQuery(BaseModel):
    columnFilters: list[ColumnFilter] = Field(default_factory=list)
    search: str = ""
    filters: dict[str, list[str]] = {}
    removeDuplicateBeneficiaryIds: bool = False
    removeDuplicateContacts: bool = False
    hotlineOnly: bool = False
    hotlineOperator: str = ""
    page: int = 1
    pageSize: int = 100


class DuplicateExclusionRequest(BaseModel):
    caseId: str = ""
    rule: str
    dataset: str = "beneficiaries"
    identifierType: str = "caseId"
    identifierValue: str = ""
    name: str = ""
    project: str = ""
    source: str = ""
    duplicateContext: dict[str, Any] | None = None


class BulkDuplicateExclusionRequest(BaseModel):
    records: list[DuplicateExclusionRequest]


class DuplicateRecheckNoticeRequest(BaseModel):
    dataset: Literal["beneficiaries", "assessments", "legalservices", "awareness", "legalhotlines"]
    pendingSince: str = Field(min_length=1, max_length=64)
    previouslySeen: bool = False


class IndicatorReportRequest(BaseModel):
    fromDate: str = ""
    toDate: str = ""
    projects: list[str] = []
    projectLocations: list[str] = []
    years: list[str] = []
    quarters: list[str] = []
    months: list[str] = []
    communityTypes: list[str] = []


class IndicatorReconciliationRequest(IndicatorReportRequest):
    differencesOnly: bool = False
    aggregateMonths: bool = False


class IndicatorSourceRecord(BaseModel):
    dataset: Literal["assessments", "legalservices", "deportationrecords", "awareness", "beneficiaries"]
    rowIndex: StrictInt = Field(ge=0)


class IndicatorRecordsExportRequest(BaseModel):
    revision: str = Field(min_length=1)
    records: list[IndicatorSourceRecord] = Field(min_length=1)


class OverviewRequest(BaseModel):
    projects: list[str] = []
    locations: list[str] = []
    months: list[str] = []
    filters: dict[str, list[str]] = {}


class CaseQuery(BaseModel):
    columnFilters: list[ColumnFilter] = Field(default_factory=list)
    query: str
    filters: dict[str, list[str]] = {}
    caseIds: list[str] = []
    viewMode: str = "cards"
    page: int = 1
    pageSize: int = 100
    sortColumn: str = ""
    sortDirection: str = "asc"
    columns: list[str] = []


class TableWorkbookSheet(BaseModel):
    title: str
    columns: list[str]
    rows: list[dict[str, object]]


def filtered_record_result(result, rules, page, page_size, total_key='total'):
    """Filter the complete record list without changing dashboard calculations."""
    if not rules: return result
    import pandas as pd
    rows = result.get('rows', [])
    columns = list(dict.fromkeys([*result.get('columns', []), *(key for row in rows for key in row)]))
    frame = pd.DataFrame(rows, columns=columns)
    filtered = apply_column_filters(frame, rules)
    start = (page - 1) * page_size
    return {**result, total_key: len(filtered), 'page': page, 'pageSize': page_size,
            'rows': [rows[index] for index in filtered.index[start:start + page_size]]}


class RecordValuesQuery(LegalQuery):
    source: Literal['explorer', 'detention', 'studio', 'cases', 'sampling'] = 'explorer'
    removeDuplicateBeneficiaryIds: bool = False
    removeDuplicateContacts: bool = False
    hotlineOnly: bool = False
    hotlineOperator: str = ""
    column: str
    valueSearch: str = ''
    offset: int = Field(0, ge=0)
    limit: int = Field(100, ge=1, le=200)


@app.post('/api/legal/record-values')
def legal_record_values(request: RecordValuesQuery):
    import pandas as pd
    store = require_legal_store()
    try:
        legacy = {key: values for key, values in request.filters.items() if key != request.column}
        if request.source == 'explorer':
            prepared = store.explorer_preparation(request.dataset)
            # Like the existing linked drawer, exclude the current field's own selection.
            frame = prepared.frame.loc[prepared.select(request.search, legacy)]
        elif request.source == 'cases':
            frame = store.case_record_frame(request.search, legacy)
        elif request.source == 'sampling':
            from .sampling import pipeline
            frame, _, _, reason = pipeline(
                store.frames.get('legalservices'), filters=legacy, search=request.search,
                removeDuplicateBeneficiaryIds=request.removeDuplicateBeneficiaryIds,
                removeDuplicateContacts=request.removeDuplicateContacts,
                hotline=store.frames.get('legalhotlines'), hotlineOnly=request.hotlineOnly,
                hotlineOperator=request.hotlineOperator,
            )
            if reason: raise ValueError(reason)
        else:
            if request.source == 'detention': result = store.detention_cases(request.search,1,10**9,legacy)
            else: result = store.analytics_dashboard(request.dataset,legacy,request.search,1,10**9)
            frame = pd.DataFrame(result['rows'], columns=result['columns'])
        return value_page(frame,request.column,request.columnFilters,request.valueSearch,request.offset,request.limit)
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc


class TableWorkbookRequest(BaseModel):
    filename: str = "table-export.xlsx"
    columns: list[str] = []
    rows: list[dict[str, object]] = []
    sheets: list[TableWorkbookSheet] = []
    style: str = "default"


@app.get("/api/health")
def health(): return {"status": "ready" if legal_store else "awaiting_source", "source": legal_store.source if legal_store else None, "loading": legal_store_loading}


@app.get("/api/update/check")
def update_check(): return updater.check()


@app.get("/api/home/weather")
def home_weather():
    from fastapi.responses import JSONResponse
    headers = {"Cache-Control": "no-store"}
    try:
        return JSONResponse({"mode": read_home_weather()}, headers=headers)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc), headers=headers) from exc


@app.get("/api/update/status")
def update_status(): return updater.status()


@app.post("/api/update/install")
def update_install():
    try: return updater.install()
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc


@app.get("/api/legal/import/status")
def legal_import_status(operationId: str | None = None):
    from fastapi.responses import JSONResponse
    return JSONResponse(legal_import_tracker.status(operationId), headers={"Cache-Control":"no-store"})

@app.post("/api/legal/import/cancel")
def legal_import_cancel(operationId: str):
    try: return legal_import_tracker.cancel(operationId)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc


@app.get("/api/legal/metadata")
def legal_metadata():
    return legal_store.metadata() if legal_store else {"ready": False, "loading":legal_store_loading, "source": None, "warnings": [legal_store_restore_error] if legal_store_restore_error else [], "availability": {name: False for name in FILES}, "features":{"detention":False,"deportation":False}, "sheets": [], "months": [], "reviewCounts": {}}


@app.post("/api/legal/overview")
@cache_legal_page(lambda: require_legal_store())
def legal_overview(request: OverviewRequest):
    try:
        return require_legal_store().overview(request.projects, request.locations, request.months, request.filters)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

@app.post("/api/legal/overview-filters")
@cache_legal_page(lambda: require_legal_store())
def legal_overview_filters(request: OverviewRequest):
    try:
        return require_legal_store().overview_filters(request.projects, request.locations, request.months, request.filters)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

@app.get("/api/legal/deportation-dashboard")
@cache_legal_page(lambda: require_legal_store())
def legal_deportation_dashboard():
    try:return require_legal_store().deportation_dashboard()
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc

@app.post("/api/legal/deportation-dashboard")
@cache_legal_page(lambda: require_legal_store())
def legal_deportation_dashboard_filtered(request:LegalQuery):
    try:return require_legal_store().deportation_dashboard(request.filters,request.search)
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc


@app.post("/api/legal/hotline-dashboard")
@cache_legal_page(lambda: require_legal_store())
def legal_hotline_dashboard(request: LegalQuery):
    from .hotline import dashboard
    try: return dashboard(require_legal_store().frames.get("legalhotlines"), request.filters,request.search)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc


@app.post("/api/legal/upload")
async def legal_upload(files: list[UploadFile] = File(...), operationId: str | None = None):
    global legal_store
    payload: dict[str, bytes] = {}
    versions: dict[str, int] = {}
    total = 0
    operation = None
    try:
        operation = legal_import_tracker.begin(operationId, "upload")
        for file in files:
            operation.check_cancelled()
            filename = Path(file.filename or "").name
            parsed = versioned_dataset_name(filename)
            if not parsed: continue
            key, version = parsed
            raw = await file.read(MAX_UPLOAD_BYTES + 1)
            total += len(raw)
            if total > MAX_UPLOAD_BYTES: raise HTTPException(413, "Legal Platform files must total 100 MB or smaller.")
            if version >= versions.get(key, -1):payload[key]=raw;versions[key]=version
        candidate = await run_in_threadpool(LegalStore.from_files, payload, "Selected Legal Platform folder", exclusions=duplicate_exclusions.exclusion_rows(), operation=operation, reconcile_exclusions=prepare_import_exclusions)
        candidate.session_upload = True
        return publish_legal_candidate(candidate, operation)
    except ImportBusyError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ImportCancelled as exc:
        if operation: operation.fail(exc)
        raise HTTPException(409, "Import cancelled") from exc
    except asyncio.CancelledError:
        if operation:
            operation.cancel()
            operation.fail(ImportCancelled("Import cancelled"))
        raise
    except HTTPException as exc:
        if operation: operation.fail(exc.detail)
        raise
    except Exception as exc:
        if operation: operation.fail(exc)
        raise HTTPException(400, str(exc)) from exc
    finally:
        for file in files: await file.close()


def require_legal_store() -> LegalStore:
    if legal_store is None: raise HTTPException(409, "Select a Legal Platform data folder to begin.")
    return legal_store


@app.get('/api/legal/backup')
def legal_project_backup(exportMonth: str | None = Query(None, pattern=r'^\d{4}-(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)$')):
    return legal_project_backup_response(exportMonth)


@app.post('/api/legal/backup')
def legal_project_backup_protected(body: ExportProtection, exportMonth: str | None = Query(None, pattern=r'^\d{4}-(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)$')):
    return legal_project_backup_response(exportMonth, body.value())


def legal_project_backup_response(exportMonth, password=None):
    from datetime import datetime
    from .legal_workspace import backup_project
    try:
        with legal_project_lock:
            store = require_legal_store()
            raw = backup_project(store, [])
        now = datetime.now()
        month = exportMonth or f'{now.year}-{("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")[now.month - 1]}'
        raw = protect_backup(raw, password)
        extension = 'intersos' if password is not None else 'zip'
        return Response(raw, media_type='application/octet-stream' if password is not None else 'application/zip', headers={
            'Content-Disposition': f'attachment; filename="Legal Platform export {month}.{extension}"', 'Cache-Control': 'no-store'})
    except ProjectProtectionError as exc:
        raise HTTPException(400, exc.detail) from None
    except ValueError as exc:
        raise HTTPException(400, {'code': 'invalid_backup', 'message': str(exc)}) from None


def restore_legal_project(raw, operation, password=None):
    global legal_store, REMEMBERED_LEGAL_FOLDER, REMEMBERED_LEGAL_SOURCE, REMEMBERED_LEGAL_SOURCE_CONFIGURED
    from .legal_workspace import read_backup, persist_restored_project
    operation.check_cancelled()
    raw = unlock_backup(raw, password)
    operation.check_cancelled()
    try:
        payload, exclusions = read_backup(raw)
    except ValueError as exc:
        raise ProjectProtectionError('invalid_backup', str(exc)) from None
    operation.check_cancelled()
    # Build against the ZIP's review decisions without touching the active registry.
    candidate = LegalStore.from_files(payload, 'Imported Legal Platform project', exclusions=exclusions,
        operation=operation, reconcile_exclusions=lambda store: None)
    operation.start('Finalizing metadata')
    metadata = candidate.metadata()
    operation.finish('Finalizing metadata')
    operation.begin_publication()
    with legal_project_lock:
        folder = persist_restored_project(payload, exclusions, duplicate_exclusions)
        operation.start('Publishing')
        legal_store = candidate
        REMEMBERED_LEGAL_FOLDER = folder
        REMEMBERED_LEGAL_SOURCE = 'folder'
        REMEMBERED_LEGAL_SOURCE_CONFIGURED = True
    operation.finish('Publishing')
    operation.complete()
    return metadata


@app.post('/api/legal/backups/restore')
async def legal_project_restore(file: UploadFile = File(...), operationId: str | None = None, password: str | None = Form(None)):
    from .legal_workspace import MAX_BACKUP
    operation = None
    try:
        operation = legal_import_tracker.begin(operationId, 'project')
        chunks, total = [], 0
        while chunk := await file.read(1024 * 1024):
            operation.check_cancelled()
            total += len(chunk)
            if total > MAX_BACKUP + OVERHEAD:
                raise HTTPException(413, 'Project ZIP must be 200 MB or smaller.')
            chunks.append(chunk)
        raw = b''.join(chunks)
        if total > MAX_BACKUP + (OVERHEAD if raw.startswith(MAGIC) else 0):
            raise HTTPException(413, 'Project must be 200 MB or smaller.')
        return await run_in_threadpool(restore_legal_project, raw, operation, password)
    except ProjectProtectionError as exc:
        if operation: operation.fail(str(exc))
        raise HTTPException(400, exc.detail) from None
    except ImportBusyError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ImportCancelled as exc:
        if operation: operation.fail(exc)
        raise HTTPException(409, 'Import cancelled') from exc
    except asyncio.CancelledError:
        if operation: operation.cancel()
        raise
    except HTTPException as exc:
        if operation: operation.fail(exc.detail)
        raise
    except Exception as exc:
        if operation: operation.fail(exc)
        raise HTTPException(400, {'code': 'invalid_backup', 'message': str(exc)}) from None
    finally:
        await file.close()


@app.post("/api/legal/review")
@cache_legal_page(lambda: require_legal_store(), review_defaults=True)
def legal_review(request: LegalQuery):
    if request.page < 1 or request.pageSize < 1 or request.pageSize > 5000: raise HTTPException(400, "Invalid pagination")
    return require_legal_store().review(request.dataset, request.search, request.rule, request.page, request.pageSize, request.severity,request.lawyer,request.project,request.location,request.date,request.comparisonMonth,request.nameCompareChars,request.allowNameVariations,request.exactMatchesOnly,filters=request.filters)


@app.get("/api/legal/review-export/{dataset}")
def legal_review_export(dataset:str,comparison_month:str="",name_compare_chars:int=15,allow_name_variations:bool=False,exact_matches_only:bool=False,rules:str="",severity:str="",lawyer:str="",project:str="",location:str="",date:str="",search:str="",ignore_court_verdict:bool=False,ignore_court_verdict_rules:str="",filters:str="{}"):
    try:
        field_filters=json.loads(filters)
        if not isinstance(field_filters,dict) or any(not isinstance(items,list) or any(not isinstance(item,str) for item in items) for items in field_filters.values()): raise ValueError()
    except (ValueError,TypeError):
        raise HTTPException(400,"Invalid review filters")
    selected_rules=[rule.strip() for rule in rules.split(",") if rule.strip()]
    ignored_rules={rule.strip() for rule in ignore_court_verdict_rules.split(",") if rule.strip()}
    payload=require_legal_store().review_export(dataset,comparison_month,name_compare_chars,allow_name_variations,exact_matches_only,selected_rules,severity,lawyer,project,location,date,search,ignore_court_verdict,ignored_rules,filters=field_filters)
    return Response(payload,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Content-Disposition":f'attachment; filename="{dataset}-review-findings.xlsx"'})


def duplicate_exclusion_payload() -> dict[str, object]:
    rows = duplicate_exclusions.entries()
    return {"rows": rows, "count": len(rows)}


@app.get("/api/legal/duplicate-exclusions")
def list_duplicate_exclusions():
    return duplicate_exclusion_payload()


@app.post("/api/legal/duplicate-exclusions/recheck-notice")
def claim_duplicate_recheck_notice(request: DuplicateRecheckNoticeRequest):
    return {"show": duplicate_exclusions.claim_recheck_notice(
        request.dataset, request.pendingSince, request.previouslySeen,
    )}


@app.post("/api/legal/duplicate-exclusions")
def create_duplicate_exclusion(request: DuplicateExclusionRequest):
    try:
        value=request.identifierValue or request.caseId
        record, _ = duplicate_exclusions.exclude_record(request.dataset, request.rule, request.identifierType, value, request.name, request.project, request.source, request.duplicateContext)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if legal_store:
        legal_store.set_review_exclusions(duplicate_exclusions.exclusion_rows())
        synchronize_duplicate_exclusions(legal_store)
    return {"record": record, **duplicate_exclusion_payload()}


@app.post("/api/legal/duplicate-exclusions/bulk")
def create_duplicate_exclusions_bulk(request: BulkDuplicateExclusionRequest):
    if not request.records:
        raise HTTPException(400, "Choose at least one record to exclude.")
    try:
        _, created, duplicates = duplicate_exclusions.exclude_records([record.model_dump() for record in request.records])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if legal_store:
        legal_store.set_review_exclusions(duplicate_exclusions.exclusion_rows())
        synchronize_duplicate_exclusions(legal_store)
    return {"created": created, "duplicates": duplicates, **duplicate_exclusion_payload()}


@app.delete("/api/legal/duplicate-exclusions/{case_id}")
def restore_duplicate_exclusion(case_id: str, rule: str, dataset: str = "", identifier_type: str = ""):
    if not duplicate_exclusions.restore(case_id, rule, dataset, identifier_type):
        raise HTTPException(404, "Excluded Case ID was not found.")
    if legal_store:
        legal_store.set_review_exclusions(duplicate_exclusions.exclusion_rows())
    return duplicate_exclusion_payload()


def _normalized_import_header(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value))
    text = "".join(character for character in text if unicodedata.category(character) != "Cf")
    return re.sub(r"[^\w]+", " ", text.casefold(), flags=re.UNICODE).strip()


def _exclusion_import_column(frame, dataset: str, requested_identifier_type: str):
    aliases = {
        "beneficiaries": (("case id", "caseId"), ("beneficiary id", "caseId")),
        "assessments": (("assessment id", "assessmentId"),),
        "legalservices": (("service id", "serviceId"),),
        "awareness": (("awareness id", "awarenessId"),),
        "legalhotlines": (("record identifier", "hotlineId"), ("hotline id", "hotlineId")),
    }
    allowed_types = {identifier_type for _, identifier_type in aliases[dataset]}
    normalized_columns = [(_normalized_import_header(column), column) for column in frame.columns]
    for alias, identifier_type in aliases[dataset]:
        for normalized, column in normalized_columns:
            if normalized == alias or normalized.startswith(f"{alias} "):
                return column, identifier_type
    for normalized, column in normalized_columns:
        if normalized == "identifier value":
            if requested_identifier_type not in allowed_types:
                raise ValueError("The Identifier value column does not match this review page.")
            return column, requested_identifier_type
    expected = aliases[dataset][0][0].title()
    raise ValueError(f"No {expected} column was found in the uploaded file.")


@app.post("/api/legal/duplicate-exclusions/import")
async def import_duplicate_exclusions(file: UploadFile = File(...), dataset: str = Form(...), identifier_type: str = Form(...), rules: str = Form(...)):
    if dataset not in {"assessments", "legalservices", "awareness", "beneficiaries", "legalhotlines"}:
        raise HTTPException(400, "Unsupported review page.")
    selected_rules=[item.strip() for item in rules.split(",") if item.strip()]
    if not selected_rules: raise HTTPException(400, "Choose at least one finding table.")
    unsupported_rules = [rule for rule in selected_rules if rule not in REGISTERED_RULES[dataset]]
    if unsupported_rules: raise HTTPException(400, f"Unsupported finding for this review page: {unsupported_rules[0]}")
    raw=await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw)>MAX_UPLOAD_BYTES: raise HTTPException(413, "Exclusion file must be 100 MB or smaller.")
    try:
        import pandas as pd
        source=io.BytesIO(raw)
        suffix=Path(file.filename or "").suffix.lower()
        if suffix==".xlsx": validate_xlsx_archive(raw)
        frame=pd.read_excel(source, dtype=object) if suffix in {".xlsx", ".xls"} else pd.read_csv(source, dtype=object, encoding="utf-8-sig")
        if frame.empty or not len(frame.columns): raise ValueError("The exclusion file has no identifier column.")
        column, effective_identifier_type = _exclusion_import_column(frame, dataset, identifier_type)
        values=[]; invalid=0; seen=set()
        for raw_value in frame[column].tolist():
            if pd.isna(raw_value): invalid+=1; continue
            value = clean_id(raw_value)
            if not value: invalid+=1; continue
            if dataset=="legalhotlines" and not value.startswith(("id:","hotline:")): value=f"id:{value}"
            if value in seen: continue
            seen.add(value); values.append(value)
        source_name = Path(file.filename or "file").name
        records=[{"dataset":dataset,"rule":rule,"identifierType":effective_identifier_type,"identifierValue":value,"source":f"Imported from {source_name}"} for value in values for rule in selected_rules]
        _, imported, duplicates = duplicate_exclusions.exclude_records(records)
        if legal_store:
            legal_store.set_review_exclusions(duplicate_exclusions.exclusion_rows())
            synchronize_duplicate_exclusions(legal_store)
        rows=duplicate_exclusions.entries()
        return {"imported":imported,"duplicates":duplicates,"invalid":invalid,"column":str(column),"identifierType":effective_identifier_type,"rows":rows,"count":len(rows)}
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    finally: await file.close()


@app.get("/api/legal/duplicate-exclusions-export")
def export_duplicate_exclusions():
    from io import BytesIO
    from openpyxl import Workbook
    from .excel_export import Font, PatternFill

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Excluded findings"
    sheet.append(["Review page", "Finding", "Identifier type", "Identifier value", "Name", "Project", "Excluded on", "Source context"])
    for row in duplicate_exclusions.entries():
        sheet.append([safe_spreadsheet_value(value) for value in [row.get("dataset", "beneficiaries"), row.get("rule", ""), row.get("identifierType", "caseId"), row.get("identifierValue", row.get("caseId", "")), row.get("name", ""), row.get("project", ""), row.get("excludedAt", ""), row.get("source", "")]])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2454C6")
    for column, width in zip("ABCDEF", (32, 20, 32, 34, 28, 28)):
        sheet.column_dimensions[column].width = width
    buffer = BytesIO()
    format_excel_dates(workbook)
    workbook.save(buffer)
    return Response(buffer.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": 'attachment; filename="beneficiary-finding-exclusions.xlsx"'})


@app.post("/api/legal/explorer")
@cache_legal_page(lambda: require_legal_store())
def legal_explorer(request: LegalQuery):
    if request.page < 1 or request.pageSize < 1 or request.pageSize > 500: raise HTTPException(400, "Invalid pagination")
    if request.sortDirection not in {"asc","desc"}: raise HTTPException(400,"Invalid sort direction")
    try: return require_legal_store().explorer(request.dataset, request.search, request.page, request.pageSize, request.filterColumn, request.filterValue,request.filters,request.sortColumn,request.sortDirection,column_filters=request.columnFilters)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc

@app.post("/api/legal/studio")
def legal_studio(request: LegalStudioRequest):
    try: return require_legal_store().studio(request.dataset,request.rowDimension,request.columnDimension,request.filters,request.measure,request.secondColumnDimension)
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc

@app.post("/api/legal/analytics-dashboard")
@cache_legal_page(lambda: require_legal_store())
def legal_analytics_dashboard(request: LegalAnalyticsDashboardRequest):
    if request.page<1 or request.pageSize<1 or request.pageSize>10000 or request.sortDirection not in {"asc","desc"}: raise HTTPException(400,"Invalid dashboard query.")
    try:
        store = require_legal_store()
        result = store.analytics_dashboard(request.dataset,request.filters,request.search,1 if request.columnFilters else request.page,10**9 if request.columnFilters else request.pageSize,request.sortColumn,request.sortDirection)
        return filtered_record_result(result, request.columnFilters, request.page, request.pageSize, 'matchedRows')
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc


@app.post("/api/legal/sampling")
@cache_legal_page(lambda: require_legal_store())
def legal_sampling(request: SamplingQuery):
    from .sampling import table
    if request.page < 1 or request.pageSize < 1 or request.pageSize > 10000:
        raise HTTPException(400, "Invalid Sampling pagination.")
    frames = require_legal_store().frames
    return table(frames.get("legalservices"), hotline=frames.get("legalhotlines"), **request.model_dump())


@app.post("/api/legal/sampling/export")
def legal_sampling_export(request: SamplingQuery):
    from .sampling import export
    query = request.model_dump(exclude={"page", "pageSize"})
    try:
        frames = require_legal_store().frames
        payload = export(frames.get("legalservices"), hotline=frames.get("legalhotlines"), **query)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return Response(payload, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="sampling.xlsx"'})


@app.get("/api/legal/explorer-filters/{dataset}")
@cache_legal_page(lambda: require_legal_store())
def legal_explorer_filters(dataset:str):
    try:return require_legal_store().explorer_filters(dataset)
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc


@app.post("/api/legal/explorer-export/{export_format}")
def legal_explorer_export(export_format:str,request:LegalQuery):
    try:payload=require_legal_store().explorer_export(request.dataset,request.search,request.filters,export_format,column_filters=request.columnFilters)
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc
    media="text/csv" if export_format=="csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(payload,media_type=media,headers={"Content-Disposition":f'attachment; filename="{request.dataset}-filtered.{export_format}"'})


@app.post("/api/legal/case")
@cache_legal_page(lambda: require_legal_store())
def legal_case(request: CaseQuery):
    try: return require_legal_store().case(request.query,request.filters,20,request.viewMode,request.page,request.pageSize,request.sortColumn,request.sortDirection,request.columns,column_filters=request.columnFilters,case_ids=request.caseIds)
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc


@app.post("/api/legal/case-filters")
@cache_legal_page(lambda: require_legal_store())
def linked_case_filters(request:CaseQuery):return require_legal_store().case_filters(request.filters,request.query)


@app.post("/api/legal/explorer-filters/{dataset}")
@cache_legal_page(lambda: require_legal_store())
def linked_explorer_filters(dataset:str,request:LegalQuery):
    try:return require_legal_store().explorer_filters(dataset,request.filters,request.search,column_filters=request.columnFilters)
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc


@app.get("/api/legal/case-filters")
@cache_legal_page(lambda: require_legal_store())
def legal_case_filters(): return require_legal_store().case_filters()


@app.get("/api/legal/attachment-download")
def legal_attachment_download(url: str = Query(..., min_length=8)):
    try:
        validate_attachment_url(url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    parsed=urlparse(url)
    try:
        with ATTACHMENT_OPENER.open(Request(url,headers={"User-Agent":"INTERSOS-Legal-Platform"}),timeout=30) as remote:
            validate_attachment_url(remote.geturl())
            length=int(remote.headers.get("Content-Length","0") or 0)
            if length>50*1024*1024: raise HTTPException(413,"Attachment is larger than 50 MB.")
            payload=remote.read(50*1024*1024+1)
            if len(payload)>50*1024*1024: raise HTTPException(413,"Attachment is larger than 50 MB.")
            media_type=remote.headers.get_content_type() or "application/octet-stream"
    except HTTPException: raise
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc
    except Exception as exc: raise HTTPException(502,"Unable to download the secured document.") from exc
    filename=Path(unquote(parsed.path)).name or "secured-document"
    filename=re.sub(r"[^A-Za-z0-9._ -]","_",filename)
    return Response(payload,media_type=media_type,headers={"Content-Disposition":f'attachment; filename="{filename}"'})


@app.post("/api/legal/case-export")
def legal_case_export(request: CaseQuery):
    store=require_legal_store()
    case_ids=request.caseIds
    if request.columnFilters and not case_ids:
        try: case_ids=apply_column_filters(store.case_record_frame(request.query,request.filters),request.columnFilters)['Case ID'].tolist() or ['\x00no-matches']
        except ValueError as exc: raise HTTPException(400,str(exc)) from exc
    payload=store.case_export(request.query,request.filters,case_ids)
    name="beneficiary-case" if request.query else "filtered-beneficiary-cases"
    return Response(payload,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Content-Disposition":f'attachment; filename="{name}.xlsx"'})


@app.post("/api/table-workbook")
def table_workbook(request: TableWorkbookRequest):
    """Create a local Excel workbook for selected visible rows and pivots."""
    sheets=request.sheets or [TableWorkbookSheet(title="Data",columns=request.columns,rows=request.rows)]
    if any(not item.columns for item in sheets): raise HTTPException(400,"Choose at least one table column.")
    if sum(len(item.rows) for item in sheets)>10000: raise HTTPException(400,"Excel export is limited to 10,000 selected rows.")
    output=io.BytesIO();book=Workbook();book.remove(book.active)
    for item in sheets:
        sheet=book.create_sheet(re.sub(r"[\\/*?:\[\]]","_",item.title)[:31] or "Data")
        sheet.append([safe_spreadsheet_value(column) for column in item.columns])
        for cell in sheet[1]:
            cell.font=Font(bold=True,color="FFFFFF");cell.fill=PatternFill("solid",fgColor="2563EB");cell.alignment=Alignment(wrap_text=True,vertical="center")
        for row in item.rows: sheet.append([safe_spreadsheet_value(row.get(column,"")) for column in item.columns])
        if request.style == "interactive-detail" or request.filename == "detention-governorate-pivot.xlsx":
            for row_index in range(2, sheet.max_row + 1):
                is_total = str(sheet.cell(row_index, 1).value or "").strip().casefold() == "total"
                for column_index in range(1, len(item.columns) + 1):
                    cell = sheet.cell(row_index, column_index)
                    cell.font = Font(name="Aptos", size=11, bold=is_total, color="0F2742" if column_index == 1 else "126FBA")
                    cell.alignment = Alignment(vertical="center", horizontal="left" if column_index == 1 else "right")
                    if is_total: cell.fill = PatternFill("solid", fgColor="E8F4FC")
                sheet.row_dimensions[row_index].height = 20
        sheet.freeze_panes="A2";sheet.auto_filter.ref=sheet.dimensions
        for index,column in enumerate(item.columns,1):
            values=[str(row.get(column,"") or "") for row in item.rows[:500]]
            sheet.column_dimensions[get_column_letter(index)].width=min(42,max(12,len(column)+2,*(len(value)+2 for value in values)))
    format_excel_dates(book)
    book.save(output)
    name=re.sub(r"[^A-Za-z0-9._ -]","_",request.filename or "table-export.xlsx")
    if not name.lower().endswith(".xlsx"): name+= ".xlsx"
    return Response(output.getvalue(),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Content-Disposition":f'attachment; filename="{name}"'})


@app.post("/api/legal/lawyers")
@cache_legal_page(lambda: require_legal_store())
def legal_lawyers(request:LegalQuery): return require_legal_store().lawyer_summary(request.filters)


@app.post("/api/legal/representation-case-load/{status}")
@cache_legal_page(lambda: require_legal_store())
def legal_representation_case_load(status:str,request:LegalQuery):
    if status not in {"open","closed"}:raise HTTPException(404,"Unknown case load status")
    return require_legal_store().representation_case_load(request.filters,status)


@app.post("/api/legal/intelligence/{page}")
@cache_legal_page(lambda: require_legal_store())
def legal_intelligence(page:str,request:LegalQuery):
    if page not in {"command-center","lawyer-intelligence","donor-impact"}:raise HTTPException(404,"Unknown intelligence page")
    return require_legal_store().intelligence(page,request.filters)


@app.post("/api/legal/indicators", name="legal_indicators")
def legal_indicators_response(request: IndicatorReportRequest):
    # The report already contains JSON values. Avoid recursively copying its
    # source-record references through FastAPI's generic object encoder again.
    return JSONResponse(legal_indicators(request))


@cache_legal_page(lambda: require_legal_store(), indicator_revisions=True)
def legal_indicators(request:IndicatorReportRequest):
    store=require_legal_store()
    key=(request.fromDate,request.toDate,tuple(sorted(set(request.projects))),tuple(sorted(set(request.projectLocations))),tuple(sorted(set(request.years))),tuple(sorted(set(request.quarters))),tuple(sorted(set(request.months))),tuple(sorted(set(request.communityTypes))))
    with store._cache_lock:
        cached=store._indicator_cache.get(key)
    if cached is not None:return cached
    revision, prepared = store.indicator_preparation()
    try:result=build_indicator_report(prepared.frames,request.fromDate,request.toDate,request.projects,request.projectLocations,request.years,request.quarters,request.months,request.communityTypes,prepared=prepared,include_source_records=True)
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc
    result["revision"] = store.data_revision
    with store._cache_lock:
        if store.revision == revision:
            store._indicator_cache[key]=result
    return result


def monthly_cache_key(request, month):
    return (request.fromDate, request.toDate, tuple(sorted(set(request.projects))),
            tuple(sorted(set(request.projectLocations))), tuple(sorted(set(request.years))),
            (), (month,), tuple(sorted(set(request.communityTypes))))


def monthly_cached_reports(store, request):
    with store._cache_lock:
        return {key[6][0]: value for key, value in store._indicator_cache.items()
                if len(key[6]) == 1 and key == monthly_cache_key(request, key[6][0])}


@app.post("/api/legal/indicators/monthly", name="legal_indicators_monthly")
def legal_indicators_monthly_response(request: IndicatorReportRequest):
    return JSONResponse(legal_indicators_monthly(request))


@cache_legal_page(lambda: require_legal_store(), indicator_revisions=True)
def legal_indicators_monthly(request: IndicatorReportRequest):
    from .indicator_reporting import build_monthly_reports
    store = require_legal_store()
    revision, prepared = store.indicator_preparation()
    cached = monthly_cached_reports(store, request)
    try:
        result = build_monthly_reports(prepared.frames, request.fromDate, request.toDate,
            request.projects, request.projectLocations, request.years, request.quarters,
            request.months, request.communityTypes, prepared=prepared, cached_reports=cached, include_source_records=True)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    for entry in result["reports"]:
        entry["report"]["revision"] = store.data_revision
    with store._cache_lock:
        if store.revision == revision:
            for entry in result["reports"]:
                store._indicator_cache[monthly_cache_key(request, entry["month"])] = entry["report"]
    return result


@app.post("/api/legal/indicators/records-export")
def legal_indicator_records_export(request: IndicatorRecordsExportRequest):
    from .indicator_record_export import build_source_record_workbook
    store = require_legal_store()
    with store._cache_lock:
        if store.data_revision != request.revision:
            raise HTTPException(409, "The imported data has changed. Refresh Indicator Reporting and reopen the figure before downloading.")
        positions: dict[str, list[int]] = {}
        seen = set()
        for record in request.records:
            frame = store.frames.get(record.dataset)
            if frame is None or record.rowIndex >= len(frame):
                raise HTTPException(400, "A source record is unavailable. Refresh Indicator Reporting and reopen the figure.")
            key = (record.dataset, record.rowIndex)
            if key not in seen:
                seen.add(key)
                positions.setdefault(record.dataset, []).append(record.rowIndex)
        frames = {dataset: store.frames[dataset].iloc[indexes].copy(deep=True) for dataset, indexes in positions.items()}
    payload = build_source_record_workbook(frames)
    return Response(payload, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="indicator-source-records.xlsx"'})


@app.post("/api/legal/indicators/export")
def legal_indicators_export(request:IndicatorReportRequest):
    report=legal_indicators(request)
    # The detailed report is the export's primary deliverable. Generating every
    # monthly report and chart here can take several minutes on full datasets;
    # the interactive Analysis tab already prepares that view in the background.
    payload=build_indicator_workbook(report)
    return Response(payload,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Content-Disposition":'attachment; filename="professional-indicator-report.xlsx"'})


@app.post("/api/legal/indicators/narrative-export")
def legal_indicators_narrative_export(request:IndicatorReportRequest):
    payload=build_narrative_workbook(legal_indicators(request))
    return Response(payload,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Content-Disposition":'attachment; filename="indicator-narrative-report.xlsx"'})


@app.get("/api/legal/indicators/activity-info/workbook")
def activity_info_workbook():
    stored = app_data_dir() / "activity-info-reference.json"
    if stored.is_file():
        try:
            return json.loads(stored.read_bytes())
        except (OSError, ValueError) as exc:
            raise HTTPException(400, "Unable to read the saved Activity Info export. Upload the workbook again.") from exc
    source = LEGAL_SAMPLE / "2026_UNHCR_AI.xlsx"
    if source.is_file():
        try:
            return parse_activity_info_workbook(source.read_bytes(), source.name)
        except (OSError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
    return None


@app.post("/api/legal/indicators/activity-info/workbook")
async def upload_activity_info_workbook(file: UploadFile = File(...)):
    try:
        if not file.filename or not file.filename.lower().endswith(".xlsx"):
            raise HTTPException(400, "Choose an .xlsx Activity Info export.")
        raw = await read_upload_limited(file)
        parsed = await run_in_threadpool(parse_activity_info_workbook, raw, file.filename)
        await run_in_threadpool(atomic_bytes, app_data_dir() / "activity-info-reference.json", json.dumps(parsed).encode())
        return parsed
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, "Unable to save the Activity Info export.") from exc
    finally:
        await file.close()


def load_indicator_master_path(path: Path) -> dict[str, Any]:
    global indicator_master, indicator_master_restore_error
    candidate = IndicatorMasterWorkbook.from_path(path)
    indicator_master = candidate
    indicator_master_restore_error = ""
    return candidate.metadata()


@app.get("/api/legal/indicators/reconciliation/metadata")
def indicator_reconciliation_metadata():
    if indicator_master is not None:
        return indicator_master.metadata()
    return {"ready": False, "filename": "", "sheet": "", "availableSheets": [], "months": [], "loadedAt": "", "remembered": bool(REMEMBERED_INDICATOR_MASTER), "warnings": [indicator_master_restore_error] if indicator_master_restore_error else []}


@app.post("/api/legal/indicators/reconciliation/import")
async def indicator_reconciliation_import(file: UploadFile = File(...)):
    global indicator_master, indicator_master_restore_error
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(400, "Upload an .xlsx master workbook.")
    try:
        raw = await read_upload_limited(file)
        candidate = await run_in_threadpool(IndicatorMasterWorkbook, raw, file.filename)
        indicator_master = candidate
        indicator_master_restore_error = ""
        return candidate.metadata()
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        await file.close()


@app.post("/api/legal/indicators/reconciliation/sheet")
def indicator_reconciliation_sheet(sheet: str = Query(..., min_length=1)):
    global indicator_master, indicator_master_restore_error
    current = require_indicator_master()
    try:
        candidate = IndicatorMasterWorkbook(current.raw, current.filename, current.source_path, sheet)
        indicator_master = candidate
        indicator_master_restore_error = ""
        return candidate.metadata()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def require_indicator_master() -> IndicatorMasterWorkbook:
    if indicator_master is None:
        raise HTTPException(409, indicator_master_restore_error or "Choose a master reporting workbook first.")
    return indicator_master


@app.post("/api/legal/indicators/reconciliation")
def indicator_reconciliation(request: IndicatorReconciliationRequest):
    try:
        store = require_legal_store()
        _, prepared = store.indicator_preparation()
        return reconcile_indicators(require_indicator_master(), store.frames, request, prepared=prepared, cached_reports=monthly_cached_reports(store, request))
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/legal/indicators/reconciliation/export")
def indicator_reconciliation_export(request: IndicatorReconciliationRequest):
    result = indicator_reconciliation(request)
    payload = build_reconciliation_workbook(result)
    return Response(payload, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": 'attachment; filename="indicator-reporting-check.xlsx"'})


@app.post("/api/legal/detention")
@cache_legal_page(lambda: require_legal_store())
def legal_detention(request:LegalQuery):
    if request.page < 1 or request.pageSize < 1 or request.pageSize > 500: raise HTTPException(400,"Invalid pagination")
    if request.sortDirection not in {"asc","desc"}: raise HTTPException(400,"Invalid sort direction")
    try:
        result = require_legal_store().detention_cases(request.search,1 if request.columnFilters else request.page,10**9 if request.columnFilters else request.pageSize,request.filters,request.sortColumn,request.sortDirection)
        return filtered_record_result(result,request.columnFilters,request.page,request.pageSize)
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc


@app.post("/api/legal/detention/export")
def legal_detention_export(request: LegalQuery):
    if request.sortDirection not in {"asc", "desc"}: raise HTTPException(400, "Invalid sort direction")
    result = require_legal_store().detention_cases(request.search, 1, 10**9 if request.columnFilters else 10001, request.filters,
                                                 request.sortColumn, request.sortDirection)
    result = filtered_record_result(result,request.columnFilters,1,10001)
    if result["total"] > 10000: raise HTTPException(400, "Excel export is limited to 10,000 selected rows.")
    columns = [*result["columns"], "Case ID"]
    rows = [{column: row.get("caseId", "") if column == "Case ID" else row.get(column, "")
             for column in columns} for row in result["rows"]]
    return table_workbook(TableWorkbookRequest(filename="detention-cases.xlsx", columns=columns, rows=rows))


@app.post("/api/legal/detention/reconcile")
async def legal_detention_reconcile(month: str, project: list[str] = Query([]), sheet: str = "", file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".xlsx"): raise HTTPException(400,"Upload an .xlsx comparison workbook")
    if file.size is not None and file.size > MAX_UPLOAD_BYTES: raise HTTPException(413,"Workbook must be 100 MB or smaller.")
    try:
        raw=await read_upload_limited(file)
        return await run_in_threadpool(require_legal_store().detention_reconciliation,raw,file.filename,month,project,sheet)
    except HTTPException: raise
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc
    finally: await file.close()


@app.post("/api/legal/detention/reconcile-export")
async def legal_detention_reconcile_export(month: str, project: list[str] = Query([]), sheet: str = "", file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".xlsx"): raise HTTPException(400,"Upload an .xlsx comparison workbook")
    try:
        raw=await read_upload_limited(file)
        payload=await run_in_threadpool(require_legal_store().detention_reconciliation_export,raw,file.filename,month,project,sheet)
        return Response(payload,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Content-Disposition":'attachment; filename="detention-comparison-issues.xlsx"'})
    except HTTPException: raise
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc
    finally: await file.close()


@app.post("/api/legal/detention/reconcile-sheets")
async def legal_detention_reconcile_sheets(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".xlsx"): raise HTTPException(400,"Upload an .xlsx comparison workbook")
    try:
        raw=await read_upload_limited(file)
        sheets=await run_in_threadpool(LegalStore.detention_workbook_sheets,raw)
        if not sheets:raise HTTPException(400,"The workbook does not contain any worksheets.")
        return {"sheets":sheets,"selected":sheets[0]}
    except HTTPException:raise
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc
    finally:await file.close()


@app.get("/api/legal/export/{dataset}")
def legal_export(dataset: str):
    try: payload=require_legal_store().export(dataset)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    return Response(payload, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{dataset}-filtered.xlsx"'})


from .send_issues import make_router as make_send_issues_router
app.include_router(make_send_issues_router(require_legal_store))

from .kobo_api import make_router as make_kobo_router
app.include_router(make_kobo_router())


# Custom imports use the shared analysis services with their own project database.
from .custom_analysis import make_custom_router, custom_store
_custom_store = custom_store()
app.include_router(make_custom_router(_custom_store))
_custom_services = make_kobo_router(_custom_store, prefix='/api/custom')
_custom_services.routes = [route for route in _custom_services.routes if '/imports/' not in route.path and route.path != '/api/custom/projects/{pid}/review']
app.include_router(_custom_services)

from .local_assistant import router as assistant_router
app.include_router(assistant_router)
from .assistant_templates import router as assistant_template_router
app.include_router(assistant_template_router)

if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="dashboard")
