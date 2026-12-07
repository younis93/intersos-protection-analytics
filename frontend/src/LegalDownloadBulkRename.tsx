import {Pencil} from 'lucide-react';
import {useId} from 'react';
import {attachmentPreviewKey, type PreviewRow} from './legalDownloadsApi';
import {AppSelect} from './SelectionControls';

type Operation = 'rename' | 'prefix' | 'replace' | 'sequence';
const renameMethods: [Operation, string][] = [
  ['sequence', 'Number selected files'],
  ['rename', 'Replace filename'],
  ['prefix', 'Add prefix'],
  ['replace', 'Find and replace'],
];

export const initialBulkRename = {operation: 'sequence' as Operation, baseName: '', search: '', replacement: ''};
export type BulkRenameDraft = typeof initialBulkRename;

export function previewBulkRename(rows: PreviewRow[], {operation, baseName, search, replacement}: BulkRenameDraft, cleanStem: (value: string, extension?: string) => string) {
  const changes: {key: string; stem: string; before: string; after: string}[] = [];
  const typedExtension = operation === 'rename' ? rows.find(row =>
    row.extension && baseName.trim().toLowerCase().endsWith(row.extension.toLowerCase()))?.extension : undefined;
  const cleanBase = cleanStem(baseName, typedExtension);
  if (((operation === 'rename' || operation === 'prefix') && !cleanBase) || (operation === 'replace' && !search)) {
    return {changes, invalid: false};
  }
  let invalid = false;
  const digits = Math.max(3, String(rows.length).length);
  rows.forEach((row, index) => {
    const oldStem = row.filenameStem ?? row.filename.slice(0, row.filename.length - (row.extension?.length ?? 0));
    let stem: string;
    if (operation === 'prefix') {
      stem = cleanStem(cleanBase + ' ' + oldStem);
    } else if (operation === 'replace') {
      if (!oldStem.includes(search)) return;
      stem = cleanStem(oldStem.replaceAll(search, () => replacement));
    } else if (operation === 'rename' && rows.length === 1) {
      stem = cleanBase;
    } else {
      const number = String(index + 1).padStart(digits, '0');
      stem = cleanBase ? cleanBase.slice(0, 99 - digits).trimEnd() + '-' + number : number;
    }
    if (!stem) invalid = true;
    if (stem && stem !== oldStem) changes.push({
      key: attachmentPreviewKey(row), stem, before: row.filename, after: stem + (row.extension ?? ''),
    });
  });
  return {changes, invalid};
}

export default function LegalDownloadBulkRename({count, draft, preview, showExamples, filenameFiltered, disabled, notice, onChange, onApply, onClose}: {
  count: number;
  draft: BulkRenameDraft;
  preview: ReturnType<typeof previewBulkRename>;
  showExamples: boolean;
  filenameFiltered: boolean;
  disabled: boolean;
  notice: string;
  onChange: (draft: BulkRenameDraft) => void;
  onApply: () => void;
  onClose: () => void;
}) {
  const title = useId();
  const {operation, baseName, search, replacement} = draft;
  const {changes, invalid} = preview;

  return <section id="ld-bulk-rename" className="ld-bulk-rename-panel" aria-labelledby={title}>
    <header className="ld-bulk-rename-heading">
      <h4 id={title}>Bulk rename settings</h4>
      <p>{count ? `${count.toLocaleString()} selected ${count === 1 ? 'file' : 'files'} across pages` : 'Select files in File preview to rename them.'}</p>
    </header>
    <form onSubmit={event => {
      event.preventDefault();
      if (disabled || invalid || !changes.length) return;
      onApply();
    }}>
      <AppSelect label="Rename method" icon={Pencil} value={operation} options={renameMethods} preserveOrder
        onChange={value => onChange({...draft, operation: value as Operation})}/>
      {operation === 'replace' ? <div className="ld-rename-fields">
        <label className="ld-rename-field">Find text<input placeholder="Text to find" value={search} onChange={event => onChange({...draft, search: event.target.value})} maxLength={100}/></label>
        <label className="ld-rename-field">Replace with<input placeholder="Leave blank to remove the text" value={replacement} onChange={event => onChange({...draft, replacement: event.target.value})} maxLength={100}/></label>
      </div> : <label className="ld-rename-field">{operation === 'rename' ? 'New base name' : operation === 'sequence' ? 'Prefix (optional)' : 'Prefix'}
        <input placeholder="Example: Case" value={baseName} onChange={event => onChange({...draft, baseName: event.target.value})} maxLength={100}/>
      </label>}
      {invalid ? <p className="ld-error" role="alert">This change would leave one or more files without a name.</p>
        : showExamples && changes.length > 0 ? <ul className="ld-rename-examples" aria-label="Filename preview">
          {changes.slice(0, 3).map(({key, before, after}) => <li key={key}>
            <bdi>{before}</bdi><span aria-hidden="true">→</span><bdi>{after}</bdi>
          </li>)}
        </ul> : operation === 'replace' && search && !changes.length ? <p className="ld-note">No filenames would change.</p> : null}
      {operation === 'rename' && count > 1 && <p className="ld-note">Each replacement name gets a sequence number.</p>}
      {filenameFiltered && <p className="ld-note">Renamed files may move out of the current filename filter.</p>}
      <footer className="ld-actions">
        <button className="soft" type="button" onClick={onClose}>Close</button>
        <button className="primary" type="submit" disabled={disabled || invalid || !changes.length}>
          {changes.length ? `Rename ${changes.length.toLocaleString()} ${changes.length === 1 ? 'file' : 'files'}` : 'Rename files'}
        </button>
      </footer>
    </form>
    {notice && <p className="ld-note" role="status">{notice}</p>}
  </section>;
}
