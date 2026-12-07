import {ArrowDown, ArrowUp, FolderOpen, Plus, X} from 'lucide-react';
import {AppSelect} from './SelectionControls';
import type {Sheet} from './legalDownloadsApi';

export default function LegalDownloadFolders({headers, columns, disabled, onChange}: {
  headers: Sheet['headers'];
  columns: number[];
  disabled: boolean;
  onChange: (columns: number[]) => void;
}) {
  const counts = new Map<string, number>();
  for (const {label} of headers) {
    const key = label.toLowerCase();
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  const options: Array<[string, string]> = headers.map(({index, label}) =>
    [String(index), counts.get(label.toLowerCase()) === 1 ? label : label + ' (Column ' + (index + 1) + ')']);
  const unused = options.filter(([value]) => !columns.includes(Number(value)));

  function move(position: number, direction: -1 | 1) {
    const next = [...columns];
    const target = position + direction;
    [next[position], next[target]] = [next[target], next[position]];
    onChange(next);
  }

  if (!options.length && !columns.length) return null;

  return <section className="ld-folder-builder" aria-labelledby="ld-folder-builder-title">
    <header>
      <FolderOpen aria-hidden="true"/>
      <h3 id="ld-folder-builder-title">Group files into folders</h3>
    </header>
    {columns.length ? <ol className="ld-folder-levels" aria-label="Folder levels from outermost to innermost">
      {columns.map((column, position) => {
        const selected = options.find(([value]) => Number(value) === column);
        const label = selected?.[1] ?? 'Column ' + (column + 1);
        return <li key={column}>
          <AppSelect label={position === 0 ? 'Top-level folder' : 'Subfolder level ' + (position + 1)}
            ariaLabel={(position === 0 ? 'Top-level folder, ' : 'Subfolder level ' + (position + 1) + ', ') + label}
            options={selected ? [selected, ...unused] : unused} value={String(column)} searchable preserveOrder disabled={disabled}
            onChange={value => onChange(columns.map((item, index) => index === position ? Number(value) : item))}/>
          <div className="ld-folder-level-actions">
            <button type="button" className="soft" aria-label={'Move ' + label + ' up'} title="Move up"
              disabled={disabled || position === 0} onClick={() => move(position, -1)}><ArrowUp aria-hidden="true"/></button>
            <button type="button" className="soft" aria-label={'Move ' + label + ' down'} title="Move down"
              disabled={disabled || position === columns.length - 1} onClick={() => move(position, 1)}><ArrowDown aria-hidden="true"/></button>
            <button type="button" className="soft" aria-label={'Remove ' + label} title="Remove level"
              disabled={disabled} onClick={() => onChange(columns.filter(item => item !== column))}><X aria-hidden="true"/></button>
          </div>
        </li>;
      })}
    </ol> : <p className="ld-note">Files will go directly into the selected destination.</p>}
    {columns.length < 5 && unused.length > 0 && <div className="ld-folder-add">
      <AppSelect label="Add level" placeholder="Add level" icon={Plus} value="" options={unused} searchable preserveOrder disabled={disabled}
        onChange={value => onChange([...columns, Number(value)])}/>
    </div>}
  </section>;
}
