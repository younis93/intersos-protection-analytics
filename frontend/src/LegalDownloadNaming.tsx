import {ArrowDown, ArrowUp, Plus, X} from 'lucide-react';
import {useRef} from 'react';
import {AppSelect} from './SelectionControls';
import type {FilenamePart, Sheet} from './legalDownloadsApi';

export type NamingPart = FilenamePart & {id: string};

export const automaticParts: NamingPart[] = [
  {id: 'field-caseId', kind: 'field', field: 'caseId'},
  {id: 'field-name', kind: 'field', field: 'name'},
];

export const separatorValues = {dash: ' - ', underscore: '_', space: ' ', none: ''};
export type SeparatorPreset = keyof typeof separatorValues | 'custom';
const separatorOptions: Array<[SeparatorPreset, string]> = [
  ['dash', 'Dash with spaces'],
  ['underscore', 'Underscore (_)'],
  ['space', 'Space'],
  ['none', 'No separator'],
  ['custom', 'Custom'],
];
const attachmentFieldOption = 'attachment-field';

export default function LegalDownloadNaming({
  parts, onPartsChange, manual, columnOptions, headers, disabled, separatorPreset, onSeparatorPresetChange,
  customSeparator, onCustomSeparatorChange, invalidSeparator, attachmentField,
}: {
  parts: NamingPart[]; onPartsChange: (parts: NamingPart[]) => void; manual: boolean;
  columnOptions: Array<[string, string]>; headers: Sheet['headers']; disabled: boolean;
  separatorPreset: SeparatorPreset; onSeparatorPresetChange: (preset: SeparatorPreset) => void;
  customSeparator: string; onCustomSeparatorChange: (value: string) => void; invalidSeparator: boolean;
  attachmentField?: {included: boolean; onChange: (included: boolean) => void};
}) {
  const nextText = useRef(0);
  const focusText = useRef('');
  const full = parts.length >= 1024;
  const filenameOptions: Array<[string, string]> = manual && !full ? [...columnOptions] : [['', 'Choose a part']];
  if (attachmentField && !attachmentField.included) filenameOptions.splice(1, 0, [attachmentFieldOption, 'Attachment field']);

  function movePart(position: number, offset: number) {
    const next = [...parts];
    [next[position], next[position + offset]] = [next[position + offset], next[position]];
    onPartsChange(next);
  }

  return <div className="ld-filename-builder">
    <div className="ld-naming-settings">
      <AppSelect label="Separator" value={separatorPreset} options={separatorOptions} preserveOrder disabled={disabled}
        onChange={value => onSeparatorPresetChange(value as SeparatorPreset)}/>
      {separatorPreset === 'custom' && <label className="ld-naming-input ld-custom-separator">Custom separator
        <input type="text" value={customSeparator} maxLength={100} disabled={disabled}
          aria-invalid={invalidSeparator} aria-describedby={invalidSeparator ? 'ld-invalid-separator' : undefined}
          onChange={event => onCustomSeparatorChange(event.target.value)}/>
      </label>}
    </div>
    {invalidSeparator && <p id="ld-invalid-separator" className="ld-error" role="alert">Use a separator without characters Windows forbids in filenames.</p>}
    <div className="ld-filename-parts-heading">
      <h4>Filename parts</h4>
      {manual && <p className="ld-config-description">You can also edit individual filenames in File preview.</p>}
    </div>
    {(parts.length > 0 || attachmentField?.included) && <ol aria-label="Filename part order">
      {parts.map((part, position) => {
        const label = part.kind === 'field' ? (part.field === 'caseId' ? 'Case ID' : 'Name')
          : part.kind === 'column' ? headers.find(header => header.index === part.column)?.label ?? 'Column ' + (part.column + 1)
          : 'text part ' + (position + 1);
        return <li key={part.id}>
          <div className="ld-filename-column">
            {part.kind === 'text' ? <input type="text" className="ld-filename-text" aria-label={'Text for filename part ' + (position + 1)}
              placeholder="Type text" maxLength={100} value={part.text} disabled={disabled}
              ref={element => {
                if (element && focusText.current === part.id) {
                  focusText.current = '';
                  element.focus();
                }
              }}
              onChange={event => {
                const text = event.target.value;
                onPartsChange(parts.map(item => item.id === part.id ? {...part, text} : item));
              }}
              onKeyDown={event => {
                if (event.key !== 'Enter' || event.nativeEvent.isComposing) return;
                event.preventDefault();
                event.currentTarget.blur();
              }}/> : <bdi className="ld-filename-part-label">{label}</bdi>}
            <div className="ld-actions">
              <button className="soft ld-part-action" type="button" aria-label={'Move ' + label + ' earlier'} title={'Move ' + label + ' earlier'}
                disabled={disabled || position === 0} onClick={() => movePart(position, -1)}><ArrowUp aria-hidden="true"/></button>
              <button className="soft ld-part-action" type="button" aria-label={'Move ' + label + ' later'} title={'Move ' + label + ' later'}
                disabled={disabled || position === parts.length - 1} onClick={() => movePart(position, 1)}><ArrowDown aria-hidden="true"/></button>
              {part.kind !== 'field' && <button className="soft ld-part-action" type="button" aria-label={'Remove ' + label} title={'Remove ' + label}
                disabled={disabled} onClick={() => onPartsChange(parts.filter(item => item.id !== part.id))}><X aria-hidden="true"/></button>}
            </div>
          </div>
        </li>;
      })}
      {attachmentField?.included && <li>
        <div className="ld-filename-column">
          <span className="ld-filename-part-label">Attachment field</span>
          <div className="ld-actions">
            <button className="soft ld-part-action" type="button" aria-label="Remove attachment field from filename"
              title="Remove attachment field from filename" disabled={disabled} onClick={() => attachmentField.onChange(false)}><X aria-hidden="true"/></button>
          </div>
        </div>
      </li>}
    </ol>}
    <div className="ld-naming-add">
      {(manual || filenameOptions.length > 1) && <AppSelect label={manual ? 'Add filename column' : 'Add filename part'} icon={Plus} value="" options={filenameOptions} searchable preserveOrder
        disabled={disabled || filenameOptions.length <= 1} onChange={value => {
          if (value === attachmentFieldOption) attachmentField?.onChange(true);
          else if (value !== '') onPartsChange([...parts, {kind: 'column', column: Number(value), id: 'column-' + value}]);
        }}/>}
      <button className="soft ld-add-text" type="button" disabled={disabled || full} onClick={() => {
        let id = 'text-' + nextText.current++;
        while (parts.some(part => part.id === id)) id = 'text-' + nextText.current++;
        focusText.current = id;
        onPartsChange([...parts, {kind: 'text', text: '', id}]);
      }}><Plus aria-hidden="true"/>Add text</button>
    </div>
  </div>;
}
