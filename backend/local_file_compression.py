from __future__ import annotations

import asyncio
from dataclasses import dataclass
from email.message import Message
from os import fstat, name as os_name
from pathlib import Path
from secrets import token_urlsafe
from shutil import copymode
from stat import S_ISREG
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import monotonic
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .legal_attachment_compression import IMAGE_INPUTS, LOCAL_RASTER_ENCODERS, converted_extension, optimize_attachment
from .legal_download_api import CompressionMode, ConversionFormat
from .legal_download_http import DownloadError, file_extension

router = APIRouter(prefix='/api/legal/downloads')
MAX_FILE_BYTES = 1024 * 1024 * 1024
COPY_CHUNK_BYTES = 1024 * 1024
HEADER_BYTES = 4096
KEEP_FORMATS = {'.jpg', '.jpeg', '.png', '.pdf', *LOCAL_RASTER_ENCODERS}
FORMAT_ALIASES = {'.jpeg': '.jpg', '.heif': '.heic'}
LocalCompressionMode = CompressionMode | Literal['maximum']


@dataclass(frozen=True)
class SelectedOriginal:
    path: Path
    snapshot: tuple[int, int, int, int, int]
    kind: str | None
    problem: str | None
    expires: float


@dataclass(frozen=True)
class CopyDestination:
    path: Path
    original_ids: frozenset[str]
    folder: bool
    expires: float


originals: dict[str, SelectedOriginal] = {}
destinations: dict[str, CopyDestination] = {}
saved_results: dict[str, tuple[Path, tuple[int, int, int, int]]] = {}
originals_lock = Lock()


def file_snapshot(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def register_saved_result(path, stat):
    result_id = token_urlsafe(24)
    with originals_lock:
        saved_results[result_id] = (path, file_snapshot(stat)[:4])
    return result_id


def saved_compression_path(result_id, *, reveal=False):
    with originals_lock:
        result = saved_results.get(result_id)
    if result is None:
        raise FileNotFoundError('The compression result is unavailable.')
    path, snapshot = result
    try:
        stat = path.lstat()
    except OSError:
        if reveal and path.parent.is_dir():
            return path.parent
        raise
    if not S_ISREG(stat.st_mode) or file_snapshot(stat)[:4] != snapshot:
        if reveal and path.parent.is_dir():
            return path.parent
        raise FileNotFoundError('The saved file was moved or changed.')
    return path


def register_compression_originals(paths):
    """Register files selected by the native picker without exposing their paths."""
    now = monotonic()
    selected = {}
    for path in dict.fromkeys(Path(name).resolve() for name in paths):
        with path.open('rb') as source:
            stat = fstat(source.fileno())
            kind = compression_kind(source.read(HEADER_BYTES))
            problem = inspect_image(source, kind) if kind in IMAGE_INPUTS and stat.st_size <= MAX_FILE_BYTES else None
        selected[token_urlsafe(24)] = SelectedOriginal(path, file_snapshot(stat), kind, problem, now + 3600)
    with originals_lock:
        for key in list(originals):
            if originals[key].expires <= now:
                del originals[key]
        originals.update(selected)
    return [{'id': key, 'name': item.path.name, 'size': item.snapshot[2], 'kind': item.kind, 'problem': item.problem}
            for key, item in selected.items()]


def inspect_image(source, kind):
    from PIL import Image

    if kind in ('.heic', '.heif'):
        from pillow_heif import register_heif_opener
        register_heif_opener(thumbnails=False, depth_images=False, aux_images=False)
    source.seek(0)
    try:
        with Image.open(source) as image:
            if getattr(image, 'is_animated', False):
                return 'Animated and multi-frame images are unsupported.'
    except (Image.DecompressionBombError, OSError, ValueError):
        return 'This image could not be read by the compressor.'
    return None


def compression_kind(header):
    try:
        kind = file_extension(header, Message(), 'http://localhost/file')
    except DownloadError:
        return None
    return kind if kind in IMAGE_INPUTS or kind == '.pdf' else None


def detect_compression_kind(path):
    with path.open('rb') as upload:
        kind = compression_kind(upload.read(HEADER_BYTES))
    if not kind:
        raise HTTPException(415, 'The compressor could not recognize this file format.')
    return kind


def check_snapshot(original, stat):
    if file_snapshot(stat) != original.snapshot:
        raise HTTPException(409, 'The original file changed. Select it again before compressing it.')


def stage_original(original, source):
    size = original.snapshot[2]
    if not size:
        raise HTTPException(400, 'This file is empty.')
    if size > MAX_FILE_BYTES:
        raise HTTPException(413, 'This file exceeds the 1 GB limit.')
    with original.path.open('rb') as upload, source.open('wb') as staging:
        check_snapshot(original, fstat(upload.fileno()))
        remaining = size
        while remaining:
            chunk = upload.read(min(remaining, COPY_CHUNK_BYTES))
            if not chunk:
                raise HTTPException(409, 'The original file changed. Select it again before compressing it.')
            staging.write(chunk)
            remaining -= len(chunk)
        check_snapshot(original, fstat(upload.fileno()))


def optimize_local(kind, source, candidate, cancelled, mode, target=None):
    options = {}
    if source.stat().st_size > 50 * 1024 * 1024:
        options['timeout'] = 300
    if target:
        options['convert_to'] = target
    if kind in LOCAL_RASTER_ENCODERS:
        options['local_formats'] = True
    return optimize_attachment(kind, source, candidate, lambda: not cancelled.is_set(), mode, **options)


def replace_original(original, mode, cancelled):
    path = original.path
    with TemporaryDirectory(prefix='.intersos-compression-', dir=path.parent) as temporary:
        source = Path(temporary) / 'source'
        candidate = Path(temporary) / 'candidate.part'
        stage_original(original, source)
        kind = detect_compression_kind(source)
        suffix = path.suffix.lower()
        if kind not in KEEP_FORMATS:
            return {'status': 'unsupported'}
        if FORMAT_ALIASES.get(suffix, suffix) != FORMAT_ALIASES.get(kind, kind):
            raise HTTPException(415, 'The filename extension does not match the file format. Save a new copy instead.')
        status, message = optimize_local(kind, source, candidate, cancelled, mode)
        if cancelled.is_set() or status == 'interrupted':
            return {'status': 'cancelled'}
        if status == 'unchanged':
            return {'status': 'unchanged'}
        if status == 'skipped':
            return {'status': 'unsupported', 'message': message}
        if status != 'optimized':
            raise HTTPException(422, message or 'Unable to compress this file.')
        with originals_lock:
            if cancelled.is_set():
                return {'status': 'cancelled'}
            if not S_ISREG(path.lstat().st_mode):
                raise HTTPException(409, 'The original file changed. Select it again before compressing it.')
            with path.open('rb') as current:
                check_snapshot(original, fstat(current.fileno()))
            copymode(path, candidate)
            candidate.replace(path)
            output_stat = path.lstat()
        result_id = register_saved_result(path, output_stat)
        return {'status': 'replaced', 'bytes': output_stat.st_size, 'resultId': result_id}


def output_extension(original, target):
    kind = original.kind
    if not kind or original.problem:
        return None
    conversion = converted_extension(kind, target)
    if conversion:
        return conversion
    if kind in KEEP_FORMATS:
        suffix = original.path.suffix.lower()
        return suffix if FORMAT_ALIASES.get(suffix, suffix) == FORMAT_ALIASES.get(kind, kind) else kind
    return None


def copy_name(original, extension):
    return f'{original.path.stem}-compressed{extension}'


def choose_compression_destination(window, dialog, original_ids, target):
    with originals_lock:
        selected = [originals.get(key) for key in original_ids]
    now = monotonic()
    if not selected or any(item is None or item.expires <= now for item in selected):
        raise ValueError('File selection expired. Choose the files again.')
    initial = str(selected[0].path.parent)
    folder = len(selected) > 1
    if folder:
        selection = window.create_file_dialog(dialog.FOLDER, initial)
    else:
        original = selected[0]
        extension = output_extension(original, target)
        if not extension:
            raise ValueError('Choose a supported output format.')
        selection = window.create_file_dialog(
            dialog.SAVE, initial, False, copy_name(original, extension),
            (f'{extension[1:].upper()} files (*{extension})',),
        )
    if not selection:
        return None
    path = Path(selection[0])
    if not folder and path.suffix.lower() != extension:
        path = path.with_name(path.name + extension)
    key = token_urlsafe(24)
    with originals_lock:
        for expired in [token for token, value in destinations.items() if value.expires <= now]:
            del destinations[expired]
        destinations[key] = CopyDestination(path, frozenset(original_ids), folder, now + 3600)
    return key


def save_new_copy(candidate, path, unique):
    # Publish the verified file atomically without overwriting an existing entry.
    number = 1
    while True:
        destination = path if number == 1 else path.with_stem(f'{path.stem} ({number})')
        try:
            if os_name == 'nt':
                candidate.rename(destination)
            else:
                destination.hardlink_to(candidate)
        except FileExistsError:
            if not unique:
                raise HTTPException(409, 'A file already uses that name. Choose a new filename.') from None
            number += 1
        else:
            return destination


def compress_original_copy(original, destination, mode, target, cancelled):
    extension = output_extension(original, target)
    if not extension:
        return {'status': 'unsupported', 'message': original.problem or 'Choose a supported output format for this file.'}
    unique = destination is None or destination.folder
    folder = original.path.parent if destination is None else destination.path
    path = folder / copy_name(original, extension) if unique else destination.path
    if path.suffix.lower() != extension:
        raise HTTPException(409, 'The selected filename does not match the output format.')
    with TemporaryDirectory(prefix='.intersos-compression-', dir=path.parent) as temporary:
        source = Path(temporary) / 'source'
        candidate = Path(temporary) / 'candidate.part'
        stage_original(original, source)
        status, message = optimize_local(original.kind, source, candidate, cancelled, mode, target)
        if cancelled.is_set() or status == 'interrupted':
            return {'status': 'cancelled'}
        if status in ('skipped', 'unchanged'):
            return {'status': 'unsupported' if status == 'skipped' else status, 'message': message}
        if status not in ('optimized', 'converted'):
            raise HTTPException(422, message or 'Unable to compress this file.')
        output_stat = candidate.stat()
        saved = save_new_copy(candidate, path, unique)
        result_id = register_saved_result(saved, output_stat)
        return {'status': status, 'bytes': output_stat.st_size, 'name': saved.name, 'path': str(saved), 'resultId': result_id}


async def run_native_compression(request, cancelled, operation, *args):
    task = asyncio.create_task(run_in_threadpool(operation, *args, cancelled))
    try:
        while not task.done():
            await asyncio.wait((task,), timeout=.2)
            if not task.done() and await request.is_disconnected():
                cancelled.set()
        return task.result()
    finally:
        cancelled.set()
        if not task.done():
            await task


@router.post('/compress-local/inspect')
async def inspect_local_compression(request: Request):
    header = bytearray()
    async for chunk in request.stream():
        if len(header) + len(chunk) > HEADER_BYTES:
            raise HTTPException(413, 'The file header is too large.')
        header.extend(chunk)
    return {'kind': compression_kind(bytes(header))}


@router.post('/compress-local/copy/{original_id}')
async def compress_native_copy(original_id: str, request: Request, mode: LocalCompressionMode = 'balanced',
                               target: ConversionFormat | None = None, destination_id: str | None = None):
    with originals_lock:
        original = originals.get(original_id)
        destination = destinations.get(destination_id) if destination_id else None
    now = monotonic()
    if original is None or original.expires <= now:
        raise HTTPException(404, 'This file selection has expired. Choose the original again.')
    if destination_id and (destination is None or destination.expires <= now or original_id not in destination.original_ids):
        raise HTTPException(404, 'This save location has expired. Choose it again.')
    try:
        return await run_native_compression(request, Event(), compress_original_copy, original, destination, mode, target)
    except FileNotFoundError:
        raise HTTPException(404, 'The original file or destination folder could not be found.') from None
    except OSError:
        raise HTTPException(409, 'Unable to save the copy. Check that the destination folder is writable.') from None


@router.post('/compress-local/replace/{original_id}')
async def compress_local_original(original_id: str, request: Request, mode: LocalCompressionMode = 'balanced'):
    with originals_lock:
        original = originals.pop(original_id, None)
    if original is None or original.expires <= monotonic():
        raise HTTPException(404, 'This file selection has expired. Choose the original again.')
    cancelled = Event()
    replaced = False
    try:
        result = await run_native_compression(request, cancelled, replace_original, original, mode)
        replaced = result['status'] == 'replaced'
        return result
    except FileNotFoundError:
        raise HTTPException(404, 'The original file could not be found.') from None
    except OSError:
        raise HTTPException(409, 'Unable to replace this file. Check that it is writable and closed in other apps.') from None
    finally:
        if not replaced:
            with originals_lock:
                originals[original_id] = original


@router.post('/compress-local')
async def compress_local_file(request: Request, mode: LocalCompressionMode = 'balanced',
                              target: ConversionFormat | None = None):
    if request.headers.get('content-type') != 'application/octet-stream':
        raise HTTPException(415, 'Choose a local file to compress.')

    temporary = TemporaryDirectory(prefix='intersos-compression-')
    cancelled = Event()
    source = Path(temporary.name) / 'source'
    candidate = Path(temporary.name) / 'candidate.part'
    serving_file = False
    task = None
    size = 0
    try:
        with source.open('wb') as upload:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_FILE_BYTES:
                    raise HTTPException(413, 'This file exceeds the 1 GB limit.')
                upload.write(chunk)
        if not size:
            raise HTTPException(400, 'This file is empty.')
        kind = detect_compression_kind(source)
        task = asyncio.create_task(run_in_threadpool(
            optimize_local, kind, source, candidate, cancelled, mode, target,
        ))
        while not task.done():
            await asyncio.wait((task,), timeout=.2)
            if not task.done() and await request.is_disconnected():
                cancelled.set()
        status, message = task.result()
        if status == 'interrupted':
            return Response(status_code=204)
        headers = {
            'Cache-Control': 'no-store',
            'Access-Control-Expose-Headers': 'X-Compression-Status, X-Compression-Extension, X-Compression-Message',
            'X-Compression-Status': status,
            'X-Compression-Message': message,
        }
        if status in ('skipped', 'unchanged'):
            return Response(status_code=204, headers=headers)
        if status not in ('optimized', 'converted'):
            raise HTTPException(422, message or 'Unable to compress this file.')
        headers['X-Compression-Extension'] = converted_extension(kind, target) or kind
        response = FileResponse(candidate, media_type='application/octet-stream', headers=headers,
                                background=BackgroundTask(temporary.cleanup))
        serving_file = True
        return response
    except ClientDisconnect:
        return Response(status_code=204)
    except OSError:
        raise HTTPException(500, 'Unable to read or save the temporary compression file.') from None
    finally:
        cancelled.set()
        if task is not None and not task.done():
            await task
        if not serving_file:
            temporary.cleanup()
