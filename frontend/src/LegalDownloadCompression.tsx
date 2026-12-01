import {Archive, ArrowRight, Gauge, Image, Paperclip, RotateCw} from 'lucide-react';
import {useEffect, useId, useState} from 'react';
import {AppSelect} from './SelectionControls';
import {attachmentPreviewKey, compressionModeLabels, formatDownloadSize, measurementKey, previewCompression, type CompressionMode, type CompressionPreview, type ConversionFormat, type PreviewRow} from './legalDownloadsApi';

const modes = [
  {id: 'balanced', icon: Gauge, detail: 'Reduce file size while keeping more detail in photos and scans.'},
  {id: 'smaller', icon: Archive, detail: 'Reduce resolution and image quality for smaller files.'},
  {id: 'extra_small', icon: Archive, detail: 'Uses stronger compression. Images and scans may lose fine detail.'},
] as const;
const formats: Array<[string, string]> = [['', 'Keep image format'], ['webp', 'WebP (recommended)'], ['jpeg', 'JPEG'], ['png', 'PNG']];

type CompressionProps = {
  disabled: boolean;
  rows: PreviewRow[];
  sample?: PreviewRow;
  attachmentLabels: ReadonlyMap<number, string>;
  onSampleChange: (sample: PreviewRow) => void;
  enabled: boolean;
  keepOriginal: boolean;
  allowLargeFiles: boolean;
  mode: CompressionMode;
  target?: ConversionFormat;
  measurements: Record<string, CompressionPreview>;
  onEnabled: (enabled: boolean) => void;
  onKeepOriginal: (enabled: boolean) => void;
  onMode: (mode: CompressionMode) => void;
  onTarget: (target?: ConversionFormat) => void;
  onMeasure: (key: string, value: CompressionPreview) => void;
};

export default function LegalDownloadCompression({disabled, rows, sample, attachmentLabels, onSampleChange, enabled, keepOriginal, allowLargeFiles, mode, target, measurements, onEnabled, onKeepOriginal, onMode, onTarget, onMeasure}: CompressionProps) {
  const [retry, setRetry] = useState(0);
  const [failure, setFailure] = useState<{key: string; retry: number; message: string}>();
  const radioName = useId();
  const url = sample?.url;
  const effectiveMode = enabled ? mode : 'lossless';
  const key = url && (enabled || target) ? measurementKey(url, enabled, effectiveMode, target, allowLargeFiles) : '';
  const result = measurements[key];
  const error = failure?.key === key && failure.retry === retry ? failure.message : '';
  const checking = Boolean(key && !result && !error);

  useEffect(() => {
    if (!key || !url || result) return;
    setFailure(undefined);
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const next = await previewCompression(url, effectiveMode, controller.signal, target, enabled, allowLargeFiles);
        if (!controller.signal.aborted) onMeasure(key, next);
      } catch (reason) {
        if (!controller.signal.aborted) setFailure({key, retry, message: (reason as Error).message || 'Unable to measure this attachment.'});
      }
    }, 350);
    return () => {window.clearTimeout(timer); controller.abort();};
  }, [key, url, effectiveMode, enabled, target, allowLargeFiles, retry, result, onMeasure]);

  const savings = result ? result.originalBytes - result.savedBytes : 0;
  const percent = result?.originalBytes ? Math.round(savings * 1000 / result.originalBytes) / 10 : 0;
  const attachmentName = (row: PreviewRow) =>
    (row.attachmentColumn === undefined ? undefined : attachmentLabels.get(row.attachmentColumn)) || row.attachmentField;
  const sampleField = sample && attachmentName(sample);
  const alternative = sample && rows.length > 1 ? rows[(rows.indexOf(sample) + 1) % rows.length] : undefined;

  return <fieldset className="ld-compression-options" disabled={disabled}>
    <legend>Compression and conversion</legend>
    <div className="ld-processing-controls">
      <label className="ld-compression-toggle"><input type="checkbox" checked={enabled} onChange={event => onEnabled(event.target.checked)}/><span><strong>Compress attachments</strong><small>JPEG, PNG, and PDF</small></span></label>
      <AppSelect label="Convert images to" icon={Image} value={target ?? ''} options={formats} preserveOrder onChange={value => onTarget(value ? value as ConversionFormat : undefined)}/>
    </div>
    <p className="ld-note">Conversion applies to images only. PDFs can be compressed and stay PDFs. Word, Excel, archives, and other attachments are saved in their original formats.</p>
    {target === 'jpeg' && <p className="ld-note">JPEG uses lossy encoding. Transparent areas become white.</p>}
    {enabled &&
      <div className="ld-compression-presets" role="group" aria-label="Compression level">
        {modes.map(({id, icon: Icon, detail}) => <label key={id} className={mode === id ? 'selected' : ''}>
          <input name={radioName} type="radio" value={id} checked={mode === id} onChange={() => onMode(id)} aria-label={compressionModeLabels[id]}/>
          <Icon aria-hidden="true"/>
          <span><strong>{compressionModeLabels[id]}</strong><small>{detail}</small></span>
        </label>)}
      </div>}
    {(enabled || target) && <>
      <label className="ld-original-option"><input type="checkbox" checked={keepOriginal} onChange={event => onKeepOriginal(event.target.checked)}/><span>Keep an original copy in Original Files</span></label>
      <section className="ld-compression-preview" aria-label="Compression size preview">
        <div className="ld-panel-heading"><div><h3>Preview file size</h3><p>Measure one selected attachment. Savings vary by file.</p></div></div>
        <div className="ld-compression-preview-controls">
          <AppSelect label="Sample attachment" icon={Paperclip} value={sample ? attachmentPreviewKey(sample) : ''} options={sample ? rows.map(row => [attachmentPreviewKey(row), [attachmentName(row), row.filename, 'Row ' + row.row].filter(Boolean).join(' · ')]) : [['', 'Select an attachment in the file preview']]} onChange={value => {
            const next = rows.find(row => attachmentPreviewKey(row) === value);
            if (next) onSampleChange(next);
          }} disabled={disabled || !sample} searchable={rows.length > 5} preserveOrder/>
          {error && <button className="soft" type="button" onClick={() => setRetry(current => current + 1)}><RotateCw aria-hidden="true"/>Retry preview</button>}
          {error && alternative && <button className="soft" type="button" onClick={() => onSampleChange(alternative)}><ArrowRight aria-hidden="true"/>Try another attachment</button>}
        </div>
        <div aria-live="polite">
          {!sample && <p className="ld-note">Select an attachment to preview its file size.</p>}
          {checking && <p className="ld-note"><span className="button-spinner"/> Measuring the sample…</p>}
          {error && <p className="ld-error" role="alert"><strong>Preview unavailable for row {sample?.row}{sampleField ? ' (' + sampleField + ')' : ''}.</strong> <span>{error}</span></p>}
          {result && <>
            <dl className="ld-compression-metrics">
              <div><dt>Original size</dt><dd>{formatDownloadSize(result.originalBytes)}</dd></div>
              <div><dt>Processed size {result.outputExtension && `(${result.outputExtension})`}</dt><dd>{formatDownloadSize(result.savedBytes)}</dd></div>
              <div className={savings > 0 ? 'ld-metric-saving' : savings < 0 ? 'ld-metric-increase' : undefined}><dt>{savings < 0 ? 'Size increase' : 'Space saved'}</dt><dd>{savings ? `${formatDownloadSize(Math.abs(savings))} (${Math.abs(percent) || '<0.1'}%)` : 'Same size'}</dd></div>
            </dl>
            {result.message && <p className="ld-note">{result.message}</p>}
            {result.sizeWarning && <p className="ld-size-warning">Final file exceeds 50 MB.</p>}
            {result.source === 'saved-original' && <p className="ld-note">Measured from the saved original. The source link is currently unavailable for preview.</p>}
            {enabled && mode === 'balanced' && savings <= 0 && (result.status === 'unchanged' || result.status === 'converted') &&
              <button className="soft ld-try-smaller" type="button" onClick={() => onMode('smaller')}>Try Smaller size</button>}
            {(result.status === 'optimized' || result.status === 'converted') && keepOriginal && <p className="ld-note">Keeping both copies would use {formatDownloadSize(result.originalBytes + result.savedBytes)} for this attachment.</p>}
          </>}
        </div>
      </section>
    </>}
  </fieldset>;
}
