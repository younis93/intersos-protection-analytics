import {API} from './api';

export type Field = 'caseId' | 'name' | 'url';
export type Mapping = Record<Field, number | null>;
export type FilenamePart = {kind: 'field'; field: 'caseId' | 'name'} | {kind: 'column'; column: number} | {kind: 'text'; text: string};
export type FilenamePattern = {parts: FilenamePart[]; separator: string};
export type AttachmentSelection = {columns: Array<{column: number; label: string}>; includeField: boolean};
export type Concurrency = 3 | 4 | 5 | 7 | 10 | 15 | 20;
export type OptimizationConcurrency = 5 | 7 | 10 | 15 | 20;
export type Sheet = {name: string; headers: {index: number; label: string}[]; mapping: Mapping; filenameColumn?: number | null; attachmentColumns?: number[]};
export type ImportedSpreadsheet = {id: string; name: string; displayName?: string; importedAt?: number; fingerprint?: string; origin?: 'workspace'};
export type SpreadsheetDetails = ImportedSpreadsheet & {sheets: Sheet[]};
export type SourceRow = {row: number; caseId: string; name: string; url: string; filenameStem?: string; groupFolder?: string; attachmentColumn?: number; attachmentField?: string; attachmentLabel?: string; fieldScoped?: boolean; nameOverridden?: boolean};
export type PreviewRow = SourceRow & {filename: string; error: string; duplicate?: boolean; websiteFolder?: string; warning?: string; alreadyDownloaded?: boolean; extension?: string; sourceValues?: Record<string, string>};
export const attachmentPreviewKey = (row: SourceRow) => JSON.stringify([row.row, row.attachmentColumn ?? null, row.url]);
export type Status = 'queued' | 'downloading' | 'optimizing' | 'pausing' | 'paused' | 'cancelling' | 'cancelled' | 'failed' | 'completed';
export type CompressionMode = 'lossless' | 'balanced' | 'smaller' | 'extra_small';
export type LocalCompressionMode = Exclude<CompressionMode, 'lossless'> | 'maximum';
export type ConversionFormat = 'webp' | 'jpeg' | 'png';
export type CompressionPreview = {originalBytes: number; savedBytes: number; status: string; message: string; outputExtension?: string; source?: 'saved-original'; sizeWarning?: boolean};
export const measurementKey = (url: string, compress: boolean, mode: CompressionMode, target?: ConversionFormat, allowLargeFiles = false) => JSON.stringify([url, compress ? mode : '', target, allowLargeFiles]);
export const compressionModeLabels: Record<CompressionMode, string> = {lossless: 'Original quality', balanced: 'Balanced', smaller: 'Smaller size', extra_small: 'Extra small'};
export type DownloadItem = Omit<SourceRow, 'url'> & {
  url?: string;
  unlockedFilename?: string;
  encryptionStatus?: 'unlocked' | 'password_required' | 'locked';
  pausedSource?: {kind: 'spreadsheet' | 'workspace'; name: string; sheet: string} | {kind: 'links'; url: string};
  sizeLimitExceeded?: boolean;
  sizeWarning?: boolean;
  id: string; filename: string; folder: string; saveRoot?: string; status: Status; received: number; total: number | null; message: string; nextAction?: string; batchId: string; retryAt?: number; readyToOptimize?: boolean;
  compression?: {status: string; message: string; mode?: CompressionMode; savedBytes: number | null; originalFilename: string; originalFolder?: string} | null;
};
export type QueueFilter = 'all' | 'active' | 'paused' | 'completed' | 'failed' | 'cancelled';
export type ResumableBatch = {id: string; source: string; sheet: string; resumable: number; sourceOrigin?: 'workspace'};
export type QueueSizes = {downloadedBytes: number; completedOriginalBytes: number; finalBytes: number};
export type Queue = {
  revision: string; items: DownloadItem[]; concurrency: Concurrency; optimizationConcurrency: OptimizationConcurrency; paused: boolean;
  batches: ResumableBatch[]; restorableBatch?: ResumableBatch | null; currentBatchId?: string; submittedBatchId?: string; filter: QueueFilter; page: number; matched: number;
  counts: Partial<Record<QueueFilter, number>>; canContinue: boolean; transfers: number; speed: number; sizes: QueueSizes; cleanupWarning?: string;
};
export type QueueTotals = {resetAt: number | null; downloaded: number; original: number; final: number; partial: number; copies: number; completed: number; failed: number; cancelled: number};
export type SpreadsheetDownloadSetup = {mapping: Mapping; manual: boolean; pattern: FilenamePattern; groupBy?: number | null; groupColumns?: number[] | null; attachments?: AttachmentSelection | null};
export type SavedImportSetup = SpreadsheetDownloadSetup & {sourceId: string};
export type DownloadProfile = {
  name: string; headers: Sheet['headers']; setup: SpreadsheetDownloadSetup; folder: string;
  compress: boolean; compressionMode: CompressionMode; keepOriginal: boolean; convertTo?: ConversionFormat | null; allowLargeFiles: boolean;
};
export type SkippedDownload = {row: number; caseId: string; attachmentField: string; filename: string; reason: string};
export type ReportBatch = {id: string; source: string; sheet: string; createdAt: number};
export type PasteSetup = {grouping: 'none' | 'website' | 'custom'; subfolder: string; naming: 'original' | 'sequence'; prefix: string; skipDuplicates: boolean};
export type BatchSource = {source: string; sourceFingerprint?: string; sourceOrigin?: 'workspace'; sheet: string; compress?: boolean; keepOriginal?: boolean; compressionMode?: CompressionMode; convertTo?: ConversionFormat; allowLargeFiles?: boolean; importSetup?: SavedImportSetup; pasteSetup?: PasteSetup; skipped?: SkippedDownload[]};
export type SavedBatchSettings = {
  source: string; sheet: string; sourceId: string | null; sourceFingerprint: string; folder: string | null;
  setup: SavedImportSetup | null; compress?: boolean; compressionMode?: CompressionMode; keepOriginal?: boolean;
  convertTo?: ConversionFormat | null; allowLargeFiles?: boolean; attachmentColumns?: AttachmentSelection['columns'];
  pasteSetup?: PasteSetup; links?: {url: string; stem: string}[]; names?: {row: number; attachmentColumn?: number; url: string; stem: string}[];
};
export type Action = 'pause' | 'resume' | 'retry' | 'cancel' | 'pauseAll' | 'continueAll' | 'retryFailed' | 'resumeBatch' | 'newSession' | 'clear' | 'concurrency' | 'optimizationConcurrency' | 'relocate';
export type ActionOptions = {ids?: string[]; url?: string; concurrency?: Concurrency; optimizationConcurrency?: OptimizationConcurrency; batchId?: string; folder?: string; clearStatus?: 'all' | 'completed' | 'cancelled' | 'failed'; allowLargeFiles?: boolean};

type DesktopDownloads = {
  choose_legal_download_folder?: (current: string) => Promise<string | null>;
  open_legal_download?: (id: string, reveal: boolean, original?: boolean) => Promise<void>;
};

export function desktopDownloads() {
  return (window as Window & {pywebview?: {api?: DesktopDownloads}}).pywebview?.api;
}

export function formatDownloadSize(bytes: number) {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

async function downloadResponse(path = '', init?: RequestInit): Promise<Response> {
  const response = await fetch(`${API}/legal/downloads${path}`, {...init, cache: 'no-store'});
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(typeof data?.detail === 'string' ? data.detail : 'The local download service could not complete the request.');
  }
  return response;
}

async function request<T>(path = '', init?: RequestInit): Promise<T> {
  return (await downloadResponse(path, init)).json();
}

type LocalCompressionResult =
  | {status: 'optimized' | 'converted'; message: string; extension: string; blob: Blob}
  | {status: 'unsupported' | 'unchanged'; message: string};

export async function compressLocalFile(file: File, mode: LocalCompressionMode, target: ConversionFormat | undefined,
  signal: AbortSignal): Promise<LocalCompressionResult> {
  const params = new URLSearchParams({mode});
  if (target) params.set('target', target);
  const response = await downloadResponse(`/compress-local?${params}`, {
    method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: file, signal,
  });
  const status = response.headers.get('X-Compression-Status');
  const message = response.headers.get('X-Compression-Message') ?? '';
  if (response.status === 204) return {status: status === 'skipped' ? 'unsupported' as const : 'unchanged' as const, message};
  const extension = response.headers.get('X-Compression-Extension');
  if (!extension || (status !== 'optimized' && status !== 'converted')) throw new Error('The compressor returned an invalid result.');
  return {status, message, extension, blob: await response.blob()};
}

export type NativeCompressionOriginal = {id: string; name: string; size: number; kind: string | null; problem?: string | null};
export type ReplacementResult = {status: 'replaced'; bytes: number; resultId: string}
  | {status: 'unchanged' | 'unsupported' | 'cancelled'; message?: string};
type SavedCompressionCopy = {status: 'optimized' | 'converted'; bytes: number; name: string; path: string; resultId: string}
  | {status: 'unchanged' | 'unsupported' | 'cancelled'; message?: string};

export async function inspectLocalCompressionFile(file: File) {
  const result = await request<{kind: string | null}>('/compress-local/inspect', {
    method: 'POST', body: file.slice(0, 4096),
  });
  return result.kind;
}

export function saveNativeCompressionCopy(id: string, mode: LocalCompressionMode, target: ConversionFormat | undefined,
  destination: string | undefined, signal: AbortSignal) {
  const params = new URLSearchParams({mode});
  if (target) params.set('target', target);
  if (destination) params.set('destination_id', destination);
  return request<SavedCompressionCopy>(`/compress-local/copy/${encodeURIComponent(id)}?${params}`, {method: 'POST', signal});
}

export function replaceNativeCompressionOriginal(id: string, mode: LocalCompressionMode, signal: AbortSignal) {
  return request<ReplacementResult>(`/compress-local/replace/${encodeURIComponent(id)}?${new URLSearchParams({mode})}`, {method: 'POST', signal});
}

export function exportFailedDownloads(batchId?: string) {
  return exportDownloadWorkbook(batchId ? `/failed.xlsx?${new URLSearchParams({batchId})}` : '/failed.xlsx', 'failed-attachment-downloads.xlsx');
}

export const reportBatches = () => request<ReportBatch[]>('/report-batches');
export const exportBatchReport = (id: string) => exportDownloadWorkbook(`/batches/${encodeURIComponent(id)}/report.xlsx`, 'attachment-batch-report.xlsx');
export const downloadProfiles = (signal: AbortSignal) => request<DownloadProfile[]>('/profiles', {signal});
export const saveDownloadProfile = (profile: DownloadProfile) => send<{name: string}>('/profiles', profile);
export const deleteDownloadProfile = (name: string) => request<{name: string}>(`/profiles?${new URLSearchParams({name})}`, {method: 'DELETE'});

async function exportDownloadWorkbook(path: string, filename: string) {
  const response = await downloadResponse(path);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
}

function send<T>(path: string, body: unknown) {
  return request<T>(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
}

export function inspectDownloads(file: File, signal: AbortSignal) {
  const body = new FormData();
  body.append('file', file);
  return request<SpreadsheetDetails>('/inspect', {method: 'POST', body, signal}).then(source => {
    invalidateImportedSpreadsheets();
    return source;
  });
}

type ImportedSources = {sources: ImportedSpreadsheet[]};
const DOWNLOAD_STARTUP_CACHE_MS = 2000;
let cachedSources: ImportedSources | undefined;
let sourcesFetchedAt = 0;
let sourcesPending: Promise<ImportedSources> | undefined;

export const cachedImportedSpreadsheets = () => cachedSources?.sources;

export function invalidateImportedSpreadsheets() {
  sourcesPending = undefined;
  sourcesFetchedAt = 0;
  cachedSources = undefined;
}

export function importedSpreadsheets() {
  if (sourcesPending) return sourcesPending;
  if (cachedSources && Date.now() - sourcesFetchedAt < DOWNLOAD_STARTUP_CACHE_MS) return Promise.resolve(cachedSources);
  const pending = request<ImportedSources>('/sources').then(result => {
    if (sourcesPending === pending) {
      cachedSources = result;
      sourcesFetchedAt = Date.now();
    }
    return result;
  }).finally(() => {if (sourcesPending === pending) sourcesPending = undefined;});
  sourcesPending = pending;
  return pending;
}
export const selectImportedSpreadsheet = (id: string, signal: AbortSignal) => request<SpreadsheetDetails>(`/sources/${encodeURIComponent(id)}`, {signal});
export const renameImportedSpreadsheet = (id: string, displayName: string) => request<ImportedSpreadsheet>(`/sources/${encodeURIComponent(id)}`, {
  method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({displayName}),
}).then(source => {
  invalidateImportedSpreadsheets();
  return source;
});

export const previewSourceValues = (sourceId: string, sheet: string, column: number, role: 'caseId' | 'url' | null, signal: AbortSignal) =>
  request<{values: Record<number, string>}>('/preview/source-values', {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({sourceId, sheet, column, role}), signal,
  });

export function previewDownloads(sourceId: string, sheet: string, mapping: Mapping, signal: AbortSignal, pattern: FilenamePattern, manual: boolean, groupColumns: number[], attachments?: AttachmentSelection) {
  const body = new FormData();
  body.append('sourceId', sourceId);
  body.append('sheet', sheet);
  body.append('mapping', JSON.stringify(mapping));
  body.append('wholeSheet', 'true');
  body.append('filenamePattern', JSON.stringify(pattern));
  if (manual) body.append('manualFilename', 'true');
  if (groupColumns.length) body.append('groupColumns', JSON.stringify(groupColumns));
  if (attachments) body.append('attachmentSelection', JSON.stringify(attachments));
  return request<{rows: PreviewRow[]}>('/preview', {method: 'POST', body, signal});
}

export const previewCompression = (url: string, mode: CompressionMode, signal: AbortSignal, convertTo?: ConversionFormat, compress = true, allowLargeFiles = false) =>
  request<CompressionPreview>('/compression-preview', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({url, mode, ...(convertTo ? {convertTo} : {}), ...(!compress ? {compress} : {}), ...(allowLargeFiles ? {allowLargeFiles} : {})}), signal});

export const previewPastedLinks = (text: string, signal: AbortSignal) =>
  request<{rows: PreviewRow[]}>('/pasted-links', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text}), signal});

const queueQuery = (page: number, status: QueueFilter, revision = '') =>
  `?${new URLSearchParams({view: 'page', page: String(page), status, ...(revision ? {revision} : {})})}`;

let cachedQueue: Queue | undefined;
let firstQueueRequest: Promise<Queue | {revision: string}> | undefined;
let firstQueueFetchedAt = 0;
export const cachedDownloadQueue = () => cachedQueue;

export function cacheDownloadQueue(queue?: Queue) {
  firstQueueRequest = undefined;
  if (!queue || (queue.filter === 'all' && queue.page === 0)) cachedQueue = queue;
  firstQueueFetchedAt = queue && cachedQueue === queue ? Date.now() : 0;
}

function firstDownloadQueue(revision: string) {
  if (firstQueueRequest) return firstQueueRequest;
  if (cachedQueue && Date.now() - firstQueueFetchedAt < DOWNLOAD_STARTUP_CACHE_MS) return Promise.resolve(cachedQueue);
  const pending = request<Queue | {revision: string}>(queueQuery(0, 'all', revision)).then(result => {
    if (firstQueueRequest === pending) {
      firstQueueFetchedAt = Date.now();
      if ('items' in result) cachedQueue = result;
    }
    return result;
  }).finally(() => {
    if (firstQueueRequest === pending) firstQueueRequest = undefined;
  });
  firstQueueRequest = pending;
  return pending;
}

export function prefetchDownloadWorkspace() {
  void firstDownloadQueue(cachedQueue?.revision ?? '').catch(() => {});
  void importedSpreadsheets().catch(() => {});
}

export const downloadQueue = (page: number, filter: QueueFilter, revision: string, signal: AbortSignal) =>
  page === 0 && filter === 'all' ? firstDownloadQueue(revision) : request<Queue | {revision: string}>(queueQuery(page, filter, revision), {signal});

export async function streamDownloadQueue(page: number, filter: QueueFilter, revision: string, signal: AbortSignal, receive: (queue: Queue) => void) {
  const response = await downloadResponse(`/events${queueQuery(page, filter, revision)}`, {signal});
  if (!response.headers.get('content-type')?.includes('application/x-ndjson') || !response.body) {
    await response.body?.cancel();
    throw new Error('Live queue updates are unavailable.');
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffered = '';
  try {
    while (!signal.aborted) {
      const {value, done} = await reader.read();
      if (done) return;
      const lines = (buffered + value).split('\n');
      buffered = lines.pop() ?? '';
      for (const line of lines) if (line) receive(JSON.parse(line) as Queue);
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export const downloadCaseFiles = (caseId: string, signal: AbortSignal) =>
  request<DownloadItem[]>(`/case-files?${new URLSearchParams({caseId})}`, {signal});

export const savedBatchSettings = (id: string, signal: AbortSignal) =>
  request<SavedBatchSettings>(`/batches/${encodeURIComponent(id)}/settings`, {signal});


export const downloadQueueTotals = (signal: AbortSignal) => request<QueueTotals>('/totals', {signal});
export const resetDownloadQueueTotals = () => request<QueueTotals>('/totals/reset', {method: 'POST'});

export const submitDownloads = (folder: string, concurrency: Concurrency, rows: SourceRow[], batch: BatchSource) =>
  send<Queue>(queueQuery(0, 'all'), {folder, concurrency, rows, ...batch});

export const changeDownloads = (action: Action, options: ActionOptions = {}, page = 0, filter: QueueFilter = 'all') =>
  send<Queue>(`/actions${queueQuery(page, filter)}`, {action, ...options});
