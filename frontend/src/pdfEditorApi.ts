import {API} from './api';

export type PdfBox = [number, number, number, number];
export type PdfPageInfo = {box: PdfBox; rotation: number};
export type PdfField = {name: string; type: string; value: string; options: string[]; states: string[]; readOnly: boolean};
export type PdfDocument = {
  id: string; name: string; pages: PdfPageInfo[]; encrypted: boolean; signed: boolean;
  fields: PdfField[]; comments: {page: number; text: string}[];
  attachments: string[]; layers: {name: string; visible: boolean}[];
};
export type PageDetails = {text: string; images: string[]};
type TextStyle = {value: string; size: number; color: string};
export type MarkContent =
  | ({kind: 'text'} & TextStyle)
  | ({kind: 'comment'} & TextStyle)
  | {kind: 'image'; source: string; width: number; aspect: number; name: string};
export type Mark = {id: string; x: number; y: number} & MarkContent;
export type DraftPage = {
  id: string; doc: string; index: number; info: PdfPageInfo; turn: number;
  marks: Mark[]; replacements: [string, string][]; images: Record<string, File>;
};
export type ExportOptions = {
  split: number; password: string; compression: 'none' | 'lossless' | 'balanced' | 'smaller' | 'maximum';
  fields: Record<string, Record<string, string>>; layers: Record<string, boolean[]>; attachments: File[];
};

const endpoint = `${API}/pdf-editor`;
export class PdfEditorError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

async function request(path: string, init?: RequestInit) {
  const response = await fetch(endpoint + path, {...init, cache: 'no-store'});
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new PdfEditorError(typeof data?.detail === 'string' ? data.detail : 'The local PDF service could not complete this action.', response.status);
  }
  return response;
}

export async function openPdf(file: File, password = '', signal?: AbortSignal): Promise<PdfDocument> {
  const form = new FormData();
  form.append('pdf', file);
  form.append('password', password);
  const response = await request('/documents', {method: 'POST', body: form, signal});
  return {...await response.json(), name: file.name};
}

export function pdfPreview(page: DraftPage, width: number) {
  return `${endpoint}/documents/${page.doc}/pages/${page.index}/preview?width=${width}`;
}

export async function pdfPageDetails(page: DraftPage, signal: AbortSignal): Promise<PageDetails> {
  if (page.index < 0) return {text: '', images: []};
  return (await request(`/documents/${page.doc}/pages/${page.index}`, {signal})).json();
}

export function closePdf(id: string) {
  return request(`/documents/${id}`, {method: 'DELETE', keepalive: true}).catch(() => {});
}

export async function getPdfAttachment(doc: string, index: number) {
  return (await request(`/documents/${doc}/attachments/${index}`)).blob();
}

export async function savePdfExport(form: FormData) {
  return (await request('/export', {method: 'POST', body: form})).blob();
}

export function pdfDownload(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 30000);
}

export function pdfSize(info: PdfPageInfo, turn = 0) {
  const [left, bottom, right, top] = info.box;
  const sideways = (info.rotation + turn) % 180 !== 0;
  return {width: sideways ? top - bottom : right - left, height: sideways ? right - left : top - bottom};
}

export function originalPoint(x: number, y: number, turn: number): [number, number] {
  if (turn === 90) return [y, 1 - x];
  if (turn === 180) return [1 - x, 1 - y];
  if (turn === 270) return [1 - y, x];
  return [x, y];
}
