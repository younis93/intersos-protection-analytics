import {ArrowRight} from 'lucide-react';
import {CaseReviewModal} from './LegalCaseModal';
import {ValueTable} from './ValueTable';
import type {LegalMetadata} from './types';

export type AttachmentCaseRow = {row: number; name: string; filename: string; attachmentLabel?: string; detail: string};
export type AttachmentCaseSelection = {id: string; rows: AttachmentCaseRow[]};
export const caseIdentifier = (value: string) => value.trim().replace(/^(\d+)\.0$/, '$1');

export function AttachmentCaseLink({value, onClick}: {value: string; onClick: () => void}) {
  return value ? <button type="button" className="table-action" aria-label={`Open case ${value}`} onClick={onClick}><bdi>{value}</bdi><ArrowRight aria-hidden="true"/></button> : null;
}

export function AttachmentCaseModal({selection, metadata, onClose}: {selection: AttachmentCaseSelection; metadata?: LegalMetadata; onClose: () => void}) {
  const showField = selection.rows.some(item => item.attachmentLabel);
  return <CaseReviewModal caseId={selection.id} metadata={metadata} onClose={onClose} showFallbackWithCase={showField} fallback={
    <section className="glass case-table ld-case-details" aria-label="Attachment records">
      <div className="legal-card-heading"><h3>Attachment records</h3><span>{selection.rows.length.toLocaleString()} {selection.rows.length === 1 ? 'row' : 'rows'}</span></div>
      <ValueTable>
        <thead><tr>{['Case ID', 'Name', ...(showField ? ['Attachment field'] : []), 'Filename', 'Row', 'Details'].map(label => <th key={label} scope="col" className="no-sort">{label}</th>)}</tr></thead>
        <tbody>{selection.rows.map((item, index) => <tr key={`${item.row}:${index}`}><td><bdi>{selection.id}</bdi></td><td><bdi>{item.name}</bdi></td>{showField && <td><bdi>{item.attachmentLabel}</bdi></td>}<td><bdi>{item.filename}</bdi></td><td>{item.row}</td><td>{item.detail}</td></tr>)}</tbody>
      </ValueTable>
    </section>
  }/>;
}
