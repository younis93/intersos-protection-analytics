import {Paperclip, Plus} from 'lucide-react';
import {AppSelect} from './SelectionControls';
import type {Sheet} from './legalDownloadsApi';

export type AttachmentColumnChoice = {column: number; label?: string; included: boolean};

export default function LegalAttachmentColumns({
  headers, detectedColumns, choices, includeField, reservedColumns, disabled, onChange, onIncludeFieldChange,
}: {
  headers: Sheet['headers']; detectedColumns: number[]; choices: AttachmentColumnChoice[]; includeField: boolean;
  reservedColumns: number[]; disabled: boolean;
  onChange: (choices: AttachmentColumnChoice[]) => void; onIncludeFieldChange: (include: boolean) => void;
}) {
  const available = headers.filter(({index}) => detectedColumns.includes(index) && !reservedColumns.includes(index) && !choices.some(choice => choice.column === index));
  const selectedCount = choices.filter(choice => choice.included).length;
  const options: Array<[string, string]> = [['', 'Choose a column'], ...available.map(({index, label}): [string, string] =>
    [String(index), label + ' \u00b7 Column ' + (index + 1)])];
  const labels = new Map(headers.map(header => [header.index, header.label]));

  function update(column: number, change: Partial<Pick<AttachmentColumnChoice, 'label' | 'included'>>) {
    onChange(choices.map(choice => choice.column === column ? {...choice, ...change} : choice));
  }

  return <fieldset className="ld-attachment-columns" disabled={disabled}>
    <legend><Paperclip aria-hidden="true"/>Attachment columns</legend>
    {!selectedCount && <p className="ld-note">{detectedColumns.length ? 'Choose at least one column that contains attachment links.' : 'No attachment links were found in this sheet.'}</p>}
    {!!choices.length && <ul className="ld-attachment-column-list">
      {choices.map(choice => {
        const header = labels.get(choice.column) ?? 'Column ' + (choice.column + 1);
        const description = header + ', column ' + (choice.column + 1);
        return <li key={choice.column} className={choice.included ? "is-included" : undefined}>
          <label className="ld-attachment-choice">
            <input type="checkbox" checked={choice.included} aria-label={'Include ' + description}
              disabled={!choice.included && reservedColumns.includes(choice.column)}
              onChange={event => update(choice.column, {included: event.target.checked})}/>
            <span><bdi>{header}</bdi><small>Column {choice.column + 1}</small></span>
          </label>
          {choice.included && includeField && <label className="ld-naming-input">
            Name in filename
            <input type="text" value={choice.label ?? header} maxLength={100} aria-label={'Name in filename for ' + description}
              onChange={event => update(choice.column, {label: event.target.value.slice(0, 100)})}
              onBlur={() => {
                if (choice.label !== undefined && !choice.label.trim()) update(choice.column, {label: undefined});
              }}/>
          </label>}
        </li>;
      })}
    </ul>}
    <div className="ld-attachment-column-actions">
      {available.length > 0 && <AppSelect label="Add attachment column" icon={Plus} value="" options={options} searchable preserveOrder
        disabled={disabled} onChange={value => {
          if (value !== '') onChange([...choices, {column: Number(value), included: true}]);
        }}/>}
      {selectedCount > 0 && <label className="ld-attachment-field-toggle">
        <input type="checkbox" checked={includeField} onChange={event => onIncludeFieldChange(event.target.checked)}/>
        Include attachment field in filename
      </label>}
    </div>
  </fieldset>;
}
