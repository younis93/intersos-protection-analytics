import {Archive, Copy, Download, ExternalLink, File as FileIcon, FolderOpen, Gauge, Image, Replace, Upload, X} from 'lucide-react';
import {useEffect, useEffectEvent, useRef, useState} from 'react';
import {AppSelect} from './SelectionControls';
import KoboConfirmDialog from './KoboConfirmDialog';
import {compressLocalFile, compressionModeLabels, formatDownloadSize, inspectLocalCompressionFile, replaceNativeCompressionOriginal, saveNativeCompressionCopy, type ConversionFormat, type LocalCompressionMode, type NativeCompressionOriginal} from './legalDownloadsApi';

const MAX_BYTES = 1024 * 1024 * 1024;
const formats: [string, string][] = [['', 'Automatic'], ['webp', 'WebP'], ['jpeg', 'JPEG'], ['png', 'PNG']];
const conversionOnly = new Set(['.gif', '.tif', '.tiff', '.bmp']);
const targetExtensions = {webp: '.webp', jpeg: '.jpg', png: '.png'};
const normalizeExtension = (extension: string) => extension.replace(/^\.jpeg$/, '.jpg').replace(/^\.heif$/, '.heic');
const presets = [
  {id: 'balanced', detail: 'Reduce file size while keeping more detail.'},
  {id: 'smaller', detail: 'Use lower resolution and image quality.'},
  {id: 'extra_small', detail: 'Use stronger compression for photos and scans.'},
  {id: 'maximum', detail: 'Use the lowest resolution and quality. Fine print may be harder to read.'},
] as const;

type Result = {
  status: 'ready' | 'processing' | 'compressed' | 'converted' | 'replaced' | 'unchanged' | 'unsupported' | 'failed' | 'cancelled';
  message?: string;
  output?: {url?: string; path?: string; name: string; bytes: number};
  replacedBytes?: number;
  savedResultId?: string;
};
type WritableHandle = {
  getFile(): Promise<File>;
  isSameEntry?(other: WritableHandle): Promise<boolean>;
  requestPermission(options: {mode: 'readwrite'}): Promise<PermissionState>;
  createWritable(): Promise<{write(file: Blob): Promise<void>; close(): Promise<void>; abort(): Promise<void>}>;
};
type CompressionHost = Window & {
  showOpenFilePicker?: (options: {multiple: true}) => Promise<WritableHandle[]>;
  showSaveFilePicker?: (options: {suggestedName: string; startIn?: WritableHandle}) => Promise<WritableHandle>;
  pywebview?: {api?: {
    choose_compression_originals?: () => Promise<NativeCompressionOriginal[]>;
    choose_compression_destination?: (ids: string[], target: ConversionFormat | null) => Promise<string | null>;
    open_compression_result?: (id: string, reveal: boolean) => Promise<void>;
    watch_compression_drops?: () => Promise<boolean>;
  }};
};
type Input = {file: File; handle?: WritableHandle} | {file: NativeCompressionOriginal; handle?: never};
type Entry = Input & {id: number; kind: string | null; selected: boolean; result: Result};
type OutputMode = 'copy' | 'replace';
type Destination = 'choose' | 'source';
const host = window as CompressionHost;
const canReplace = () => Boolean(host.pywebview?.api?.choose_compression_originals || host.showOpenFilePicker);
const canChooseNativeDestination = () => Boolean(host.pywebview?.api?.choose_compression_destination);

function blockedReason(entry: Entry, output: OutputMode) {
  const {file, kind, result} = entry;
  if (!file.size) return 'This file is empty.';
  if (file.size > MAX_BYTES) return 'This file exceeds the 1 GB limit.';
  if (!kind) return 'Unsupported file format.';
  if (!(file instanceof File) && file.problem) return file.problem;
  if (result.status === 'unsupported') return result.message || 'This file cannot be compressed.';
  if (output === 'replace') {
    if (conversionOnly.has(kind)) return 'Save a new file to compress this format.';
    if (normalizeExtension(file.name.slice(file.name.lastIndexOf('.')).toLowerCase()) !== normalizeExtension(kind)) {
      return 'Save a new file to correct the filename extension.';
    }
    if (file instanceof window.File && !entry.handle) return 'Choose the original to grant write access.';
  }
  return '';
}

function eligible(entry: Entry, output: OutputMode) {
  return entry.result.status !== 'replaced' && !blockedReason(entry, output);
}

function conversionFor(entry: Entry, target?: ConversionFormat) {
  if (!entry.kind || entry.kind === '.pdf') return undefined;
  return target ?? (conversionOnly.has(entry.kind) ? 'webp' : undefined);
}

function copyName(entry: Entry, extension: string) {
  const dot = entry.file.name.lastIndexOf('.');
  return `${dot > 0 ? entry.file.name.slice(0, dot) : entry.file.name}-compressed${extension}`;
}

async function writeBrowserFile(handle: WritableHandle, blob: Blob, verify?: () => Promise<void>) {
  await verify?.();
  const writable = await handle.createWritable();
  try {
    await verify?.();
    await writable.write(blob);
    await writable.close();
  } catch (error) {
    await writable.abort().catch(() => {});
    throw error;
  }
}

async function writeBrowserReplacement(handle: WritableHandle, original: File, blob: Blob, extension: string) {
  const suffix = original.name.slice(original.name.lastIndexOf('.')).toLowerCase();
  if (normalizeExtension(suffix) !== normalizeExtension(extension)) throw new Error('The file extension does not match the compressed format. Save a new copy instead.');
  async function checkOriginal() {
    const current = await handle.getFile();
    if (current.lastModified !== original.lastModified || current.size !== original.size) {
      throw new Error('The original file changed. Choose it again before replacing it.');
    }
  }
  await writeBrowserFile(handle, blob, checkOriginal);
}
const statusLabels: Record<Result['status'], string> = {
  ready: 'Ready', processing: 'Compressing…', compressed: 'Compressed', converted: 'Converted', unchanged: 'No size reduction',
  replaced: 'Original replaced', unsupported: 'Unsupported', failed: 'Failed', cancelled: 'Cancelled',
};

export default function CompressFiles() {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [mode, setMode] = useState<LocalCompressionMode>('balanced');
  const [target, setTarget] = useState<ConversionFormat>();
  const [running, setRunning] = useState(false);
  const [outputMode, setOutputMode] = useState<OutputMode>('copy');
  const [destination, setDestination] = useState<Destination>('choose');
  const [nativeDestinationAvailable, setNativeDestinationAvailable] = useState(canChooseNativeDestination);
  const [nativeDropAvailable, setNativeDropAvailable] = useState(false);
  const [replacementAvailable, setReplacementAvailable] = useState(canReplace);
  const [confirmFiles, setConfirmFiles] = useState<Entry[]>();
  const [choosing, setChoosing] = useState(false);
  const [pickerError, setPickerError] = useState('');
  const [openError, setOpenError] = useState<{resultId: string; message: string}>();
  const [stopping, setStopping] = useState(false);
  const stopAfterCurrent = useRef(false);
  const [dragging, setDragging] = useState(false);
  const [progress, setProgress] = useState<{done: number; total: number}>();
  const picker = useRef<HTMLInputElement>(null);
  const nextId = useRef(0);
  const active = useRef<AbortController | null>(null);
  const outputs = useRef(new Map<number, string>());

  useEffect(() => {
    const urls = outputs.current;
    let mounted = true;
    const onReady = () => {
      setReplacementAvailable(canReplace());
      setNativeDestinationAvailable(canChooseNativeDestination());
      void host.pywebview?.api?.watch_compression_drops?.().then(available => {
        if (mounted) setNativeDropAvailable(available);
      }).catch(() => {});
    };
    window.addEventListener('pywebviewready', onReady);
    onReady();
    return () => {
      mounted = false;
      window.removeEventListener('pywebviewready', onReady);
      active.current?.abort();
      active.current = null;
      for (const url of urls.values()) URL.revokeObjectURL(url);
      urls.clear();
    };
  }, []);

  async function addFiles(files: Input[]) {
    if (active.current || !files.length) return;
    const added = await Promise.all(files.map(async (input): Promise<Entry> => {
      const {file} = input;
      const kind = file instanceof window.File
        ? file.size > 0 && file.size <= MAX_BYTES ? await inspectLocalCompressionFile(file) : null
        : file.kind;
      const entry: Entry = {...input, id: ++nextId.current, kind, selected: false, result: {status: 'ready'}};
      return {...entry, selected: eligible(entry, outputMode)};
    }));
    setEntries(current => [
      ...current.map(entry => entry.result.status === 'ready' ? entry : {...entry, selected: false}),
      ...added,
    ]);
    setProgress(undefined);
  }

  const receiveNativeDrop = useEffectEvent((event: Event) => {
    if (running || choosing || confirmFiles || active.current) return;
    const {files, missing} = (event as CustomEvent<{files: NativeCompressionOriginal[]; missing: number}>).detail;
    setDragging(false);
    setPickerError(missing ? 'Some dropped items could not be opened. Drop local files or use Choose files.' : '');
    void addFiles(files.map(file => ({file})));
  });

  useEffect(() => {
    const receive = (event: Event) => receiveNativeDrop(event);
    window.addEventListener('compression-native-drop', receive);
    return () => window.removeEventListener('compression-native-drop', receive);
  }, []);

  async function chooseFiles() {
    setPickerError('');
    const native = host.pywebview?.api?.choose_compression_originals;
    if (!native && outputMode === 'copy' && !host.showOpenFilePicker) {
      picker.current?.click();
      return;
    }
    setChoosing(true);
    try {
      if (native) await addFiles((await native()).map(file => ({file})));
      else if (host.showOpenFilePicker) {
        const handles = await host.showOpenFilePicker({multiple: true});
        await addFiles(await Promise.all(handles.map(async handle => ({file: await handle.getFile(), handle}))));
      }
    } catch (error) {
      if (!(error instanceof DOMException && error.name === 'AbortError')) {
        if (outputMode === 'copy' && error instanceof DOMException && error.name === 'SecurityError') picker.current?.click();
        else setPickerError('Could not open or check the selected files. Try choosing them again.');
      }
    } finally {
      setChoosing(false);
    }
  }

  async function addBrowserFiles(files: File[]) {
    setChoosing(true);
    setPickerError('');
    try {
      await addFiles(files.map(file => ({file})));
    } catch {
      setPickerError('Could not check the selected files. Try adding them again.');
    } finally {
      setChoosing(false);
    }
  }

  const selectable = entries.filter(entry => eligible(entry, outputMode));
  const selected = selectable.filter(entry => entry.selected);
  const checkedRows = entries.filter(entry => entry.selected);
  const dropAvailable = nativeDropAvailable || !nativeDestinationAvailable && outputMode === 'copy';
  const completed = entries.filter(entry => entry.result.output);
  const replacements = entries.filter(entry => entry.result.replacedBytes !== undefined);
  const savings = [...completed, ...replacements].reduce((total, entry) =>
    total + entry.file.size - (entry.result.replacedBytes ?? entry.result.output?.bytes ?? entry.file.size), 0);

  function release(id: number) {
    const url = outputs.current.get(id);
    if (url) URL.revokeObjectURL(url);
    outputs.current.delete(id);
  }

  function remove(ids: number[]) {
    for (const id of ids) release(id);
    setEntries(current => current.filter(entry => !ids.includes(entry.id)));
    setProgress(undefined);
  }

  async function openSavedResult(resultId: string, reveal: boolean) {
    const open = host.pywebview?.api?.open_compression_result;
    if (!open) return;
    setOpenError(undefined);
    try {
      await open(resultId, reveal);
    } catch {
      setOpenError({resultId, message: reveal
        ? 'Could not open the save location in File Explorer. Check that the folder is still available.'
        : 'Could not open the file. Check that it is still there and that Windows has an app for this format.'});
    }
  }

  function update(id: number, result: Result) {
    setEntries(current => current.map(entry => entry.id === id ? {
      ...entry, result, selected: result.status === 'processing' && entry.selected,
    } : entry));
  }

  async function run(files: Entry[], nativeLocation?: string, browserLocation?: WritableHandle) {
    if (active.current || !files.length) return;
    const controller = new AbortController();
    active.current = controller;
    stopAfterCurrent.current = false;
    setStopping(false);
    setRunning(true);
    setProgress({done: 0, total: files.length});
    const writePermissions = new Map<number, Promise<boolean>>();
    if (outputMode === 'replace') {
      for (const entry of files) {
        if ('handle' in entry && entry.handle) {
          const permission = entry.handle.requestPermission({mode: 'readwrite'}).then(result => result === 'granted', () => false);
          writePermissions.set(entry.id, permission);
        }
      }
    }
    let done = 0;
    try {
      for (const entry of files) {
        const {id, file, result: previousResult} = entry;
        if (controller.signal.aborted || stopAfterCurrent.current) break;
        update(id, {status: 'processing'});
        try {
          if (!file.size) throw new Error('This file is empty.');
          if (file.size > MAX_BYTES) throw new Error('This file exceeds the 50 MB limit.');
          const permission = writePermissions.get(id);
          if (permission && !await permission) throw new Error('Permission to replace this file was declined.');
          if (controller.signal.aborted) break;
          const format = outputMode === 'copy' ? conversionFor(entry, target) : undefined;
          const result = file instanceof File
            ? await compressLocalFile(file, mode, format, controller.signal)
            : outputMode === 'copy'
              ? await saveNativeCompressionCopy(file.id, mode, format, nativeLocation, controller.signal)
              : await replaceNativeCompressionOriginal(file.id, mode, controller.signal);
          if (controller.signal.aborted) break;
          if (result.status === 'replaced') {
            release(id);
            update(id, {status: 'replaced', replacedBytes: result.bytes, savedResultId: result.resultId});
          } else if ('path' in result) {
            release(id);
            update(id, {status: result.status === 'converted' ? 'converted' : 'compressed',
              output: {path: result.path, name: result.name, bytes: result.bytes}, savedResultId: result.resultId});
          } else if ('blob' in result) {
            if (outputMode === 'replace' && file instanceof File && 'handle' in entry && entry.handle) {
              await writeBrowserReplacement(entry.handle, file, result.blob, result.extension);
              release(id);
              update(id, {status: 'replaced', replacedBytes: result.blob.size});
            } else if (browserLocation) {
              const saved = await browserLocation.getFile();
              const isOriginal = entry.handle && browserLocation.isSameEntry
                ? await browserLocation.isSameEntry(entry.handle)
                : saved.name.toLowerCase() === file.name.toLowerCase();
              if (normalizeExtension(saved.name.slice(saved.name.lastIndexOf('.')).toLowerCase()) !== normalizeExtension(result.extension) ||
                isOriginal) {
                throw new Error(`Choose a new filename ending in ${result.extension}.`);
              }
              await writeBrowserFile(browserLocation, result.blob);
              release(id);
              update(id, {status: result.status === 'converted' ? 'converted' : 'compressed',
                output: {name: saved.name, bytes: result.blob.size}});
            } else {
              release(id);
              const name = copyName(entry, result.extension);
              const url = URL.createObjectURL(result.blob);
              outputs.current.set(id, url);
              update(id, {status: result.status === 'converted' ? 'converted' : 'compressed', output: {url, name, bytes: result.blob.size}});
            }
          } else {
            update(id, {
              status: result.status,
              output: previousResult.output,
              message: result.status === 'unsupported'
                ? ('message' in result && typeof result.message === 'string' && result.message) || 'This file cannot be compressed with the selected settings.'
                : undefined,
            });
          }
        } catch (reason) {
          if (!controller.signal.aborted) {
            update(id, {
              status: 'failed',
              message: reason instanceof Error ? reason.message : 'Unable to compress this file.',
              output: previousResult.output,
            });
          }
        } finally {
          if (active.current === controller && controller.signal.aborted) {
            update(id, previousResult.output ? previousResult : {status: 'cancelled'});
          }
        }
        if (!controller.signal.aborted) setProgress({done: ++done, total: files.length});
      }
    } finally {
      if (active.current === controller) {
        active.current = null;
        setRunning(false);
      }
    }
  }

  async function start(files: Entry[]) {
    if (outputMode === 'replace') {
      setConfirmFiles(files);
      return;
    }
    setChoosing(true);
    setPickerError('');
    try {
      const chooseDestination = host.pywebview?.api?.choose_compression_destination;
      if (chooseDestination && destination === 'choose') {
        const ids = files.flatMap(({file}) => file instanceof File ? [] : [file.id]);
        const location = await chooseDestination(ids, conversionFor(files[0], target) ?? null);
        if (location) await run(files, location);
      } else if (host.showSaveFilePicker && files.length === 1 && files[0].file instanceof File) {
        const entry = files[0];
        const format = conversionFor(entry, target);
        const extension = format ? targetExtensions[format] : entry.kind!;
        const handle = await host.showSaveFilePicker({suggestedName: copyName(entry, extension), startIn: entry.handle});
        await run(files, undefined, handle);
      } else {
        await run(files);
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return;
      if (error instanceof DOMException && error.name === 'SecurityError' && !canChooseNativeDestination()) {
        await run(files);
      } else {
        setPickerError('Could not choose a save location. Try again or select the files again.');
      }
    } finally {
      setChoosing(false);
    }
  }

  function selectOutputMode(next: OutputMode) {
    setOutputMode(next);
    setPickerError('');
    setEntries(current => current.map(entry => ({
      ...entry, selected: eligible(entry, next) && (entry.selected || !eligible(entry, outputMode) && entry.result.status === 'ready'),
    })));
  }

  const retryable = (selected.length ? selected : selectable).filter(({result}) => result.status === 'failed' || result.status === 'cancelled');
  const blocked = entries.filter(entry => blockedReason(entry, outputMode));
  const savedCopies = completed.filter(entry => !entry.result.output?.url).length;
  return <section className="legal-downloads file-compression" aria-label="Compress files">
    <section className="glass ld-panel">
      <header className="ld-panel-heading compression-heading">
        <span className="compression-heading-icon"><Archive aria-hidden="true"/></span>
        <div><h2>Compress files</h2><p>Reduce the size of PDFs and images.</p></div>
      </header>
      <fieldset className="ld-compression-options compression-output-options" disabled={running || choosing}>
        <legend>Save compressed files</legend>
        <div className="ld-compression-presets">
          <label className={outputMode === 'copy' ? 'selected' : ''}>
            <input type="radio" name="compression-output" checked={outputMode === 'copy'} onChange={() => selectOutputMode('copy')}/>
            <Copy aria-hidden="true"/><span><strong>Save as a new file</strong><small>Keep the original and save a compressed copy.</small></span>
          </label>
          <label className={outputMode === 'replace' ? 'selected' : ''}>
            <input type="radio" name="compression-output" checked={outputMode === 'replace'} disabled={!replacementAvailable}
              onChange={() => selectOutputMode('replace')}/>
            <Replace aria-hidden="true"/><span><strong>Replace original</strong><small>{replacementAvailable ?
              'Save over the original in the same format after confirmation.' : 'Available in the Windows app or a browser with file editing support.'}</small></span>
          </label>
        </div>
      </fieldset>
      <div className="compression-file-setup">
        <div className={`ld-upload${dragging ? ' is-dragging' : ''}`}
          onDragOver={event => {
            event.preventDefault();
            if (dropAvailable && !running && !choosing && !confirmFiles && event.dataTransfer.types.includes('Files')) {
              event.dataTransfer.dropEffect = 'copy';
              setDragging(true);
            }
          }}
          onDragLeave={event => {
            if (!(event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget))) setDragging(false);
          }} onDrop={event => {
            event.preventDefault();
            setDragging(false);
            if (running || choosing || confirmFiles || nativeDropAvailable) return;
            if (!dropAvailable) setPickerError('Use Choose files so the app can access the original location.');
            else void addBrowserFiles(Array.from(event.dataTransfer.files));
          }}>
          <input ref={picker} type="file" multiple hidden onChange={event => {
            void addBrowserFiles(Array.from(event.currentTarget.files ?? []));
            event.currentTarget.value = '';
          }}/>
          <button type="button" className="ld-upload-trigger" disabled={running || choosing} onClick={() => void chooseFiles()}>
            <span className="ld-upload-icon"><Upload aria-hidden="true"/></span>
            <span className="ld-upload-copy">
              <strong>{dropAvailable ? 'Choose files or drop them here' : 'Choose files'}</strong>
              <span>PDF, JPEG, PNG, HEIC, HEIF, WebP and AVIF · Up to 1 GB per file</span>
              {outputMode === 'copy' && <span>Single-frame GIF, TIFF and BMP can be converted.</span>}
            </span>
          </button>
        </div>
        {outputMode === 'copy' && <div className="compression-file-settings">
          {nativeDestinationAvailable && <AppSelect label="Save location" icon={FolderOpen} value={destination} preserveOrder disabled={running || choosing}
            options={[[ 'choose', 'Choose when compressing' ], [ 'source', 'Same folder as each original' ]]}
            onChange={value => setDestination(value as Destination)}/>}
          <AppSelect label="Image output" icon={Image} value={target ?? ''} options={formats} preserveOrder disabled={running || choosing}
            onChange={value => setTarget(value ? value as ConversionFormat : undefined)}/>
          {target && <p className="ld-note">Conversion can increase file size. PDFs stay as PDF.{target === 'jpeg' && ' Transparent areas become white.'}</p>}
        </div>}
      </div>
      <fieldset className="ld-compression-options" disabled={running || choosing}>
        <legend>Compression settings</legend>
        <div className="ld-compression-presets" role="group" aria-label="Compression level">
          {presets.map(preset => <label key={preset.id} className={mode === preset.id ? 'selected' : ''}>
            <input type="radio" name="local-compression-level" checked={mode === preset.id} onChange={() => setMode(preset.id)}/>
            <Gauge aria-hidden="true"/><span><strong>{preset.id === 'maximum' ? 'Maximum compression' : compressionModeLabels[preset.id]}</strong><small>{preset.detail}</small></span>
          </label>)}
        </div>
      </fieldset>
      {!entries.length && pickerError && <p className="ld-note" role="alert">{pickerError}</p>}
    </section>
    {entries.length > 0 && <section className="glass ld-panel compression-batch">
      <header className="ld-panel-heading">
        <div><h2>Compression batch</h2><p>{selected.length} selected
          {blocked.length > 0 && ` · ${blocked.length} unavailable`}
          {savedCopies > 0 && ` · ${savedCopies} saved`}
          {completed.length > savedCopies && ` · ${completed.length - savedCopies} ready to save`}
          {replacements.length > 0 && ` · ${replacements.length} replaced`}
          {(completed.length > 0 || replacements.length > 0) && ` · ${formatDownloadSize(Math.abs(savings))} ${savings < 0 ? 'larger overall' : 'saved overall'}`}
        </p></div>
        {progress && <span role="status">{progress.done} of {progress.total} processed</span>}
      </header>
      <div className="ld-toolbar">
        <div>
          <button type="button" className="soft" disabled={running || choosing || !selectable.length} onClick={() => {
            const check = selected.length !== selectable.length;
            setEntries(current => current.map(entry => ({...entry, selected: check && eligible(entry, outputMode)})));
          }}>{selected.length === selectable.length && checkedRows.length ? 'Deselect all' : 'Select all'}</button>
          <button type="button" className="soft" disabled={running || choosing || !checkedRows.length} onClick={() => remove(checkedRows.map(entry => entry.id))}>Remove selected</button>
        </div>
        <div>
          {running ? <button type="button" className="soft" disabled={stopping} onClick={() => {
            if (outputMode === 'copy' && !nativeDestinationAvailable) active.current?.abort();
            else {stopAfterCurrent.current = true; setStopping(true);}
          }}><X aria-hidden="true"/>{outputMode === 'copy' && !nativeDestinationAvailable ? 'Cancel batch' : stopping ? 'Stopping after this file…' : 'Stop after this file'}</button> : <>
            {retryable.length > 0 && <button type="button" className="soft" disabled={choosing} onClick={() => void start(retryable)}>Retry failed or cancelled files</button>}
            <button type="button" className="primary" disabled={choosing || !selected.length} onClick={() => void start(selected)}>
              <Archive aria-hidden="true"/>{selected.length
                ? `${outputMode === 'copy' ? 'Compress' : 'Compress and replace'} ${selected.length} ${selected.length === 1 ? 'file' : 'files'}`
                : 'Compress files'}
            </button>
          </>}
        </div>
      </div>
      {pickerError && <p className="ld-note compression-error" role="alert">{pickerError}</p>}
      <div className="ld-table-wrap" role="region" tabIndex={0} aria-label="Compression results">
        <table className="file-compression-table">
          <thead><tr>{['Select', 'File', 'Original size', 'Change', 'Status', 'Output'].map(label =>
            <th key={label} scope="col" className="no-sort">{label}</th>,
          )}<th scope="col" className="no-sort" aria-label="Remove file"/></tr></thead>
          <tbody>{entries.map(entry => {
            const {id, file, selected: checked, result} = entry;
            const reason = blockedReason(entry, outputMode);
            const rowStatus = reason && result.status === 'ready' ? 'unsupported' : result.status;
            const output = result.output;
            const savedResultId = result.savedResultId;
            const savedName = output?.name ?? file.name;
            const canOpenSavedResult = savedResultId && host.pywebview?.api?.open_compression_result;
            const bytes = result.replacedBytes ?? output?.bytes;
            const percent = bytes !== undefined && file.size ? Math.round((file.size - bytes) * 1000 / file.size) / 10 : 0;
            return <tr key={id} data-unavailable={Boolean(reason)}>
              <td><input type="checkbox" checked={checked && !reason} disabled={running || choosing || !eligible(entry, outputMode)} aria-label={`Select ${file.name}`} onChange={event => {
                const selected = event.target.checked;
                setEntries(current => current.map(entry => entry.id === id ? {...entry, selected} : entry));
              }}/></td>
              <td><div className="compression-file"><FileIcon aria-hidden="true"/><bdi className="compression-filename">{file.name}</bdi></div></td>
              <td>{formatDownloadSize(file.size)}</td>
              <td>{percent ? `${Math.abs(percent)}% ${percent < 0 ? 'larger' : 'smaller'}` : bytes !== undefined || result.status === 'unchanged' ? '0%' : '—'}</td>
              <td><span className="compression-status" data-status={rowStatus}>{statusLabels[rowStatus]}</span>
                {(reason || result.message) && <small className="compression-detail">{reason || result.message}</small>}
              </td>
              <td>{bytes !== undefined ? <div className="compression-copy">
                {output && <bdi className="compression-filename" title={output.path}>{output.name}</bdi>}
                <span className="compression-detail">{formatDownloadSize(bytes)}</span>
                {output?.url && <a className="soft" href={output.url} download={output.name} aria-label={`Save copy of ${file.name}`}><Download aria-hidden="true"/>Save copy</a>}
                {canOpenSavedResult && <div className="compression-result-actions" role="group" aria-label={`Actions for ${savedName}`}>
                  <button type="button" className="soft" onClick={() => void openSavedResult(savedResultId, false)}>
                    <ExternalLink aria-hidden="true"/>Open file
                  </button>
                  <button type="button" className="soft" onClick={() => void openSavedResult(savedResultId, true)}>
                    <FolderOpen aria-hidden="true"/>Show in folder
                  </button>
                </div>}
                {openError && openError.resultId === savedResultId && <small className="compression-detail" role="alert">{openError.message}</small>}
              </div> : '—'}</td>
              <td><button type="button" className="soft compression-remove" disabled={running || choosing}
                aria-label={`Remove ${file.name}`} onClick={() => remove([id])}><X aria-hidden="true"/></button></td>
            </tr>;
          })}</tbody>
        </table>
      </div>
    </section>}
    {confirmFiles && <KoboConfirmDialog title="Replace original files?" variant="danger" confirmLabel="Replace originals"
      onCancel={() => setConfirmFiles(undefined)} onConfirm={() => {setConfirmFiles(undefined); void run(confirmFiles);}}>
      <p>Compression will overwrite {confirmFiles.length === 1 ? confirmFiles[0].file.name : `the ${confirmFiles.length} selected originals`} when it produces a smaller file. This action cannot be undone.</p>
    </KoboConfirmDialog>}
  </section>;
}
