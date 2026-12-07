import {jsPDF} from 'jspdf';
import arabicFont from '../node_modules/@embedpdf/fonts-arabic/fonts/NotoNaskhArabic-Regular.ttf?url';
import {pdfSize, savePdfExport, type DraftPage, type ExportOptions, type PdfPageInfo} from './pdfEditorApi';

function overlayMatrix(info: PdfPageInfo) {
  const [left, bottom, right, top] = info.box;
  switch ((info.rotation + 360) % 360) {
    case 90: return [0, 1, -1, 0, right, bottom];
    case 180: return [-1, 0, 0, -1, right, top];
    case 270: return [0, -1, 1, 0, left, top];
    default: return [1, 0, 0, 1, left, bottom];
  }
}

function commentRect(x: number, y: number, width: number, height: number, matrix: number[]) {
  const [a, b, c, d, e, f] = matrix;
  const point = (px: number, py: number) => [a * px + c * py + e, b * px + d * py + f];
  const start = point(x * width, (1 - y) * height);
  const end = point(x * width + 17, (1 - y) * height - 17);
  return [Math.min(start[0], end[0]), Math.min(start[1], end[1]), Math.max(start[0], end[0]), Math.max(start[1], end[1])];
}

const arabic = /[\u0600-\u08ff\ufb50-\ufeff]/;
let fontPending: Promise<string> | undefined;
function loadFont() {
  return fontPending ??= fetch(arabicFont).then(async response => {
    if (!response.ok) throw new Error('The Arabic font could not be loaded.');
    const bytes = new Uint8Array(await response.arrayBuffer());
    let binary = '';
    for (let offset = 0; offset < bytes.length; offset += 8192) binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
    return btoa(binary);
  }).catch(error => {fontPending = undefined; throw error;});
}

export async function exportPdf(pages: DraftPage[], options: ExportOptions) {
  const form = new FormData();
  const usesArabic = pages.some(page => page.marks.some(mark => mark.kind === 'text' && arabic.test(mark.value)));
  const font = usesArabic ? await loadFont() : undefined;
  let overlay: jsPDF | undefined;
  let count = 0;
  let imageIndex = 0;
  const edits = pages.map(page => {
    const {width, height} = pdfSize(page.info);
    const matrix = overlayMatrix(page.info);
    const paint = page.marks.filter(mark => mark.kind !== 'comment');
    let index: number | undefined;
    if (paint.length) {
      const orientation = width > height ? 'landscape' : 'portrait';
      if (!overlay) {
        overlay = new jsPDF({unit: 'pt', format: [width, height], orientation, compress: true, putOnlyUsedFonts: true});
        if (font) {
          overlay.addFileToVFS('PdfArabic.ttf', font);
          overlay.addFont('PdfArabic.ttf', 'PdfArabic', 'normal');
        }
      } else overlay.addPage([width, height], orientation);
      index = count++;
      for (const mark of paint) {
        const x = mark.x * width;
        const y = mark.y * height;
        if (mark.kind === 'image') {
          const displayWidth = Math.min(mark.width * width, width - x, (height - y) * mark.aspect);
          if (displayWidth > 0) overlay.addImage(mark.source, 'PNG', x, y, displayWidth, displayWidth / mark.aspect);
        } else if (mark.kind === 'text') {
          const rtl = arabic.test(mark.value);
          overlay.setFont(rtl ? 'PdfArabic' : 'helvetica');
          overlay.setFontSize(mark.size);
          overlay.setTextColor(mark.color);
          const logical = 'FEFF' + Array.from({length: mark.value.length}, (_, i) => mark.value.charCodeAt(i).toString(16).padStart(4, '0')).join('');
          const internal = overlay.internal as typeof overlay.internal & {write(value: string): void};
          internal.write(`/Span << /ActualText <${logical}> >> BDC`);
          overlay.text(mark.value, x, y, {baseline: 'top', maxWidth: width - x, isInputVisual: false, isOutputVisual: true, isOutputRtl: false} as Parameters<jsPDF['text']>[3]);
          internal.write('EMC');
        }
      }
    }
    const images = Object.fromEntries(Object.entries(page.images).map(([key, image]) => {
      form.append('images', image);
      return [key, imageIndex++];
    }));
    return {
      doc: page.doc, index: page.index, turn: page.turn, overlay: index, matrix,
      replace_text: page.replacements, images,
      comments: page.marks.filter(mark => mark.kind === 'comment').map(mark => [commentRect(mark.x, mark.y, width, height, matrix), mark.value]),
    };
  });
  options.attachments.forEach(file => form.append('attachments', file));
  form.append('recipe', JSON.stringify({
    pages: edits, split: options.split, passwords: options.password, compression: options.compression, fields: options.fields,
    layers: options.layers, attachments: options.attachments.map(file => file.name),
  }));
  const generated = overlay as jsPDF | undefined;
  if (generated) form.append('overlay', generated.output('blob'), 'edits.pdf');
  return savePdfExport(form);
}
