import {BarChart3, Copy, Download, ExternalLink, File, FileSpreadsheet, FolderOpen, Layers, Link2, ListFilter, Minimize2, Pause, Play, RotateCw, Trash2, X} from 'lucide-react';
import {useCallback, useEffect, useRef, useState} from 'react';
import {AttachmentCaseLink, AttachmentCaseModal, caseIdentifier, type AttachmentCaseSelection} from './LegalDownloadCase';
import LegalDownloadImport from './LegalDownloadImport';
import {Pager} from './TableControls';
import {QueueProgress, QueueTotalsDialog} from './LegalDownloadQueueIndicators';
import KoboConfirmDialog from './KoboConfirmDialog';
import {AppSelect} from './SelectionControls';
import {DownloadQueueSkeleton} from './FileToolsSkeleton';
import {useKoboCopy} from './koboClipboard';
import {cacheDownloadQueue, cachedDownloadQueue, changeDownloads, compressionModeLabels, desktopDownloads, downloadCaseFiles, downloadQueue, exportBatchReport, exportFailedDownloads, reportBatches, formatDownloadSize as sizeLabel, streamDownloadQueue, submitDownloads, type Action, type ActionOptions, type BatchSource, type Concurrency, type DownloadItem, type OptimizationConcurrency, type Queue, type QueueFilter, type ReportBatch, type SourceRow, type Status} from './legalDownloadsApi';
import './legalDownloads.css';
import type {LegalMetadata} from './types';

const statusLabels: Record<Status, string> = {queued: 'Queued', downloading: 'Downloading', optimizing: 'Optimizing', pausing: 'Pausing', paused: 'Paused', cancelling: 'Cancelling', failed: 'Failed', cancelled: 'Cancelled', completed: 'Completed'};
const filters = [
  {id: 'all', label: 'All'}, {id: 'active', label: 'Active'}, {id: 'paused', label: 'Paused'},
  {id: 'completed', label: 'Completed'}, {id: 'failed', label: 'Failed'}, {id: 'cancelled', label: 'Cancelled'},
] satisfies {id: QueueFilter; label: string}[];
const canCancel = (item: DownloadItem) => !['completed', 'cancelled', 'cancelling'].includes(item.status);
const canMove = (item: DownloadItem) => ['queued', 'paused', 'failed'].includes(item.status);
const queuePageSize = 20;
const optimizationConcurrencyOptions: Array<[string, string]> = [5, 7, 10, 15, 20].map(limit => [String(limit), `${limit} files`]);
const concurrencyOptions: Array<[string, string]> = [['3', '3 files'], ['4', '4 files'], ...optimizationConcurrencyOptions];
function DownloadProgress({item}: {item: DownloadItem}) {
  if (item.status === 'completed') {
    const compression = item.compression;
    const final = compression?.savedBytes ?? item.received;
    return <div className="ld-compression-result">
      {compression?.status === 'converted' ? <strong>Converted image</strong> : compression?.mode && <strong>{compressionModeLabels[compression.mode]}</strong>}
      <span>Downloaded {sizeLabel(item.received)}</span>
      <strong>Final size {sizeLabel(final)}</strong>
      {final < item.received && <span>{sizeLabel(item.received - final)} smaller</span>}
      {final > item.received && <span>{sizeLabel(final - item.received)} larger</span>}
      {compression?.originalFilename && <span>{compression.originalFolder ? `Original copy in ${compression.originalFolder}` : 'Original copy kept'}</span>}
    </div>;
  }
  const moving = item.status === 'downloading';
  const total = item.total && item.total > 0 ? item.total : undefined;
  const received = total ? Math.min(item.received, total) : item.received;
  return <div className="ld-progress">
    {(total || moving) && <div className="ld-meter" data-active={moving || undefined}>
      <progress aria-label={`Progress for ${item.filename}`} max={total || 1} value={total ? received : undefined}/>
    </div>}
    <div className="ld-progress-label"><span>{sizeLabel(item.received)}{total ? ` / ${sizeLabel(total)}` : ' received'}</span>
      {total && <strong>{Math.round(received / total * 100)}%</strong>}
    </div>
  </div>;
}

export default function LegalDownloadsPage({workspaceRevision, metadata, standalone = false}: {workspaceRevision?: string; metadata?: LegalMetadata; standalone?: boolean}) {
  const [queue, setQueue] = useState(cachedDownloadQueue);
  const [importBusy, setImportBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [batchReports, setBatchReports] = useState<ReportBatch[]>();
  const [reportBatchId, setReportBatchId] = useState('');
  const [loadingReports, setLoadingReports] = useState(false);
  const [error, setError] = useState('');
  const [connectionError, setConnectionError] = useState('');
  const [filter, setFilter] = useState<QueueFilter>('all');
  const [showTotals, setShowTotals] = useState(false);
  const [queueReset, setQueueReset] = useState<'new' | 'clear'>();
  const [restoreBatch, setRestoreBatch] = useState<Queue['batches'][number]>();
  const [importSession, setImportSession] = useState(0);
  const [choosingFolder, setChoosingFolder] = useState(false);
  const [page, setPage] = useState(0);
  const [queueRefresh, setQueueRefresh] = useState(0);
  const [selected, setSelected] = useState<Map<string, DownloadItem>>(new Map());
  const [replacement, setReplacement] = useState<DownloadItem>();
  const [newLink, setNewLink] = useState('');
  const [caseSelection, setCaseSelection] = useState<AttachmentCaseSelection>();
  const revision = useRef(queue?.revision ?? '');
  const mutation = useRef(0);
  const mutating = useRef(false);
  const replacementInput = useRef<HTMLInputElement>(null);
  const queueHeading = useRef<HTMLHeadingElement>(null);
  const caseRequest = useRef<AbortController | undefined>(undefined);
  const {copy, notification: copyNotification} = useKoboCopy();
  const showQueue = useCallback((moveFocus = true) => {
    if (document.hidden || !document.hasFocus()) return;
    if (moveFocus) queueHeading.current?.focus({preventScroll: true});
    queueHeading.current?.scrollIntoView({block: 'start', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
  }, []);

  function copyUrlButton(filename: string, url: string) {
    return <button type="button" className="soft ld-download-url" aria-label={`Copy URL for ${filename}`} title={url}
      onClick={event => void copy(url, event.currentTarget, 'Attachment URL copied')}>
      <Copy aria-hidden="true"/><bdi dir="ltr">{url}</bdi>
    </button>;
  }

  function update(next: Queue) {
    revision.current = next.revision;
    setQueue(next);
    setSelected(current => {
      if (!current.size) return current;
      const updated = new Map(current);
      for (const item of next.items) {
        if (!updated.has(item.id)) continue;
        if (canCancel(item)) updated.set(item.id, item);
        else updated.delete(item.id);
      }
      return updated;
    });
  }

  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    const generation = mutation.current;
    const active = () => !controller.signal.aborted && !mutating.current && generation === mutation.current;

    function receive(next: Queue) {
      if (!active()) return;
      if (page === 0 && filter === 'all') cacheDownloadQueue(next);
      update(next);
      if (next.filter === filter && next.page < page) setPage(next.page);
      setConnectionError('');
    }

    async function readPage() {
      if (!active()) return;
      try {
        const result = await downloadQueue(page, filter, revision.current, controller.signal);
        if (active()) {
          if ('items' in result) receive(result);
          setConnectionError('');
        }
      } catch (reason) {
        if (active()) setConnectionError((reason as Error).message);
      }
    }

    async function connect() {
      if (!active()) return;
      try {
        await streamDownloadQueue(page, filter, revision.current, controller.signal, receive);
      } catch {
        // Keep the queue usable if the stream is interrupted or the backend is older.
      }
      let attempts = 0;
      async function fallback() {
        if (!active()) return;
        await readPage();
        if (active()) timer = window.setTimeout(++attempts >= 8 ? connect : fallback, 1200);
      }
      if (active()) timer = window.setTimeout(fallback, 1200);
    }
    void readPage().then(() => {if (active()) void connect();});
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [page, filter, queueRefresh]);

  useEffect(() => () => caseRequest.current?.abort(), []);

  useEffect(() => {if (replacement) replacementInput.current?.focus();}, [replacement]);

  async function save(operation: () => Promise<Queue>) {
    if (mutating.current) return false;
    mutating.current = true;
    mutation.current += 1;
    setBusy(true);
    setError('');
    try {
      const next = await operation();
      cacheDownloadQueue(next);
      update(next);
      if (next.cleanupWarning) setError(next.cleanupWarning);
      setConnectionError('');
      return true;
    } catch (reason) {
      setError((reason as Error).message);
      return false;
    } finally {
      mutating.current = false;
      setBusy(false);
      setQueueRefresh(value => value + 1);
    }
  }

  async function run(action: Action, options?: ActionOptions) {
    const resetView = action === 'resumeBatch' || action === 'continueAll' || action === 'newSession';
    const ok = await save(() => resetView ? changeDownloads(action, options) : changeDownloads(action, options, page, filter));
    if (ok && resetView) resetQueueView();
    return ok;
  }

  function resetQueueView() {
    setFilter('all');
    setPage(0);
    setSelected(new Map());
    setReplacement(undefined);
    setNewLink('');
  }

  function queueBatch(folder: string, rows: SourceRow[], batch: BatchSource) {
    return save(async () => {
      const next = await submitDownloads(folder, concurrency, rows, batch);
      resetQueueView();
      setBatchReports(undefined);
      return next;
    });
  }

  async function startNewSession() {
    if (await run('newSession')) {
      setRestoreBatch(undefined);
      if (queueReset === 'new') {
        setImportBusy(false);
        setImportSession(value => value + 1);
      }
      setQueueReset(undefined);
    }
  }

  async function resumeSavedQueue(action: 'resumeBatch' | 'continueAll', batch = queue?.batches[0]) {
    const latest = queue?.restorableBatch ?? queue?.batches[0];
    const ok = await run(action, action === 'resumeBatch' ? {batchId: batch?.id} : undefined);
    if (ok && latest) setRestoreBatch(latest);
    return ok;
  }

  async function changeFolder(downloads: DownloadItem[]) {
    setChoosingFolder(true);
    setError('');
    try {
      const bridge = desktopDownloads();
      if (!bridge?.choose_legal_download_folder) throw new Error('Open the Windows app to choose a download folder.');
      const folder = await bridge.choose_legal_download_folder(downloads[0].saveRoot ?? downloads[0].folder);
      if (folder) await run('relocate', {folder, ids: downloads.map(item => item.id)});
    } catch (reason) {
      setError((reason as Error).message || 'Unable to choose a new save folder.');
    } finally {
      setChoosingFolder(false);
    }
  }

  async function open(item: DownloadItem, reveal: boolean, original = false) {
    setError('');
    try {
      const bridge = desktopDownloads();
      if (!bridge?.open_legal_download) throw new Error();
      if (original) await bridge.open_legal_download(item.id, reveal, true);
      else await bridge.open_legal_download(item.id, reveal);
    } catch {
      setError('Unable to open this file. Check that it is still in the listed folder and use the Windows app.');
    }
  }

  async function openBatchReports() {
    if (batchReports) {
      setBatchReports(undefined);
      return;
    }
    setLoadingReports(true);
    setError('');
    try {
      const batches = await reportBatches();
      setBatchReports(batches);
      setReportBatchId(batches.find(batch => batch.id === queue?.currentBatchId)?.id ?? batches[0]?.id ?? '');
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setLoadingReports(false);
    }
  }

  async function exportReport() {
    if (!reportBatchId) return;
    setExporting(true);
    setError('');
    try {
      await exportBatchReport(reportBatchId);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setExporting(false);
    }
  }

  async function exportFailures() {
    setExporting(true);
    setError('');
    try {
      await exportFailedDownloads();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setExporting(false);
    }
  }

  async function openQueueCase(value: string) {
    const id = caseIdentifier(value);
    caseRequest.current?.abort();
    const request = new AbortController();
    caseRequest.current = request;
    setError('');
    try {
      const items = await downloadCaseFiles(id, request.signal);
      if (!request.signal.aborted) setCaseSelection({id, rows: items.map(item => ({
        row: item.row, name: item.name, filename: item.filename, attachmentLabel: item.attachmentLabel || item.attachmentField, detail: item.message || statusLabels[item.status],
      }))});
    } catch (reason) {
      if (!request.signal.aborted) setError((reason as Error).message);
    }
  }
  const batches = queue?.batches ?? [];
  const counts = queue?.counts ?? {};
  const queueCount = counts.all ?? 0;
  const matchingCount = queue?.filter === filter ? queue.matched : counts[filter] ?? 0;
  const currentPage = Math.min(page, Math.max(0, Math.ceil(matchingCount / queuePageSize) - 1));
  const pageReady = queue?.filter === filter && queue.page === currentPage;
  const visible = pageReady ? queue.items : [];
  const selectedIds = [...selected.keys()];
  const selectedMovable = [...selected.values()].filter(canMove);
  const concurrency = queue?.concurrency ?? 10;
  const optimizationConcurrency = queue?.optimizationConcurrency ?? 10;
  const loading = !pageReady && !connectionError;
  const canPauseQueue = !queue?.paused && Boolean(counts.active);
  const canContinueQueue = queue?.canContinue;
  const hasQueueActions = canPauseQueue || canContinueQueue || queueCount || selectedIds.length;
  const emptyTitle = loading ? 'Loading download queue…' : queueCount ? 'No downloads match this status.' : 'No downloads in the queue.';

  return <section className="legal-downloads" aria-label="Download Attachments">
    <LegalDownloadImport key={importSession} batches={batches} restoreBatch={restoreBatch} onResumeBatch={id => resumeSavedQueue('resumeBatch', batches.find(batch => batch.id === id))}
      onStartNewSession={() => {setError(''); setQueueReset('new');}}
      standalone={standalone} disabled={busy} busy={importBusy} setBusy={setImportBusy} onQueue={queueBatch} workspaceRevision={workspaceRevision} onCase={setCaseSelection} queueCount={queueCount} onShowQueue={showQueue} onShowPaused={() => {
      setFilter('paused');
      setPage(0);
      showQueue();
    }}/>
    <section className="glass ld-panel ld-queue-panel" aria-labelledby="ld-queue-title">
      <header className="ld-panel-heading">
        <div><h2 id="ld-queue-title" ref={queueHeading} tabIndex={-1}>Download queue</h2>{queue?.paused && <p className="ld-queue-paused"><Pause aria-hidden="true"/>Queue paused</p>}</div>
        <div className="ld-queue-settings">
          <div className="ld-concurrency"><AppSelect label="Simultaneous downloads" icon={Layers} value={String(concurrency)} options={concurrencyOptions} preserveOrder disabled={busy || !queue} onChange={value => {
            const next = Number(value) as Concurrency;
            if (next !== concurrency) void run('concurrency', {concurrency: next});
          }}/></div>
          <div className="ld-concurrency"><AppSelect label="Simultaneous optimizations" icon={Minimize2} value={String(optimizationConcurrency)} options={optimizationConcurrencyOptions} preserveOrder disabled={busy || !queue} onChange={value => {
            const next = Number(value) as OptimizationConcurrency;
            if (next !== optimizationConcurrency) void run('optimizationConcurrency', {optimizationConcurrency: next});
          }}/></div>
          <button className="soft ld-totals-trigger" type="button" disabled={!queue} aria-haspopup="dialog" onClick={() => setShowTotals(true)}><BarChart3 aria-hidden="true"/>Queue totals</button>
        </div>
      </header>
      {((!queueReset && error) || connectionError) && <p className="ld-error" role="alert">{(!queueReset && error) || connectionError}</p>}
      {queue && <QueueProgress count={queueCount} completed={counts.completed ?? 0} sizes={queue.sizes} speed={queue.speed} transfers={queue.transfers} revision={queue.revision} connected={!connectionError}/>}
      {showTotals && <QueueTotalsDialog onClose={() => setShowTotals(false)}/>}
      <div className="ld-actions">
        <button type="button" className="soft" aria-expanded={Boolean(batchReports)} disabled={loadingReports}
          onClick={() => void openBatchReports()}><FileSpreadsheet aria-hidden="true"/>{loadingReports ? 'Loading batches' : 'Batch completion report'}</button>
        {batchReports && (batchReports.length ? <>
          <AppSelect label="Batch" value={reportBatchId} options={batchReports.map(batch => [batch.id,
            [batch.source, batch.sheet, batch.createdAt ? new Date(batch.createdAt).toLocaleString() : ''].filter(Boolean).join(' / ')])}
            searchable preserveOrder disabled={exporting} onChange={setReportBatchId}/>
          <button className="soft" type="button" disabled={exporting || !reportBatchId} onClick={() => void exportReport()}>
            {exporting ? 'Exporting' : 'Export report to Excel'}
          </button>
        </> : <span className="ld-note" role="status">No batches to report yet.</span>)}
      </div>
      {!!queueCount && <>
      <div className="ld-filters" role="group" aria-label="Filter downloads by status">
        {filters.map(({id, label}) => <button key={id} type="button" className="soft" aria-pressed={filter === id} onClick={() => {setFilter(id); setPage(0);}}>{label}<span>{(counts[id] ?? 0).toLocaleString()}</span></button>)}
      </div>
      {!!hasQueueActions && <div className="ld-actions ld-queue-actions" role="group" aria-label="Queue actions">
        {canPauseQueue && <button type="button" className="soft" disabled={busy} onClick={() => void run('pauseAll')}><Pause aria-hidden="true"/>Pause all</button>}
        {canContinueQueue && <button type="button" className="soft ld-continue-queue" disabled={busy} onClick={() => void resumeSavedQueue('continueAll')}><Play aria-hidden="true"/>Continue queue</button>}
        {!!counts.failed && <button type="button" className="soft ld-retry-failed" disabled={busy} onClick={() => void run('retryFailed')}><RotateCw aria-hidden="true"/>Retry failed</button>}
        {!!counts.failed && <button type="button" className="soft ld-export-failed" disabled={exporting} onClick={() => void exportFailures()}><FileSpreadsheet aria-hidden="true"/>{exporting ? 'Exporting…' : 'Export failed to Excel'}</button>}
        {!!selectedMovable.length && <button type="button" className="soft" disabled={busy || choosingFolder} onClick={() => void changeFolder(selectedMovable)}><FolderOpen aria-hidden="true"/>Change folder for selected ({selectedMovable.length})</button>}
        {!!selectedIds.length && <button type="button" className="soft" disabled={busy} onClick={() => void run('cancel', {ids: selectedIds}).then(ok => {if (ok) setSelected(new Map());})}><X aria-hidden="true"/>Cancel selected ({selectedIds.length})</button>}
        {queueCount > 0 && <div className="ld-clear-actions" role="group" aria-label="Clear downloads">
          <button type="button" className="soft ld-clear-finished" disabled={busy || !counts.completed} onClick={() => void run('clear', {clearStatus: 'completed'})}><Trash2 aria-hidden="true"/>Clear finished</button>
          <button type="button" className="soft ld-clear-all" disabled={busy} title="Clear every download in this session" onClick={() => {
            setError(''); setQueueReset('clear');
          }}><Trash2 aria-hidden="true"/>Clear all</button>
        </div>}
      </div>}
      </>}
      {replacement && <form className="ld-replacement" onSubmit={event => {
        event.preventDefault();
        void run('retry', {ids: [replacement.id], url: newLink.trim()}).then(ok => {if (ok) {setReplacement(undefined); setNewLink('');}});
      }}>
        <label>New link for <bdi>{replacement.filename}</bdi><input ref={replacementInput} type="url" required value={newLink} onChange={event => setNewLink(event.target.value)}/></label>
        <button className="primary" type="submit" disabled={busy}>Replace link and retry</button>
        <button className="soft" type="button" onClick={() => {setReplacement(undefined); setNewLink('');}}>Close</button>
      </form>}
      {matchingCount > queuePageSize && <div className="ld-queue-pager"><Pager page={currentPage + 1} total={matchingCount} pageSize={queuePageSize} onChange={next => setPage(next - 1)} iconOnly/></div>}
      {visible.length ? (
        <div className="table-wrap ld-table-wrap" tabIndex={0} aria-label="Download queue results">
          <table className="ld-queue-table" role="table"><thead role="rowgroup"><tr role="row">{['Select', 'File', 'Status', 'Progress', 'Actions'].map(label => <th key={label} scope="col" role="columnheader" className="no-sort">{label}</th>)}</tr></thead>
            <tbody role="rowgroup">{visible.map(item => <tr key={item.id} role="row">
              <td role="cell" className="ld-queue-select"><input type="checkbox" aria-label={`Select ${item.filename}`} disabled={busy || !canCancel(item)} checked={canCancel(item) && selected.has(item.id)} onChange={event => {
                const checked = event.target.checked;
                setSelected(current => {const next = new Map(current); if (checked) next.set(item.id, item); else next.delete(item.id); return next;});
              }}/></td>
              <td role="cell" className="ld-queue-file"><div className="ld-file">
                <div className="ld-file-title"><File aria-hidden="true"/><strong><bdi>{item.filename}</bdi></strong></div>
                <span className="ld-file-context">{standalone ? item.caseId && <bdi>{caseIdentifier(item.caseId)}</bdi> : <AttachmentCaseLink value={caseIdentifier(item.caseId)} onClick={() => openQueueCase(item.caseId)}/>}{item.name && <bdi>{item.name}</bdi>}<span>Row {item.row}</span>{(item.attachmentLabel || item.attachmentField) && <bdi>{item.attachmentLabel || item.attachmentField}</bdi>}</span>
                <bdi className="ld-file-folder" title={item.folder}>{item.folder}</bdi>
                {item.status === 'paused' && <div className="ld-file-source">
                  {item.pausedSource?.kind === 'links' ? <><span><strong>Source</strong> Pasted URL</span>{copyUrlButton(item.filename, item.pausedSource.url)}</>
                    : item.pausedSource ? <span><strong>{item.pausedSource.kind === 'workspace' ? 'Data source' : 'Source'}</strong> <bdi>{item.pausedSource.name}</bdi>{item.pausedSource.sheet && <> · Sheet <bdi>{item.pausedSource.sheet}</bdi></>}</span>
                    : <span>Source unavailable</span>}
                </div>}
                {item.status === 'failed' && item.url && copyUrlButton(item.filename, item.url)}
              </div></td>
              <td role="cell" className="ld-queue-status"><span className={`ld-status ld-status-${item.readyToOptimize ? 'optimizing' : item.status}`}>{item.readyToOptimize ? 'Ready to optimize' : item.status === 'queued' && item.retryAt ? 'Retry scheduled' : statusLabels[item.status]}</span>
                {item.unlockedFilename && <p className="ld-item-message" title={item.unlockedFilename}><strong>Encrypted file unlocked</strong></p>}
                {item.encryptionStatus === 'password_required' && <p className="ld-item-message"><strong>Encrypted · Password required</strong></p>}
                {item.encryptionStatus === 'locked' && <p className="ld-item-message"><strong>Encrypted · Unlock unavailable</strong></p>}
                {item.message && !(item.readyToOptimize && item.message === 'Waiting to optimize.') && <p className={`ld-item-message${item.status === 'failed' ? ' ld-failure-reason' : ''}`}>{item.message}</p>}
                {item.status === 'completed' && item.compression?.message && <p className="ld-item-message">{item.compression.message}{item.compression.status === 'fallback' && ' Original saved.'}</p>}
                {item.sizeWarning && <p className="ld-size-warning">{item.compression?.status === 'optimized' || item.compression?.status === 'converted' ? 'Optimized file still exceeds 50 MB.' : 'Saved file exceeds 50 MB.'}</p>}
                {item.status === 'failed' && item.nextAction && <p className="ld-item-message"><strong>What to try</strong> {item.nextAction}</p>}
              </td>
              <td role="cell" className="ld-queue-progress"><DownloadProgress item={item}/></td>
              <td role="cell" className="ld-queue-row-actions"><div className="ld-actions ld-row-actions">
                {(item.status === 'queued' || item.status === 'downloading' || item.status === 'optimizing') && <button type="button" className="soft" disabled={busy} onClick={() => void run('pause', {ids: [item.id]})}><Pause aria-hidden="true"/>Pause</button>}
                {item.status === 'paused' && <button type="button" className="soft" disabled={busy || queue?.paused} onClick={() => void run('resume', {ids: [item.id]})}><Play aria-hidden="true"/>Resume</button>}
                {item.status === 'failed' && <><button type="button" className="soft" disabled={busy} onClick={() => void run('retry', {ids: [item.id]})}><RotateCw aria-hidden="true"/>Retry</button>
                  {item.url && /^https?:\/\//i.test(item.url) && <button type="button" className="soft" onClick={() => window.open(item.url, '_blank', 'noopener,noreferrer')}><ExternalLink aria-hidden="true"/>Open link</button>}
                  {(item.sizeLimitExceeded || item.message === 'The file exceeds the 50 MB attachment limit.') && <button type="button" className="soft" disabled={busy} onClick={() => void run('retry', {ids: [item.id], allowLargeFiles: true})}><Download aria-hidden="true"/>Retry without size limit</button>}
                  <button type="button" className="soft" disabled={busy} onClick={() => {setReplacement(item); setNewLink('');}}><Link2 aria-hidden="true"/>Replace link</button></>}
                {canMove(item) && <button type="button" className="soft" disabled={busy || choosingFolder} onClick={() => void changeFolder([item])}><FolderOpen aria-hidden="true"/>Change folder</button>}
                {canCancel(item) && <button type="button" className="soft" disabled={busy} onClick={() => void run('cancel', {ids: [item.id]})}><X aria-hidden="true"/>Cancel</button>}
                {item.status === 'completed' && <><button type="button" className="soft" onClick={() => void open(item, false)}><ExternalLink aria-hidden="true"/>Open file</button>
                  {item.compression?.originalFilename && <button type="button" className="soft" onClick={() => void open(item, false, true)}><ExternalLink aria-hidden="true"/>Open original</button>}
                  <button type="button" className="soft" onClick={() => void open(item, true)}><FolderOpen aria-hidden="true"/>Show in folder</button></>}
              </div></td>
            </tr>)}</tbody>
          </table>
        </div>
      ) : loading && !standalone && !importBusy ? <DownloadQueueSkeleton/> : !(loading && importBusy) && <div className="ld-empty">
        <span className="ld-empty-icon">{loading ? <span className="button-spinner"/> : queueCount ? <ListFilter aria-hidden="true"/> : <Download aria-hidden="true"/>}</span>
        <strong role="status">{emptyTitle}</strong>
        {queueCount > 0 && filter !== 'all' && !loading && <button type="button" className="soft" onClick={() => {setFilter('all'); setPage(0);}}>Show all downloads</button>}
      </div>}
    </section>
    {queueReset && <KoboConfirmDialog title={queueReset === 'clear' ? 'Clear the entire download queue?' : 'Start a new download session?'} variant="danger"
      confirmLabel={queueReset === 'clear' ? 'Clear all' : 'Start new session'} busy={busy} error={error} onCancel={() => setQueueReset(undefined)} onConfirm={() => void startNewSession()}>
      <p>This clears the current queue, cancels unfinished downloads, and removes their partial files. Saved files, imported spreadsheets, and Queue totals history are kept.</p>
      {queueReset === 'clear' && <p>Your current import stays open.</p>}
    </KoboConfirmDialog>}
    {copyNotification}
    {!standalone && caseSelection && <AttachmentCaseModal key={caseSelection.id} selection={caseSelection} metadata={metadata} onClose={() => setCaseSelection(undefined)}/>}
  </section>;
}
