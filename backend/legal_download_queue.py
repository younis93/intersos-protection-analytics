from __future__ import annotations

import errno
import hashlib
import http.client
import io
import json
import os
import re
import sqlite3
import ssl
import time
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile, SpooledTemporaryFile, TemporaryDirectory
from threading import Condition, RLock, Timer
from uuid import uuid4

from .legal_attachment_compression import MAX_OPTIMIZATION_WORKERS, converted_extension, optimize_attachment
from .legal_attachment_unlock import OpeningPasswordRequired, SUPPORTED_SUFFIXES, create_unlocked_copy, is_encrypted_attachment
from .legal_download_http import DownloadError, completed_file_extension, file_extension, http_download_error, open_attachment, response_size, resume_validator, resumed_size
from .legal_download_import import clean_filename_stem, download_key, filename_stem, parse_link


FILE_LIMIT = 50 * 1024 * 1024
SPEED_WINDOW_SECONDS = 3
CHUNK_SIZE = 128 * 1024
SOURCE_CHUNK_SIZE = 1024 * 1024
FINISHED = {'completed', 'cancelled'}
WORKING = {'downloading', 'optimizing'}
QUEUE_PRIORITY = {
    status: index
    for index, group in enumerate((WORKING | {'pausing', 'cancelling'}, {'queued'}, {'paused', 'failed'}, FINISHED))
    for status in group
}
QUEUE_PAGE_SIZE = 20
RECOVERY_PAGE_SIZE = 500
ORIGINALS_FOLDER = 'Original Files'
MOVABLE = {'queued', 'paused', 'failed'}
RETRY_DELAYS = (1,)
LEGACY_BATCH = 'previous-downloads'
FOLDER_ACTION = 'Check that the save folder is available and that you can write to it, then retry.'


def transfer_failure(exc):
    if isinstance(exc, DownloadError):
        return exc
    if isinstance(exc, ssl.SSLError):
        return DownloadError('A secure connection to the file host could not be established.',
                             'Check whether the link opens securely, then contact the file owner if the error persists.')
    if isinstance(exc, TimeoutError):
        return DownloadError('The file host did not respond in time.', 'Check your internet connection, then retry.', temporary=True)
    if isinstance(exc, http.client.IncompleteRead):
        return DownloadError('The connection closed before the full attachment arrived.', 'Retry the download to retrieve the remaining data.', temporary=True)
    if isinstance(exc, OSError):
        if exc.errno in (errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC)) or getattr(exc, 'winerror', None) in (39, 112):
            return DownloadError('The destination drive is out of space.', 'Free space in the save location, then retry.')
        if exc.filename is not None or getattr(exc, 'winerror', None) in (5, 32):
            return DownloadError('The app could not save the file in the selected folder.', FOLDER_ACTION)
        return DownloadError('The connection to the file host failed.', 'Check your internet connection and confirm the file link still opens, then retry.', temporary=True)
    if isinstance(exc, ValueError):
        return DownloadError('The attachment link or a redirect was invalid.', 'Replace it with a direct HTTP or HTTPS attachment link.')
    return DownloadError('The download stopped unexpectedly.', 'Retry the download. If it fails again, check the attachment link and save folder.')


def protect(data):
    import win32crypt
    return win32crypt.CryptProtectData(data, 'Legal Platform downloads', None, None, None, 1)


def unprotect(data):
    import win32crypt
    return win32crypt.CryptUnprotectData(data, None, None, None, 1)[1]


def file_digest(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def publish_file(part, final):
    if os.name == 'nt':
        part.rename(final)  # Windows rename fails when the destination already exists.
    else:
        os.link(part, final)
        part.unlink()


def writable_folder(folder):
    path = Path(folder)
    if not path.is_absolute() or not path.is_dir():
        raise ValueError('Choose an existing download folder.')
    try:
        path = path.resolve()
        probe = path / f'.intersos-download-{uuid4().hex}.probe'
        with probe.open('xb'):
            pass
        probe.unlink()
    except OSError as exc:
        raise ValueError('The selected folder is unavailable or cannot be written to.') from exc
    return str(path)


def group_segments(group):
    segments = group.split('/') if group else []
    if len(segments) > 5 or any(not segment or clean_filename_stem(segment) != segment for segment in segments):
        raise ValueError('Choose a valid attachment group folder.')
    return segments


def grouped_destination(root, group):
    segments = group_segments(group)
    if not segments:
        return root
    path = Path(root)
    try:
        for segment in segments:
            path /= segment
            if path.is_symlink() or path.resolve() != path:
                raise ValueError('The attachment group folder must be inside the selected save folder.')
            path.mkdir(exist_ok=True)
            if path.is_symlink() or path.resolve(strict=True) != path:
                raise ValueError('The attachment group folder must be inside the selected save folder.')
    except OSError as exc:
        raise ValueError(f'The attachment group folder "{group}" is unavailable.') from exc
    return writable_folder(path)


@dataclass
class Download:
    id: str
    row: int
    case_id: str
    name: str
    url: str
    folder: str
    stem: str
    filename: str
    status: str = 'queued'
    received: int = 0
    total: int | None = None
    validator: list[str] | None = None
    extension: str = ''
    message: str = ''
    pending_digest: str = ''
    resume_requested: bool = False
    next_action: str = ''
    batch_id: str = LEGACY_BATCH
    hidden: bool = False
    retries: int = 0
    retry_at: float = 0
    compress: bool = False
    keep_original: bool = False
    compression_mode: str = 'lossless'
    convert_to: str | None = None
    original_in_subfolder: bool = False
    downloaded_digest: str = ''
    resume_on_reopen: bool = False
    compression_status: str = ''
    compression_message: str = ''
    saved_bytes: int | None = None
    original_filename: str = ''
    group_folder: str = ''
    attachment_column: int | None = None
    attachment_field: str = ''
    attachment_label: str = ''
    field_scoped: bool = False
    allow_large_files: bool = False
    size_limit_exceeded: bool = False
    metrics_epoch: int = 0
    period_received: int = 0
    outcome_epoch: int = 0
    session_id: str = ''
    discard_partial: bool = False
    unlocked_filename: str = ''
    encryption_status: str = ''
    name_overridden: bool = False

    @property
    def part(self):
        return Path(self.folder) / f'.intersos-download-{self.id}.part'

    @property
    def optimized_part(self):
        return self.part.with_suffix('.optimized.part')

    @property
    def ready_to_optimize(self):
        return self.status == 'queued' and not self.retry_at and bool(self.downloaded_digest and (self.compress or self.convert_to))

    @property
    def save_root(self):
        return str(Path(self.folder).parents[len(self.group_folder.split('/')) - 1]) if self.group_folder else self.folder

    def public(self):
        return {'id': self.id, 'row': self.row, 'caseId': self.case_id, 'name': self.name,
                'filename': self.filename, 'folder': self.folder, 'status': self.status,
                **({'url': self.url} if self.status == 'failed' else {}),
                **({'unlockedFilename': self.unlocked_filename} if self.unlocked_filename else {}),
                **({'encryptionStatus': self.encryption_status} if self.encryption_status else {}),
                **({'sizeLimitExceeded': True} if self.size_limit_exceeded else {}),
                **({'sizeWarning': True} if self.status == 'completed' and (self.saved_bytes if self.saved_bytes is not None else self.received) > FILE_LIMIT else {}),
                **({'saveRoot': self.save_root} if self.group_folder else {}),
                **({'attachmentColumn': self.attachment_column, 'attachmentField': self.attachment_field, 'attachmentLabel': self.attachment_label}
                   if self.attachment_column is not None else {}),
                'received': self.received, 'total': self.total, 'message': self.message, 'nextAction': self.next_action,
                'batchId': self.batch_id, 'retryAt': self.retry_at, 'readyToOptimize': self.ready_to_optimize,
                'compression': {'status': self.compression_status, 'message': self.compression_message, 'mode': self.compression_mode,
                                'savedBytes': self.saved_bytes, 'originalFilename': self.original_filename,
                                'originalFolder': ORIGINALS_FOLDER if self.original_filename and self.original_in_subfolder else ''} if self.compress or self.convert_to else None}

    def fail(self, error):
        self.status = 'failed'
        self.size_limit_exceeded = error.size_limit
        self.message = str(error)
        self.next_action = error.next_action
        self.retry_at = 0


OPTIMIZATION_LIMITS = (5, 7, 10, 15, MAX_OPTIMIZATION_WORKERS)
DEFAULT_DOWNLOAD_LIMIT = 10
DEFAULT_OPTIMIZATION_LIMIT = 10


class DownloadQueue:
    def __init__(self, root, *, transport=open_attachment, encrypt=protect, decrypt=unprotect, retry_delays=RETRY_DELAYS):
        root.mkdir(parents=True, exist_ok=True)
        self.root = root
        self.db = sqlite3.connect(root / 'queue.sqlite3', check_same_thread=False)
        self.db.execute('CREATE TABLE IF NOT EXISTS downloads (id TEXT PRIMARY KEY, payload BLOB NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS finished_download_cache (bucket INTEGER PRIMARY KEY, payload BLOB NOT NULL)')
        for event, records in (('insert', ('NEW',)), ('update', ('OLD', 'NEW')), ('delete', ('OLD',))):
            buckets = ', '.join(f'(({record}.rowid - 1) / {RECOVERY_PAGE_SIZE})' for record in records)
            self.db.execute(f'''CREATE TRIGGER IF NOT EXISTS invalidate_finished_cache_{event}
                              AFTER {event} ON downloads BEGIN
                                DELETE FROM finished_download_cache WHERE bucket IN ({buckets});
                              END''')
        self.db.execute('CREATE TABLE IF NOT EXISTS preferences (id INTEGER PRIMARY KEY, concurrency INTEGER NOT NULL, paused INTEGER NOT NULL)')
        preference_columns = {column[1] for column in self.db.execute('PRAGMA table_info(preferences)')}
        if 'optimization_concurrency' not in preference_columns:
            self.db.execute(f'ALTER TABLE preferences ADD COLUMN optimization_concurrency INTEGER NOT NULL DEFAULT {DEFAULT_OPTIMIZATION_LIMIT}')
        if 'current_batch_id' not in preference_columns:
            self.db.execute("ALTER TABLE preferences ADD COLUMN current_batch_id TEXT NOT NULL DEFAULT ''")
        if 'session_id' not in preference_columns:
            self.db.execute("ALTER TABLE preferences ADD COLUMN session_id TEXT NOT NULL DEFAULT ''")
        self.db.execute('CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, payload BLOB NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS download_profiles (name TEXT PRIMARY KEY, payload BLOB NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS imported_sources (id TEXT PRIMARY KEY, metadata BLOB NOT NULL, content BLOB NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS totals_period (id INTEGER PRIMARY KEY, started_at INTEGER NOT NULL)')
        self.db.commit()
        self.lock = RLock()
        self.encrypt = encrypt
        self.decrypt = decrypt
        self.transport = transport
        self.retry_delays = retry_delays
        self.retry_timer = None
        self.executor = ThreadPoolExecutor(max_workers=20, thread_name_prefix='legal-download')
        self.running = set()
        self.closed = False
        self.optimization_executor = ThreadPoolExecutor(max_workers=max(OPTIMIZATION_LIMITS), thread_name_prefix='legal-optimize')
        self.optimizing_workers = set()
        self.exit_pending = False
        self.transfer_samples = {}
        self.worker_finished = Condition(self.lock)
        self.version = uuid4().hex
        self.revision = 0
        self.change_listeners = set()
        period = self.db.execute('SELECT started_at FROM totals_period WHERE id = 1').fetchone()
        self.totals_epoch = period[0] if period else 0
        preferences = self.db.execute('SELECT concurrency, paused, optimization_concurrency, current_batch_id, session_id FROM preferences WHERE id = 1').fetchone()
        self.concurrency, self.paused, self.optimization_concurrency, self.current_batch_id, self.session_id = preferences or (
            DEFAULT_DOWNLOAD_LIMIT, False, DEFAULT_OPTIMIZATION_LIMIT, '', '')
        self.jobs = {}
        self.batches = {batch_id: json.loads(decrypt(payload)) for batch_id, payload in self.db.execute('SELECT id, payload FROM batches ORDER BY rowid')}
        self.imported_sources = {source_id: json.loads(decrypt(metadata)) for source_id, metadata in
                                 self.db.execute('SELECT id, metadata FROM imported_sources ORDER BY rowid')}
        legacy_open = self._load_downloads()
        if not self.session_id:
            self._adopt_saved_session(legacy_open)
        self.session_job_ids = [job.id for job in self.jobs.values() if job.session_id == self.session_id]

    def _adopt_saved_session(self, legacy_open):
        if not self.current_batch_id:
            self.current_batch_id = next(reversed(self.batches), '')
            if not self.current_batch_id and self.jobs:
                self.current_batch_id = self.jobs[next(reversed(self.jobs))].batch_id
        self.session_id = uuid4().hex
        with self.db:
            for job in self.jobs.values():
                if not job.hidden and (job.id in legacy_open or job.batch_id == self.current_batch_id):
                    job.session_id = self.session_id
                    self._write(job)
            self._write_preferences(self.concurrency, self.paused, self.optimization_concurrency, self.current_batch_id)

    def _load_downloads(self):
        # Terminal records can be unprotected together. Row writes invalidate their cache bucket in the same transaction.
        legacy_open = set()
        last_row = 0
        while first := self.db.execute('SELECT rowid FROM downloads WHERE rowid > ? ORDER BY rowid LIMIT 1', (last_row,)).fetchone():
            bucket = (first[0] - 1) // RECOVERY_PAGE_SIZE
            last_row = (bucket + 1) * RECOVERY_PAGE_SIZE
            records = self.db.execute('SELECT rowid, payload FROM downloads WHERE rowid BETWEEN ? AND ? ORDER BY rowid', (first[0], last_row)).fetchall()
            packed = self.db.execute('SELECT payload FROM finished_download_cache WHERE bucket = ?', (bucket,)).fetchone()
            signature = hashlib.sha256()
            for rowid, payload in records:
                signature.update(rowid.to_bytes(8, 'little'))
                signature.update(len(payload).to_bytes(8, 'little'))
                signature.update(payload)
            fingerprint = signature.hexdigest()
            cached = {}
            if packed:
                try:
                    cached_fingerprint, finished = json.loads(zlib.decompress(self.decrypt(packed[0])))
                    if cached_fingerprint == fingerprint and isinstance(finished, dict):
                        cached = finished
                except Exception:
                    pass  # The original download records are the source of truth.
            changed = []
            finished = {}
            for rowid, payload in records:
                key = str(rowid)
                data = cached.get(key)
                if data is None:
                    data = json.loads(self.decrypt(payload))
                job = Download(**data)
                self.jobs[job.id] = job
                if not self.session_id and not job.hidden and job.status not in FINISHED:
                    legacy_open.add(job.id)
                if not cached and job.status in FINISHED:
                    finished[key] = data
                if self._recover(job):
                    changed.append(job)
            if changed:
                with self.db:
                    for job in changed:
                        self._write(job)
            if len(finished) >= QUEUE_PAGE_SIZE and not changed:
                try:
                    payload = self.encrypt(zlib.compress(json.dumps([fingerprint, finished], ensure_ascii=False).encode('utf-8')))
                    with self.db:
                        self.db.execute('INSERT OR REPLACE INTO finished_download_cache VALUES (?, ?)', (bucket, payload))
                except Exception:
                    pass  # A cache write failure must not prevent recovery.
        return legacy_open

    def _recover(self, job):
        if job.status in FINISHED:
            return False
        if job.hidden and job.status == 'failed' and (job.discard_partial or job.session_id and job.session_id != self.session_id):
            if not job.discard_partial:
                return False
            try:
                self._discard_failed_partial(job)
                return True
            except OSError:
                return False
        before = replace(job)
        try:
            if self._recover_publication(job):
                self._unlock_saved_attachment(job)
                self._save(job)
                return False
            job.optimized_part.unlink(missing_ok=True)
            try:
                received = job.part.stat().st_size
            except FileNotFoundError:
                received = 0
            if self.totals_epoch and job.metrics_epoch == self.totals_epoch:
                job.period_received += max(0, received - job.received)
            job.received = received
            if job.status == 'cancelling':
                self._cancel(job)
            elif job.status != 'failed':
                if job.status in WORKING | {'queued'} or self.paused and job.status == 'paused':
                    job.resume_on_reopen = True
                job.status = 'paused'
                job.resume_requested = False
                job.retry_at = 0
                job.message = 'Restored after the app closed. Resume to continue.'
            elif not job.next_action:
                previous_status = re.search(r'\bHTTP (\d{3})\b', job.message)
                if previous_status:
                    job.fail(http_download_error(int(previous_status[1])))
                else:
                    job.next_action = 'Check the attachment link and save folder, then retry.'
        except OSError:
            error = DownloadError('The saved download folder is unavailable.', FOLDER_ACTION)
            if job.hidden and job.status == 'cancelling':
                return False
            if job.status == 'failed':
                job.fail(error)
            else:
                self._fail(job, error)
        return job != before

    def _write(self, job):
        payload = self.encrypt(json.dumps(asdict(job), ensure_ascii=False).encode('utf-8'))
        self.db.execute('INSERT INTO downloads VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload', (job.id, payload))

    def _save(self, job):
        with self.db:
            self._write(job)
        self._mark_changed()

    def _write_preferences(self, concurrency, paused, optimization_concurrency, current_batch_id, session_id=None):
        self.db.execute('INSERT OR REPLACE INTO preferences (id, concurrency, paused, optimization_concurrency, current_batch_id, session_id) VALUES (1, ?, ?, ?, ?, ?)',
                        (concurrency, paused, optimization_concurrency, current_batch_id, session_id or self.session_id))

    def _current(self, job):
        return not job.hidden and job.session_id == self.session_id

    def _session_jobs(self):
        return (self.jobs[job_id] for job_id in self.session_job_ids)

    def _mark_changed(self):
        self.revision += 1
        for listener in self.change_listeners:
            listener()

    def subscribe_changes(self, listener):
        with self.lock:
            self.change_listeners.add(listener)

    def unsubscribe_changes(self, listener):
        with self.lock:
            self.change_listeners.discard(listener)

    def next_speed_expiry(self):
        with self.lock:
            if self.transfer_samples:
                return max(0, min(self.transfer_samples) + SPEED_WINDOW_SECONDS - time.monotonic())
            return None

    def snapshot_page(self, known=None, *, page=0, status='all'):
        with self.lock:
            second = int(time.monotonic())
            self._prune_transfer_samples(second)
            revision = f'{self.version}:{self.revision}:page:{status}:{page}'
            if self.transfer_samples:
                revision += f':{second}'
            if known == revision:
                return {'revision': revision}
            counts = Counter()
            resumable = Counter()
            paused_batches = Counter()
            groups = ([], [], [], [])
            pausing = False
            downloaded_bytes = completed_original_bytes = final_bytes = 0
            page_end = (page + 1) * QUEUE_PAGE_SIZE
            for job in self._session_jobs():
                if not self._current(job):
                    continue
                state = job.status
                priority = QUEUE_PRIORITY[state]
                category = 'active' if priority < 2 else state
                counts[category] += 1
                counts['all'] += 1
                downloaded_bytes += job.received
                if state == 'completed':
                    completed_original_bytes += job.received
                    final_bytes += job.saved_bytes if job.saved_bytes is not None else job.received
                if state == 'pausing':
                    pausing = True
                if state == 'paused':
                    paused_batches[job.batch_id] += 1
                    if job.resume_on_reopen:
                        resumable[job.batch_id] += 1
                if status in ('all', category) and len(groups[priority]) < page_end:
                    groups[priority].append(job)
            matched = counts[status]
            current_page = min(page, max(0, (matched - 1) // QUEUE_PAGE_SIZE))
            offset = current_page * QUEUE_PAGE_SIZE
            entries = []
            for group in groups:
                if offset < len(group):
                    entries.extend(self._queue_page_entry(job) for job in group[offset:offset + QUEUE_PAGE_SIZE - len(entries)])
                offset = max(0, offset - len(group))
                if len(entries) == QUEUE_PAGE_SIZE:
                    break
            recoverable = self._latest_paused_batch(resumable)
            restorable = self._latest_paused_batch(paused_batches)
            downloading = [self.jobs[job_id].batch_id for job_id in self.running
                           if self.jobs[job_id].status == 'downloading' and self._current(self.jobs[job_id])]
            downloading_batches = set(downloading)
            speed = sum(sample[batch_id] for sample in self.transfer_samples.values() for batch_id in downloading_batches) // SPEED_WINDOW_SECONDS
            return {'revision': revision, 'filter': status, 'page': current_page, 'matched': matched, 'counts': dict(counts),
                    'paused': bool(self.paused), 'canContinue': bool(self.paused or counts['paused'] or pausing),
                    'concurrency': self.concurrency, 'optimizationConcurrency': self.optimization_concurrency,
                    'currentBatchId': self.current_batch_id, 'items': entries, 'batches': [recoverable] if recoverable else [],
                    'restorableBatch': restorable,
                    'transfers': len(downloading), 'speed': speed,
                    'sizes': {'downloadedBytes': downloaded_bytes, 'completedOriginalBytes': completed_original_bytes, 'finalBytes': final_bytes}}

    def _latest_paused_batch(self, batches):
        if not batches:
            return None
        batch_id = next((key for key in reversed(self.batches) if key in batches), next(iter(batches), None))
        source, sheet, origin = self._batch_source(batch_id)
        return {'id': batch_id, 'source': source, 'sheet': sheet, **({'sourceOrigin': origin} if origin else {}), 'resumable': batches[batch_id]}

    def _batch_source(self, batch_id):
        details = self.batches.get(batch_id, {})
        source, sheet = details.get('source', ''), details.get('sheet', '')
        return ('' if source == 'Imported files' and not sheet else source), sheet, details.get('sourceOrigin')

    def batch_settings(self, batch_id):
        with self.lock:
            jobs = [job for job in self._session_jobs() if job.batch_id == batch_id and self._current(job)]
            if not jobs:
                raise KeyError(batch_id)
            source, sheet, origin = self._batch_source(batch_id)
            details = self.batches.get(batch_id, {})
            setup = details.get('importSetup')
            fingerprint = details.get('sourceFingerprint', '')
            source_id = setup.get('sourceId') if setup else None
            if origin != 'workspace' and fingerprint:
                if self.imported_sources.get(source_id, {}).get('digest') != fingerprint:
                    source_id = next((key for key, item in self.imported_sources.items() if item['digest'] == fingerprint), None)
            folders = {job.save_root for job in jobs}
            result = {'source': source, 'sheet': sheet, 'sourceOrigin': origin, 'sourceId': source_id,
                      'sourceFingerprint': fingerprint, 'setup': setup, 'folder': next(iter(folders)) if len(folders) == 1 else None}
            for key, field in (('compress', 'compress'), ('compressionMode', 'compression_mode'), ('keepOriginal', 'keep_original'),
                               ('convertTo', 'convert_to'), ('allowLargeFiles', 'allow_large_files')):
                values = {getattr(job, field) for job in jobs}
                if len(values) == 1:
                    result[key] = next(iter(values))
            if source == 'Pasted URLs' and not sheet:
                result['links'] = [{'url': job.url, 'stem': job.stem} for job in jobs]
                if 'pasteSetup' in details:
                    result['pasteSetup'] = details['pasteSetup']
            else:
                result['attachmentColumns'] = [{'column': column, 'label': label} for column, label in sorted({
                    job.attachment_column: job.attachment_label for job in jobs if job.attachment_column is not None}.items())]
                if setup:
                    names = [{'row': job.row, 'attachmentColumn': job.attachment_column, 'url': job.url, 'stem': job.stem}
                             for job in jobs if setup.get('manual') or job.name_overridden]
                    if names:
                        result['names'] = names
            return result

    def _queue_page_entry(self, job):
        entry = job.public()
        if job.status == 'paused':
            source, sheet, origin = self._batch_source(job.batch_id)
            if source and origin == 'workspace':
                entry['pausedSource'] = {'kind': 'workspace', 'name': source, 'sheet': sheet}
            elif source == 'Pasted URLs' and not sheet and job.url:
                entry['pausedSource'] = {'kind': 'links', 'url': job.url}
            elif source and (source != 'Pasted URLs' or sheet):
                entry['pausedSource'] = {'kind': 'spreadsheet', 'name': source, 'sheet': sheet}
        return entry

    def _mutation_snapshot(self, current_only, page_view):
        if page_view is not None:
            page, status = page_view
            return self.snapshot_page(page=page, status=status)
        return self.snapshot(current_only=current_only)

    def case_downloads(self, case_id):
        def normalized(value):
            return re.sub(r'^([0-9]+)\.0$', r'\1', value.strip())

        with self.lock:
            key = normalized(case_id)
            return [job.public() for job in self._session_jobs() if self._current(job) and normalized(job.case_id) == key]

    def totals(self):
        with self.lock:
            totals = dict.fromkeys(('downloaded', 'original', 'final', 'partial', 'copies', 'completed', 'failed', 'cancelled'), 0)
            for job in self.jobs.values():
                if self.totals_epoch:
                    if job.metrics_epoch == self.totals_epoch:
                        totals['downloaded'] += job.period_received
                    if job.outcome_epoch != self.totals_epoch:
                        continue
                else:
                    totals['downloaded'] += job.received
                    if job.status != 'completed':
                        totals['partial'] += job.received
                if job.status in ('completed', 'failed', 'cancelled'):
                    totals[job.status] += 1
                if job.status == 'completed':
                    totals['original'] += job.received
                    totals['final'] += job.saved_bytes if job.saved_bytes is not None else job.received
                    if job.original_filename:
                        totals['copies'] += job.received
            return {'resetAt': self.totals_epoch or None, **totals}

    def reset_totals(self):
        with self.lock:
            epoch = max(int(time.time() * 1000), self.totals_epoch + 1)
            active = [self.jobs[job_id] for job_id in self.running if self.jobs[job_id].status in ('downloading', 'pausing', 'cancelling')]
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO totals_period VALUES (1, ?)', (epoch,))
                for job in active:
                    self._write(replace(job, metrics_epoch=epoch, period_received=0))
            self.totals_epoch = epoch
            for job in active:
                job.metrics_epoch, job.period_received = epoch, 0
            return self.totals()

    def _fail(self, job, error):
        job.fail(error)
        job.outcome_epoch = self.totals_epoch

    def snapshot(self, known=None, *, current_only=False):
        with self.lock:
            second = int(time.monotonic())
            self._prune_transfer_samples(second)
            revision = f'{self.version}:{self.revision}'
            if current_only:
                revision += ':current'
            if self.transfer_samples:
                revision += f':{second}'
            if known == revision:
                return {'revision': revision}
            counts = {}
            downloaded_bytes = Counter()
            completed_bytes = Counter()
            unfinished_bytes = Counter()
            original_copy_bytes = Counter()
            processing = {}
            transferred = Counter()
            for sample in self.transfer_samples.values():
                transferred.update(sample)
            resumable = Counter()
            for job in self.jobs.values():
                counts.setdefault(job.batch_id, Counter())[job.status] += 1
                if job.status == 'paused' and job.resume_on_reopen:
                    resumable[job.batch_id] += 1
                if job.status == 'completed':
                    downloaded_bytes[job.batch_id] += job.received
                    completed_bytes[job.batch_id] += job.saved_bytes if job.saved_bytes is not None else job.received
                    if job.original_filename:
                        original_copy_bytes[job.batch_id] += job.received
                else:
                    unfinished_bytes[job.batch_id] += job.received
                    if job.downloaded_digest and job.status != 'cancelled':
                        staged = processing.setdefault(job.batch_id, Counter())
                        staged['stagedDownloads'] += 1
                        staged['stagedBytes'] += job.received
                        if job.ready_to_optimize:
                            staged['readyToOptimize'] += 1
                            staged['readyToOptimizeBytes'] += job.received
            batches = [self.batch_summary(batch_id, self.batches.get(batch_id, {}), statuses, downloaded_bytes[batch_id], resumable[batch_id],
                                          completed_bytes[batch_id], transferred[batch_id] // SPEED_WINDOW_SECONDS,
                                          unfinished_bytes[batch_id], original_copy_bytes[batch_id], processing.get(batch_id, Counter()))
                       for batch_id, statuses in counts.items()]
            items = [job.public() for job in self.jobs.values()
                     if not job.hidden and (not current_only or job.status not in FINISHED or job.batch_id == self.current_batch_id)]
            return {'revision': revision, 'paused': bool(self.paused), 'concurrency': self.concurrency, 'optimizationConcurrency': self.optimization_concurrency,
                    'currentBatchId': self.current_batch_id, 'items': items, 'batches': batches[::-1]}

    @staticmethod
    def batch_summary(batch_id, details, counts, downloaded_bytes, resumable, completed_bytes, speed, unfinished_bytes, original_copy_bytes, processing):
        total = sum(counts.values())
        remaining = total - sum(counts[status] for status in ('completed', 'failed', 'cancelled'))
        return {'id': batch_id, 'source': details.get('source', 'Previous downloads'), 'sheet': details.get('sheet', ''),
                'createdAt': details.get('createdAt'), 'total': total, 'completed': counts['completed'],
                'failed': counts['failed'], 'cancelled': counts['cancelled'], 'remaining': remaining, 'downloadedBytes': downloaded_bytes, 'sourceFingerprint': details.get('sourceFingerprint', ''), 'resumable': resumable, 'completedBytes': completed_bytes,
                'unfinishedBytes': unfinished_bytes, 'originalCopyBytes': original_copy_bytes,
                'stagedDownloads': processing['stagedDownloads'], 'stagedBytes': processing['stagedBytes'],
                'readyToOptimize': processing['readyToOptimize'], 'readyToOptimizeBytes': processing['readyToOptimizeBytes'],
                'optimizing': counts['optimizing'],
                'downloadBytesPerSecond': speed if counts['downloading'] else 0, 'downloading': counts['downloading']}

    def _prune_transfer_samples(self, second):
        for timestamp in tuple(self.transfer_samples):
            if timestamp <= second - SPEED_WINDOW_SECONDS:
                del self.transfer_samples[timestamp]

    def mark_duplicates(self, rows):
        with self.lock:
            downloaded = set()
            grouped = set()
            scoped = set()
            for job in self.jobs.values():
                if job.status != 'completed':
                    continue
                key = download_key(job.case_id, job.url, job.stem)
                group = job.group_folder.casefold()
                downloaded.add(key)
                if group:
                    grouped.add((group, key))
                if job.field_scoped:
                    field = (job.attachment_column, job.attachment_field.casefold())
                    scoped.add((group, key, field))
                    scoped.add(('', key, field))
        for row in rows:
            key = download_key(row['caseId'].strip(), row['url'], row.get('filenameStem', ''))
            group = (row.get('groupFolder') or '').casefold()
            if row.get('fieldScoped'):
                field = (row.get('attachmentColumn'), row.get('attachmentField', '').casefold())
                repeat = (group, key, field) in scoped
            else:
                repeat = (group, key) in grouped if group else key in downloaded
            row['alreadyDownloaded'] = not row['error'] and repeat

    def download_profiles(self):
        with self.lock:
            return [json.loads(self.decrypt(payload)) for (payload,) in self.db.execute(
                'SELECT payload FROM download_profiles ORDER BY name')]

    def save_download_profile(self, profile):
        with self.lock, self.db:
            self.db.execute('INSERT INTO download_profiles VALUES (?, ?)',
                            (profile['name'].casefold(), self.encrypt(json.dumps(profile).encode('utf-8'))))

    def delete_download_profile(self, name):
        with self.lock, self.db:
            self.db.execute('DELETE FROM download_profiles WHERE name = ?', (name.casefold(),))

    def report_batches(self):
        with self.lock:
            return [{'id': key, 'source': entry['source'], 'sheet': entry['sheet'], 'createdAt': entry.get('createdAt', 0)}
                    for key, entry in reversed(self.batches.items())]

    def batch_report(self, batch_id):
        with self.lock:
            batch = self.batches.get(batch_id)
            if batch is None:
                raise KeyError(batch_id)
            rows = [(job.row, job.case_id, job.attachment_label or job.attachment_field, job.filename,
                     str(Path(job.folder) / job.filename) if job.status == 'completed' else '',
                     job.status, job.message, job.next_action) for job in self.jobs.values() if job.batch_id == batch_id]
            rows.extend((row['row'], row['caseId'], row['attachmentField'], row['filename'],
                         '', 'skipped', row['reason'], '') for row in batch.get('skipped', []))
            return batch['source'], batch['sheet'], sorted(rows, key=lambda row: row[0])

    def failed_rows(self, batch_id=None):
        with self.lock:
            return [(job.case_id, job.name, job.url, job.row, job.filename, job.folder, job.message, job.next_action, job.stem,
                     job.attachment_label or job.attachment_field)
                    for job in self.jobs.values() if job.status == 'failed' and not job.hidden and (not batch_id or job.batch_id == batch_id)]

    def remember_source(self, name, raw, sheets):
        raw = io.BytesIO(raw) if isinstance(raw, bytes) else raw
        raw.seek(0)
        fingerprint = hashlib.sha256()
        staged = NamedTemporaryFile(dir=self.root, prefix='spreadsheet-', suffix='.tmp', delete=False)
        temporary = Path(staged.name)
        try:
            with staged:
                while chunk := raw.read(SOURCE_CHUNK_SIZE):
                    fingerprint.update(chunk)
                    protected = self.encrypt(chunk)
                    staged.write(len(protected).to_bytes(4, 'little'))
                    staged.write(protected)
            digest = fingerprint.hexdigest()
            with self.lock:
                for source_id, source in self.imported_sources.items():
                    if source['name'] == name and source['digest'] == digest:
                        self.update_source_sheets(source_id, sheets)
                        return source_id
                source_id = uuid4().hex
                source = {'name': name, 'digest': digest, 'sheets': sheets, 'importedAt': int(time.time() * 1000), 'chunked': True}
                path = self.root / f'{source_id}.spreadsheet'
                temporary.replace(path)
                try:
                    with self.db:
                        self.db.execute('INSERT INTO imported_sources VALUES (?, ?, ?)', (source_id, self.encrypt(json.dumps(source).encode('utf-8')), b''))
                except Exception:
                    path.unlink(missing_ok=True)
                    raise
                self.imported_sources[source_id] = source
                return source_id
        finally:
            temporary.unlink(missing_ok=True)

    def update_source_sheets(self, source_id, sheets):
        with self.lock:
            source = self.imported_sources[source_id]
            if source['sheets'] != sheets:
                updated = {**source, 'sheets': sheets}
                with self.db:
                    self.db.execute('UPDATE imported_sources SET metadata = ? WHERE id = ?', (self.encrypt(json.dumps(updated).encode('utf-8')), source_id))
                self.imported_sources[source_id] = updated

    def list_sources(self):
        with self.lock:
            return [{'id': source_id, 'name': source['name'], 'displayName': source.get('displayName', source['name']), 'importedAt': source['importedAt']}
                    for source_id, source in reversed(self.imported_sources.items())]

    def source_details(self, source_id):
        with self.lock:
            source = self.imported_sources.get(source_id)
            if source is None:
                raise KeyError(source_id)
            return {'id': source_id, 'name': source['name'], 'displayName': source.get('displayName', source['name']),
                    'importedAt': source['importedAt'], 'sheets': source['sheets'], 'fingerprint': source['digest']}

    def rename_source(self, source_id, display_name):
        with self.lock:
            updated = {**self.imported_sources[source_id], 'displayName': display_name}
            with self.db:
                self.db.execute('UPDATE imported_sources SET metadata = ? WHERE id = ?', (self.encrypt(json.dumps(updated).encode('utf-8')), source_id))
            self.imported_sources[source_id] = updated
            return self.source_details(source_id)

    @contextmanager
    def open_source(self, source_id):
        with self.lock:
            source = self.imported_sources[source_id]
            if not source.get('chunked'):
                (content,) = self.db.execute('SELECT content FROM imported_sources WHERE id = ?', (source_id,)).fetchone()
        if not source.get('chunked'):
            with io.BytesIO(self.decrypt(content)) as raw:
                yield raw, source['name']
            return
        fingerprint = hashlib.sha256()
        with SpooledTemporaryFile(max_size=4 * SOURCE_CHUNK_SIZE, dir=self.root, mode='w+b') as raw:
            with (self.root / f'{source_id}.spreadsheet').open('rb') as encrypted:
                while header := encrypted.read(4):
                    size = int.from_bytes(header, 'little')
                    if len(header) != 4 or not 0 < size <= 2 * SOURCE_CHUNK_SIZE:
                        raise ValueError('The saved spreadsheet is damaged. Import it again.')
                    protected = encrypted.read(size)
                    if len(protected) != size:
                        raise ValueError('The saved spreadsheet is incomplete. Import it again.')
                    chunk = self.decrypt(protected)
                    raw.write(chunk)
                    fingerprint.update(chunk)
            if fingerprint.hexdigest() != source['digest']:
                raise ValueError('The saved spreadsheet is damaged. Import it again.')
            raw.seek(0)
            yield raw, source['name']

    def submit(self, folder, concurrency, rows, source='Imported files', sheet='', *, compress=False, keep_original=False, compression_mode='lossless', convert_to=None, source_fingerprint='', source_origin=None, import_setup=None, paste_setup=None, skipped=None, allow_large_files=False, current_only=False, page_view=None):
        path = writable_folder(folder)
        batch_id = uuid4().hex
        details = {'source': source, 'sheet': sheet, 'sourceFingerprint': source_fingerprint, 'createdAt': int(time.time() * 1000)}
        if source_origin:
            details['sourceOrigin'] = source_origin
        if import_setup:
            details['importSetup'] = import_setup
        if paste_setup is not None:
            details['pasteSetup'] = paste_setup
        if skipped:
            details['skipped'] = skipped
        max_depth = len((import_setup or {}).get('groupColumns') or []) or 1
        jobs = []
        for row in rows:
            parse_link(row.url)
            case_id, name = row.caseId.strip(), row.name.strip()
            custom_stem = row.filenameStem
            if custom_stem is None and (not case_id or not name):
                raise ValueError('Choose filename columns or provide a Case ID and Name for each download.')
            stem = clean_filename_stem(custom_stem.strip()) if custom_stem is not None else filename_stem(case_id, name)
            if not stem or stem == '-':
                raise ValueError('Each download needs a usable filename.')
            group = getattr(row, 'groupFolder', None) or ''
            if len(group_segments(group)) > max_depth:
                raise ValueError('Choose a valid attachment group folder.')
            jobs.append(Download(uuid4().hex, row.row, case_id, name, row.url, path, stem, stem, group_folder=group,
                                 attachment_column=row.attachmentColumn, attachment_field=row.attachmentField, attachment_label=row.attachmentLabel,
                                 field_scoped=row.fieldScoped, batch_id=batch_id, compress=compress, keep_original=bool(compress or convert_to) and keep_original,
                                 compression_mode=compression_mode if compress else 'lossless', convert_to=convert_to,
                                 original_in_subfolder=True, allow_large_files=allow_large_files,
                                 name_overridden=row.nameOverridden))
        with self.lock:
            if self.exit_pending or self.closed:
                raise ValueError('The app is closing. Try again if it stays open.')
            destinations = {group: grouped_destination(path, group) for group in dict.fromkeys(job.group_folder for job in jobs)}
            for job in jobs:
                job.folder = destinations[job.group_folder]
                job.session_id = self.session_id
            with self.db:
                self.db.execute('INSERT INTO batches VALUES (?, ?)', (batch_id, self.encrypt(json.dumps(details).encode('utf-8'))))
                for job in jobs:
                    self._write(job)
                self._write_preferences(concurrency, self.paused, self.optimization_concurrency, batch_id)
            self.concurrency = concurrency
            self.current_batch_id = batch_id
            self.batches[batch_id] = details
            self.jobs.update((job.id, job) for job in jobs)
            self.session_job_ids.extend(job.id for job in jobs)
            self._mark_changed()
            self._dispatch()
            return {**self._mutation_snapshot(current_only, page_view), 'submittedBatchId': batch_id}

    def _dispatch(self):
        if self.retry_timer:
            self.retry_timer.cancel()
            self.retry_timer = None
        if self.closed or self.exit_pending or self.paused:
            return
        now = time.time()
        next_retry = None
        downloading = len(self.running) - len(self.optimizing_workers)
        for job in self._session_jobs():
            optimization_full = len(self.optimizing_workers) >= self.optimization_concurrency
            if downloading >= self.concurrency and optimization_full:
                break
            if job.hidden or job.status != 'queued' or job.id in self.running:
                continue
            optimize = bool(job.downloaded_digest and (job.compress or job.convert_to))
            if optimize and optimization_full or not optimize and downloading >= self.concurrency:
                continue
            if job.retry_at > now:
                next_retry = min(next_retry or job.retry_at, job.retry_at)
                continue
            job.retry_at = 0
            job.message = ''
            job.status = 'optimizing' if optimize else 'downloading'
            self._save(job)
            self.running.add(job.id)
            if optimize:
                self.optimizing_workers.add(job.id)
                self.optimization_executor.submit(self._run, job, True)
            else:
                downloading += 1
                self.executor.submit(self._run, job)
        if next_retry:
            self.retry_timer = Timer(max(0, next_retry - time.time()), self._wake_retry)
            self.retry_timer.daemon = True
            self.retry_timer.start()

    def _wake_retry(self):
        with self.lock:
            self._dispatch()

    def _schedule_failure(self, job, error):
        if (error.temporary or error.recheck) and not job.retries and self.retry_delays and error.retry_after <= 300:
            delay = max(self.retry_delays[0], error.retry_after)
            job.retries += 1
            job.status = 'queued'
            job.retry_at = time.time() + delay
            job.message = f'{error} One automatic retry is scheduled.'
        else:
            self._fail(job, error)

    def _cancel(self, job, *, remove_partial=True):
        if remove_partial:
            job.part.unlink(missing_ok=True)
            job.optimized_part.unlink(missing_ok=True)
        job.status = 'cancelled'
        job.outcome_epoch = self.totals_epoch
        job.received = 0
        job.total = None
        job.message = ''
        job.next_action = ''
        job.pending_digest = ''
        job.downloaded_digest = ''
        job.retry_at = 0

    @staticmethod
    def _discard_failed_partial(job):
        job.part.unlink(missing_ok=True)
        job.optimized_part.unlink(missing_ok=True)
        job.discard_partial = False

    def action(self, action, ids, replacement=None, concurrency=None, batch_id=None, *, clear_status=None, optimization_concurrency=None, allow_large_files=False, current_only=False, page_view=None):
        with self.lock:
            if self.exit_pending or self.closed:
                raise ValueError('The app is closing. Try again if it stays open.')
            if action == 'newSession':
                return self._start_new_session(current_only, page_view)
            if action in ('concurrency', 'optimizationConcurrency', 'pauseAll', 'continueAll'):
                download_limit = concurrency if action == 'concurrency' else self.concurrency
                optimization_limit = optimization_concurrency if action == 'optimizationConcurrency' else self.optimization_concurrency
                paused = action == 'pauseAll' if action in ('pauseAll', 'continueAll') else self.paused
                if optimization_limit not in OPTIMIZATION_LIMITS:
                    raise ValueError('Choose a limit of 5, 7, 10, 15, or 20 optimizations.')
                with self.db:
                    self._write_preferences(download_limit, paused, optimization_limit, self.current_batch_id)
                self.concurrency, self.paused, self.optimization_concurrency = download_limit, paused, optimization_limit
                self._mark_changed()
            targets = self.jobs.values() if action in ('pauseAll', 'continueAll', 'retryFailed', 'clear', 'resumeBatch') else (
                self.jobs[item] for item in dict.fromkeys(ids) if item in self.jobs)
            if action == 'clear':
                if current_only and page_view is None and clear_status in FINISHED:
                    batch_id = self.current_batch_id or None
                statuses = FINISHED | {'failed'} if clear_status == 'all' else {clear_status} if clear_status else FINISHED
                archived = [job for job in targets if not job.hidden and job.status in statuses
                            and (self._current(job) if page_view is not None else
                                 not current_only or job.status == 'failed' or job.batch_id == self.current_batch_id)
                            and (not batch_id or job.batch_id == batch_id)]
                with self.db:
                    for job in archived:
                        self._write(replace(job, hidden=True))
                for job in archived:
                    job.hidden = True
                if archived:
                    self._mark_changed()
                return self._mutation_snapshot(current_only, page_view)
            if action == 'resumeBatch':
                if not batch_id:
                    raise ValueError('Choose a batch to resume.')
                resumed = [replace(job, status='queued', resume_on_reopen=False, message='', session_id=self.session_id) for job in targets
                           if job.batch_id == batch_id and job.status == 'paused' and job.resume_on_reopen and not job.hidden]
                if not resumed:
                    raise ValueError('There are no unfinished downloads left to resume in this batch.')
                with self.db:
                    for job in resumed:
                        self._write(job)
                    self._write_preferences(self.concurrency, False, self.optimization_concurrency, batch_id)
                self.session_job_ids.extend(job.id for job in resumed if self.jobs[job.id].session_id != self.session_id)
                self.jobs.update((job.id, job) for job in resumed)
                self.paused = False
                self.current_batch_id = batch_id
                self._mark_changed()
                self._dispatch()
                return self._mutation_snapshot(current_only, page_view)
            for job in targets:
                if job.hidden or (batch_id and job.batch_id != batch_id):
                    continue
                if page_view is not None and not self._current(job):
                    continue
                try:
                    if action in ('pause', 'pauseAll') and (job.status == 'queued' or job.status in WORKING):
                        job.resume_on_reopen = False
                        job.status = 'pausing' if job.id in self.running else 'paused'
                    elif action in ('pause', 'pauseAll') and job.status == 'pausing':
                        job.resume_requested = False
                    elif action in ('resume', 'continueAll') and job.status == 'pausing':
                        job.resume_requested = True
                    elif job.status == 'paused' and action in ('continueAll', 'resume'):
                        job.resume_on_reopen = False
                        job.message = ''
                        job.status = 'queued'
                    elif action in ('retry', 'retryFailed') and job.status == 'failed':
                        if allow_large_files:
                            job.allow_large_files = True
                        if replacement and replacement != job.url:
                            parse_link(replacement)
                            job.part.unlink(missing_ok=True)
                            job.optimized_part.unlink(missing_ok=True)
                            job.url = replacement
                            job.extension = ''
                            job.validator = None
                            job.received = 0
                            job.total = None
                            job.downloaded_digest = ''
                            job.pending_digest = ''
                            job.original_filename = ''
                            job.saved_bytes = None
                            job.compression_status = ''
                            job.compression_message = ''
                            job.filename = job.stem
                        job.status = 'queued'
                        job.message = ''
                        job.next_action = ''
                        job.retries = 0
                        job.retry_at = 0
                        job.size_limit_exceeded = False
                    elif action == 'cancel' and job.status not in FINISHED:
                        if job.id in self.running:
                            job.status = 'cancelling'
                        else:
                            self._cancel(job)
                    else:
                        continue
                except OSError:
                    self._fail(job, DownloadError('The partial download could not be removed.', FOLDER_ACTION))
                self._save(job)
            self._dispatch()
            return self._mutation_snapshot(current_only, page_view)

    def _start_new_session(self, current_only, page_view):
        next_session = uuid4().hex
        jobs = [job for job in self._session_jobs() if job.session_id == self.session_id and (not job.hidden or job.status == 'failed')]
        folder_counts = Counter(job.folder for job in jobs if job.id not in self.running
                                and job.status not in FINISHED and not job.pending_digest)
        partial_ids_by_folder = {}
        for folder, count in folder_counts.items():
            if count < 16:
                continue
            try:
                with os.scandir(folder) as entries:
                    prefix = '.intersos-download-'
                    partial_ids_by_folder[folder] = {entry.name[len(prefix):].split('.', 1)[0].casefold() for entry in entries
                                                     if entry.name.lower().startswith(prefix) and entry.name.lower().endswith('.part')}
            except OSError:
                pass  # Keep the per-file cleanup and warning for unavailable folders.
        clean_without_io = {job.id for job in jobs if job.id not in self.running and not job.pending_digest
                            and job.folder in partial_ids_by_folder and job.id.casefold() not in partial_ids_by_folder[job.folder]}
        with self.db:
            for job in jobs:
                state = job.status if job.status in FINISHED | {'failed'} else 'cancelling'
                updated = replace(job, hidden=True, status=state, resume_on_reopen=False, resume_requested=False,
                                  discard_partial=state == 'failed' and job.id not in clean_without_io)
                if state == 'cancelling' and job.id in clean_without_io:
                    self._cancel(updated, remove_partial=False)
                self._write(updated)
            self._write_preferences(self.concurrency, False, self.optimization_concurrency, '', next_session)
        self.session_id, self.current_batch_id, self.paused = next_session, '', False
        self.session_job_ids.clear()
        cleanup_failed = False
        cleaned = []
        for job in jobs:
            job.hidden = True
            job.resume_on_reopen = job.resume_requested = False
            job.discard_partial = job.status == 'failed' and job.id not in clean_without_io
            if job.status not in FINISHED | {'failed'}:
                if job.id in clean_without_io:
                    self._cancel(job, remove_partial=False)
                    continue
                job.status = 'cancelling'
            # Failed transfers can also leave a partial. Keep their historical outcome.
            if job.id not in self.running and (job.status == 'cancelling' or job.discard_partial):
                try:
                    if job.status == 'failed':
                        self._discard_failed_partial(job)
                    elif not self._recover_publication(job):
                        self._cancel(job)
                    cleaned.append(job)
                except OSError:
                    cleanup_failed = True
        if cleaned:
            with self.db:
                for job in cleaned:
                    self._write(job)
        self._mark_changed()
        self._dispatch()
        state = self._mutation_snapshot(current_only, page_view)
        if cleanup_failed:
            state['cleanupWarning'] = 'The new session is ready. Some old partial files could not be removed from their save folders.'
        return state

    def relocate(self, folder, ids, *, current_only=False, page_view=None):
        path = writable_folder(folder)
        with self.lock:
            jobs = [self.jobs.get(item) for item in dict.fromkeys(ids)]
            if not jobs or any(job is None or job.hidden or job.status not in MOVABLE
                               or (page_view is not None and not self._current(job)) for job in jobs):
                raise ValueError('Select queued, paused, or failed downloads. Pause active downloads before changing their folder.')
            changes = []
            destinations = {group: grouped_destination(path, group) for group in dict.fromkeys(job.group_folder for job in jobs)}
            for job in jobs:
                destination = destinations[job.group_folder]
                if os.path.normcase(job.folder) == os.path.normcase(destination):
                    continue
                moved = replace(job, folder=destination, received=0, total=None, validator=None, pending_digest='', downloaded_digest='', retry_at=0,
                                saved_bytes=None, original_filename='', compression_status='', compression_message='',
                                filename=job.stem + job.extension)
                if job.status == 'failed':
                    moved.next_action = 'Save folder changed. Select Retry to download again in the new folder.'
                else:
                    moved.message = 'Save folder changed. The download will start from the beginning in the new folder.'
                changes.append((job.part, moved))
            with self.db:
                for _, job in changes:
                    self._write(job)
            self.jobs.update((job.id, job) for _, job in changes)
            if changes:
                self._mark_changed()
            for old_part, job in changes:
                try:
                    old_part.unlink(missing_ok=True)
                except OSError:
                    if job.status == 'failed':
                        job.next_action += ' The old partial file could not be removed.'
                    else:
                        job.message += ' The old partial file could not be removed.'
                    self._save(job)
            self._dispatch()
            return self._mutation_snapshot(current_only, page_view)

    def record_unlocked_copy(self, job_id, filename):
        with self.lock:
            job = self.jobs[job_id]
            job.unlocked_filename = filename
            job.encryption_status = 'unlocked'
            self._save(job)

    def completed_path(self, job_id, *, original=False, prefer_unlocked=False):
        with self.lock:
            job = self.jobs.get(job_id)
            if not job or job.status != 'completed':
                raise ValueError('This download is not complete.')
            if prefer_unlocked and not original and job.unlocked_filename:
                unlocked = Path(job.folder) / job.unlocked_filename
                if unlocked.is_file():
                    return unlocked
            filename = job.original_filename if original else job.filename
            if not filename:
                raise ValueError('An additional original copy is not available.')
            path = self._original_directory(job) / filename if original else Path(job.folder) / filename
            if not path.is_file():
                raise ValueError('The downloaded file has been moved or removed.')
            return path

    def _unlock_saved_attachment(self, job):
        source = Path(job.folder) / job.filename
        if source.suffix.lower() not in SUPPORTED_SUFFIXES or job.encryption_status or job.unlocked_filename:
            return
        try:
            if not is_encrypted_attachment(source):
                return
        except Exception:
            return  # A detection failure does not invalidate a completed download.
        try:
            job.unlocked_filename = create_unlocked_copy(source, publish_file).name
            job.encryption_status = 'unlocked'
        except OpeningPasswordRequired:
            job.encryption_status = 'password_required'
        except Exception:
            job.encryption_status = 'locked'

    def _run(self, job, optimize=False):
        error = None
        try:
            with self.lock:
                downloaded_digest = '' if self._recover_publication(job) else job.downloaded_digest
            staged = bool(downloaded_digest and job.part.is_file() and file_digest(job.part) == downloaded_digest)
            with self.lock:
                if not staged and job.downloaded_digest and job.status in WORKING:
                    job.part.unlink(missing_ok=True)
                    job.downloaded_digest = ''
                    job.received = 0
                    job.total = None
                    job.validator = None
                    if optimize:
                        job.status = 'queued'
                        job.message = 'Restarting because the saved original could not be verified.'
            if optimize and staged:
                self._finish_download(job)
            elif not optimize and job.status == 'downloading':
                if not staged:
                    self._transfer(job)
                with self.lock:
                    if job.status == 'downloading' and job.downloaded_digest and (job.compress or job.convert_to):
                        job.status = 'queued'
                        job.message = 'Waiting to optimize.'
                    elif job.status == 'downloading':
                        self._finish_download(job)
            if job.status == 'completed':
                self._unlock_saved_attachment(job)
        except Exception as exc:
            error = transfer_failure(exc)
        finally:
            with self.lock:
                try:
                    if job.status == 'cancelling':
                        try:
                            self._cancel(job)
                        except OSError:
                            if not job.hidden:
                                self._fail(job, DownloadError('The partial download could not be removed.', FOLDER_ACTION))
                    elif job.status == 'pausing':
                        job.status = 'queued' if job.resume_requested else 'paused'
                        job.resume_requested = False
                        job.message = ''
                    elif job.status in WORKING:
                        self._schedule_failure(job, error or transfer_failure(None))
                    self._save(job)
                finally:
                    self.running.discard(job.id)
                    self.optimizing_workers.discard(job.id)
                    self.worker_finished.notify_all()
                    self._dispatch()

    def _transfer(self, job):
        offset = job.part.stat().st_size if job.part.exists() else 0
        can_resume = bool(offset and job.validator and job.extension)
        if can_resume:
            with self.transport(job.url, {'Range': f'bytes={offset}-', 'If-Range': job.validator[1]}) as (response, final_url):
                size = resumed_size(response.headers, offset, job.validator, job.total) if response.status == 206 else None
                if size is not None:
                    self._stream(job, response, final_url, size, offset)
                    return
                if response.status != 200 and response.status not in (206, 412, 416):
                    self._check_response(response)
                self._restart_notice(job)
                if response.status == 200:
                    self._stream(job, response, final_url, response_size(response.headers), 0)
                    return
        elif offset:
            self._restart_notice(job)
        with self.transport(job.url, {}) as (response, final_url):
            self._check_response(response)
            self._stream(job, response, final_url, response_size(response.headers), 0)

    def _restart_notice(self, job):
        with self.lock:
            if job.status == 'downloading':
                job.message = 'Restarted from the beginning because the file host could not confirm a safe resume.'
                self._save(job)

    @staticmethod
    def _check_response(response):
        if response.status != 200:
            raise http_download_error(response.status, response.headers.get('Retry-After'))

    def _stream(self, job, response, url, size, offset):
        if not job.allow_large_files and ((size is not None and size > FILE_LIMIT) or offset > FILE_LIMIT):
            raise DownloadError('The file exceeds the 50 MB attachment limit.', 'Retry without the size limit or use a smaller file.', size_limit=True)
        if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
            raise DownloadError('The file host used an unsupported transfer encoding.', 'Get a new direct attachment link from the file owner.')
        first = b'' if offset else response.read(64)
        extension = job.extension if offset else file_extension(first, response.headers, url, job.url)
        with self.lock:
            if job.status != 'downloading':
                return
            if not offset:
                # Truncate the old part before persisting the new remote validator.
                with job.part.open('wb'):
                    pass
                job.downloaded_digest = ''
            job.extension = extension
            job.filename = job.stem + extension
            job.total = size
            job.received = offset
            if job.metrics_epoch != self.totals_epoch:
                job.metrics_epoch, job.period_received = self.totals_epoch, 0
            job.validator = resume_validator(response.headers)
            self._save(job)

        with job.part.open('ab') as handle:
            chunk = first or response.read1(CHUNK_SIZE)
            while chunk:
                with self.lock:
                    if job.status != 'downloading':
                        return
                    if not job.allow_large_files and job.received + len(chunk) > FILE_LIMIT:
                        raise DownloadError('The file exceeds the 50 MB attachment limit.', 'Retry without the size limit or use a smaller file.', size_limit=True)
                    handle.write(chunk)
                    job.received += len(chunk)
                    if self.totals_epoch:
                        job.period_received += len(chunk)
                    second = int(time.monotonic())
                    self._prune_transfer_samples(second)
                    self.transfer_samples.setdefault(second, Counter())[job.batch_id] += len(chunk)
                    self._mark_changed()
                if size is not None and job.received == size:
                    break
                chunk = response.read1(CHUNK_SIZE)
            handle.flush()
            os.fsync(handle.fileno())

        if size is not None and job.received != size:
            raise DownloadError('The connection closed before the full attachment arrived.', 'Retry the download to retrieve the remaining data.', temporary=True)
        digest = file_digest(job.part)
        with self.lock:
            if job.status not in ('downloading', 'pausing'):
                return
            job.downloaded_digest = digest
            job.total = job.received
            self._save(job)

    def compression_preview(self, url, mode, cancelled, *, convert_to=None, compress=True, allow_large_files=False):
        parse_link(url)
        deadline = time.monotonic() + 60

        def should_continue():
            return not cancelled() and time.monotonic() < deadline

        with TemporaryDirectory(prefix='intersos-compression-') as directory:
            source = Path(directory) / 'source.part'
            candidate = Path(directory) / 'candidate.part'
            used_saved_original = False
            try:
                kind, received = self._preview_from_link(url, source, should_continue, allow_large_files)
            except DownloadError:
                original = self._preview_from_saved_original(url, source, should_continue, allow_large_files)
                if original is None:
                    raise
                kind, received = original
                used_saved_original = True
            status, message = optimize_attachment(kind, source, candidate, should_continue, mode if compress else 'lossless',
                                                  convert_to=convert_to, compress=compress)
            if status == 'interrupted':
                raise TimeoutError
            saved = candidate.stat().st_size if status in ('optimized', 'converted') else received
            extension = converted_extension(kind, convert_to) if status == 'converted' else kind
            return {'originalBytes': received, 'savedBytes': saved, 'status': status, 'message': message, 'outputExtension': extension,
                    **({'sizeWarning': True} if saved > FILE_LIMIT else {}),
                    **({'source': 'saved-original'} if used_saved_original else {})}

    def _preview_from_link(self, url, source, should_continue, allow_large_files=False):
        limit_error = DownloadError('The attachment exceeds the 50 MB limit for a preview.', 'Choose a smaller sample attachment.')
        with self.transport(url, {}) as (response, final_url):
            self._check_response(response)
            length = response_size(response.headers)
            if not allow_large_files and length is not None and length > FILE_LIMIT:
                raise limit_error
            if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
                raise DownloadError('The link returned an unsupported transfer encoding.', 'Choose another sample attachment.')
            chunk = response.read(64)
            kind = file_extension(chunk, response.headers, final_url, url)
            received = 0
            with source.open('xb') as file:
                while chunk:
                    if not should_continue():
                        raise TimeoutError
                    received += len(chunk)
                    if not allow_large_files and received > FILE_LIMIT:
                        raise limit_error
                    file.write(chunk)
                    chunk = response.read1(CHUNK_SIZE)
            if length is not None and received != length:
                raise DownloadError('The sample attachment did not finish downloading.', 'Try the preview again.')
        return completed_file_extension(source, kind), received

    def _preview_from_saved_original(self, url, source, should_continue, allow_large_files=False):
        with self.lock:
            candidates = [replace(job) for job in reversed(self.jobs.values())
                          if job.url == url and job.status == 'completed' and job.downloaded_digest
                          and job.received > 0 and (allow_large_files or job.received <= FILE_LIMIT)
                          and (job.original_filename or job.compression_status not in ('optimized', 'converted'))]
        for job in candidates:
            if not should_continue():
                raise TimeoutError
            try:
                folder = self._original_directory(job) if job.original_filename else Path(job.folder)
                path = (folder / (job.original_filename or job.filename)).resolve()
                if path.parent != folder.resolve() or not path.is_file() or path.stat().st_size != job.received:
                    continue
                digest = hashlib.sha256()
                size = 0
                with path.open('rb') as original, source.open('wb') as staged:
                    first = original.read(64)
                    headers = http.client.HTTPMessage()
                    if job.extension:
                        headers.add_header('Content-Disposition', 'attachment', filename=f'source{job.extension}')
                    kind = file_extension(first, headers, url)
                    chunk = first
                    while chunk:
                        if not should_continue():
                            raise TimeoutError
                        size += len(chunk)
                        if size > job.received:
                            break
                        digest.update(chunk)
                        staged.write(chunk)
                        chunk = original.read(CHUNK_SIZE)
                if size == job.received and digest.hexdigest() == job.downloaded_digest:
                    return completed_file_extension(source, kind), size
            except TimeoutError:
                raise
            except (OSError, DownloadError):
                continue
        return None

    def _finish_download(self, job):
        extension = completed_file_extension(job.part, job.extension)
        with self.lock:
            if job.status not in WORKING or not job.downloaded_digest:
                return
            job.extension = extension
            job.filename = job.stem + extension
            if not job.compress and not job.convert_to:
                self._complete(job, job.part, job.downloaded_digest)
                return
            job.status = 'optimizing'
            self._save(job)

        def should_continue():
            with self.lock:
                return job.status == 'optimizing'

        candidate = job.optimized_part
        try:
            try:
                candidate.unlink(missing_ok=True)
                outcome, message = optimize_attachment(job.extension, job.part, candidate, should_continue, job.compression_mode,
                                                       convert_to=job.convert_to, compress=job.compress)
                digest = file_digest(candidate) if outcome in ('optimized', 'converted') else job.downloaded_digest
            except OSError:
                outcome, message = 'fallback', 'The optimized file could not be prepared.'
                digest = job.downloaded_digest
            with self.lock:
                if job.status != 'optimizing':
                    return
                if outcome == 'interrupted':
                    outcome, message = 'fallback', 'Optimization was interrupted.'
                job.compression_status = outcome
                job.compression_message = message
                output = converted_extension(job.extension, job.convert_to) if outcome == 'converted' else job.extension
                self._complete(job, candidate if outcome in ('optimized', 'converted') else job.part, digest, output)
        finally:
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass  # A locked temporary file must not undo a successfully saved attachment.

    def _recover_publication(self, job):
        if not job.pending_digest:
            return False
        final = Path(job.folder) / job.filename
        if final.is_file() and file_digest(final) == job.pending_digest:
            self._finish_publication(job)
            return True
        job.pending_digest = ''
        job.original_filename = ''
        return False

    @staticmethod
    def _original_directory(job, *, create=False):
        folder = Path(job.folder)
        if not job.original_in_subfolder:
            return folder
        originals = folder / ORIGINALS_FOLDER
        if create:
            originals.mkdir(exist_ok=True)
        if originals.resolve().parent != folder.resolve():
            raise OSError(errno.EACCES, 'The original files folder must be inside the download destination.', str(originals))
        return originals

    def _finish_publication(self, job):
        if job.original_filename:
            folder = self._original_directory(job, create=True)
            original = folder / job.original_filename
            number = 2
            while True:
                if original.is_file() and file_digest(original) == job.downloaded_digest:
                    break
                try:
                    publish_file(job.part, original)
                    break
                except FileExistsError:
                    tag = '' if job.original_in_subfolder else ' (original)'
                    original = folder / f'{Path(job.filename).stem}{tag} ({number}){job.extension}'
                    number += 1
                    job.original_filename = original.name
                    self._save(job)
        job.part.unlink(missing_ok=True)
        job.pending_digest = ''
        job.status = 'completed'
        job.outcome_epoch = self.totals_epoch
        job.total = job.received

    def _complete(self, job, staged, digest, output_extension=None):
        folder = Path(job.folder)
        number = 1
        optimized_with_original = staged != job.part and job.keep_original
        original_directory = self._original_directory(job, create=True) if optimized_with_original else None
        if job.compress or job.convert_to:
            job.saved_bytes = staged.stat().st_size
        while True:
            suffix = f' ({number})' if number > 1 else ''
            job.filename = job.stem + suffix + (output_extension or job.extension)
            destination = folder / job.filename
            tag = '' if job.original_in_subfolder else ' (original)'
            job.original_filename = f'{job.stem}{suffix}{tag}{job.extension}' if optimized_with_original else ''
            if not destination.exists() and (original_directory is None or not (original_directory / job.original_filename).exists()):
                job.pending_digest = digest
                self._save(job)
                try:
                    publish_file(staged, destination)
                    break
                except FileExistsError:
                    pass
                except OSError:
                    job.pending_digest = ''
                    raise
            number += 1
        self._finish_publication(job)

    def _exit_jobs(self):
        return [job for job in self.jobs.values() if not job.hidden and job.status in WORKING | {'queued', 'cancelling'}]

    def pending_on_exit(self):
        with self.lock:
            return len(self._exit_jobs())

    def cancel_for_exit(self, confirmed, timeout=30):
        with self.worker_finished:
            jobs = self._exit_jobs()
            if jobs and not confirmed:
                raise ValueError('Downloads started while the app was preparing to close. Try closing again.')
            self.exit_pending = True
            self._dispatch()
            try:
                for job in jobs:
                    if job.id in self.running:
                        job.status = 'cancelling'
                    else:
                        self._cancel(job)
                    self._save(job)
                if not self.worker_finished.wait_for(lambda: all(job.id not in self.running for job in jobs), timeout):
                    raise ValueError('Downloads are still cancelling. Wait a moment and try closing again.')
                if any(job.status != 'cancelled' for job in jobs):
                    raise ValueError('Some downloads could not be cancelled. Check the download queue and try again.')
            except Exception:
                self.exit_pending = False
                self._dispatch()
                raise

    def pause_for_exit(self, timeout=30):
        with self.worker_finished:
            self.exit_pending = True
            self._dispatch()
            try:
                for job in self._exit_jobs():
                    if job.status == 'cancelling':
                        continue
                    job.resume_on_reopen = True
                    job.resume_requested = False
                    job.status = 'pausing' if job.id in self.running else 'paused'
                    self._save(job)
                if not self.worker_finished.wait_for(lambda: not self.running, timeout):
                    raise ValueError('Downloads are still saving progress. Wait a moment and try closing again.')
            except Exception:
                self.exit_pending = False
                self._dispatch()
                raise

    def close(self):
        with self.lock:
            self.closed = True
            if self.retry_timer:
                self.retry_timer.cancel()
                self.retry_timer = None
            for job_id in self.running:
                job = self.jobs[job_id]
                if job.status in WORKING:
                    job.status = 'pausing'
                    self._save(job)
        self.executor.shutdown(wait=True)
        self.optimization_executor.shutdown(wait=True)
        self.db.close()
