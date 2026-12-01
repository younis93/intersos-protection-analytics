import {useEffect, useMemo} from 'react';
import {filterValue, isExcludedValue} from './filterSelection';
import type {PreviewRow, Sheet} from './legalDownloadsApi';
import {SharedFilterDrawer} from './SharedFilterDrawer';

export type DownloadFilters = Record<string, string[]>;
export type SourceColumnState = {values?: Record<number, string>; error?: string};
type FilterField = {key: string; label: string; value: (row: PreviewRow) => string; column?: number};

export const reviewStatusKey = 'preview:review';
export const canQueueDownload = (row: PreviewRow, editableFilename: boolean) => !row.error && (!editableFilename || Boolean(row.filenameStem?.trim()));
export const downloadReviewStatus = (row: PreviewRow, editableFilename: boolean) =>
  !canQueueDownload(row, editableFilename) ? 'Skipped' : row.alreadyDownloaded ? 'Already downloaded' : 'Ready';

export function downloadFilterFields(sheet: Sheet | undefined, direct: boolean, editableFilename: boolean, columns: Record<number, SourceColumnState>): FilterField[] {
  const headers = sheet?.headers.filter(header => header.index >= 0) ?? [];
  const counts = new Map<string, number>();
  headers.forEach(({label}) => {
    const key = label.toLocaleLowerCase();
    counts.set(key, (counts.get(key) ?? 0) + 1);
  });
  return [
    {key: reviewStatusKey, label: 'Review status', value: row => downloadReviewStatus(row, editableFilename)},
    {key: 'preview:filename', label: 'Filename · Preview', value: row => row.filename},
    {key: 'preview:row', label: 'Row · Preview', value: row => String(row.row)},
    ...(direct ? [{key: 'preview:url', label: 'URL · Preview', value: (row: PreviewRow) => row.url}] : [
      {key: 'preview:caseId', label: 'Case ID · Preview', value: (row: PreviewRow) => row.caseId},
      {key: 'preview:name', label: 'Name · Preview', value: (row: PreviewRow) => row.name},
    ]),
    ...headers.map(({index, label}) => ({
      key: `source:${index}`,
      column: index,
      label: (counts.get(label.toLocaleLowerCase()) ?? 0) > 1 ? `${label} · Column ${index + 1}` : label,
      value: (row: PreviewRow) => columns[index]?.values?.[row.row] ?? row.sourceValues?.[String(index)] ?? '',
    })),
  ];
}

export function filterDownloadRows(rows: PreviewRow[], fields: FilterField[], filters: DownloadFilters) {
  const active = fields.filter(field => filters[field.key]?.length).map(field => {
    const included = new Set<string>();
    const excluded = new Set<string>();
    for (const token of filters[field.key]) {
      (isExcludedValue(token) ? excluded : included).add(filterValue(token));
    }
    return {value: field.value, included, excluded};
  });
  if (!active.length) return rows;
  return rows.filter(row => active.every(({value, included, excluded}) => {
    const cell = value(row);
    return (!included.size || included.has(cell)) && !excluded.has(cell);
  }));
}

export function LegalDownloadFilterDrawer({rows, fields, filters, columns, onLoadColumn, onChange, onClose}: {
  rows: PreviewRow[]; fields: FilterField[]; filters: DownloadFilters;
  columns: Record<number, SourceColumnState>; onLoadColumn: (index: number, retry?: boolean) => void;
  onChange: (filters: DownloadFilters) => void; onClose: () => void;
}) {
  const options = useMemo(() => fields.map(field => {
    const column = field.column;
    const state = column === undefined ? undefined : columns[column];
    const pending = column !== undefined && !state?.values;
    return {
      key: field.key, label: field.label, values: pending ? [] : [...new Set(rows.map(field.value))],
      optionsPending: pending,
      onOpen: column === undefined ? undefined : () => onLoadColumn(column),
      note: pending ? state?.error ? <p role="alert">{state.error} <button type="button" className="soft" onClick={() => onLoadColumn(column, true)}>Retry</button></p>
        : <p role="status">Loading column values…</p> : undefined,
    };
  }), [fields, rows, columns, onLoadColumn]);
  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented) onClose();
    };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [onClose]);
  return <SharedFilterDrawer title="Filter attachments" eyebrow="DATA FILTERS" className="ld-filter-drawer" searchAutoFocus
    onClose={onClose} onReset={() => onChange({})}
    fields={options.map(field => ({
      ...field,
      selected: filters[field.key] ?? [], searchValues: true,
      formatCaption: value => value || '(Blank)',
      onChange: values => {
        const next = {...filters};
        if (values.length) next[field.key] = values;
        else delete next[field.key];
        onChange(next);
      },
    }))}/>;
}
