import {describe, expect, it} from 'vitest';
import {initialBulkRename, previewBulkRename} from './LegalDownloadBulkRename';
import type {PreviewRow} from './legalDownloadsApi';

const file: PreviewRow = {row: 2, url: 'https://example.test/file.pdf', caseId: '001', name: 'Person',
  filename: '001 - Person - Report.pdf', filenameStem: '001 - Person - Report', extension: '.pdf', error: ''};

const cleanStem = (value: string, extension?: string) => extension ? value.trim().slice(0, -extension.length) : value.trim();

describe('bulk rename', () => {
  it('defaults to numbering selected files with no prefix', () => {
    const result = previewBulkRename([file], initialBulkRename, cleanStem);
    expect(result.changes[0]).toMatchObject({stem: '001', after: '001.pdf'});
  });

  it('replaces the complete stem and keeps a single copy of the file extension', () => {
    const result = previewBulkRename([file], {...initialBulkRename, operation: 'rename', baseName: 'Intake.PDF'}, cleanStem);
    expect(result.changes[0]).toMatchObject({stem: 'Intake', after: 'Intake.pdf'});
  });

  it('uses only the replacement and sequence for multiple files and preserves their extensions', () => {
    const photo = {...file, row: 3, filename: 'photo.png', filenameStem: 'photo', extension: '.png'};
    const result = previewBulkRename([file, photo], {...initialBulkRename, operation: 'rename', baseName: 'Intake'}, cleanStem);
    expect(result.changes.map(({after}) => after)).toEqual(['Intake-001.pdf', 'Intake-002.png']);
  });
});
