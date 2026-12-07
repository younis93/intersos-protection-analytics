import {ArrowDown, ArrowUp, ChevronLeft, ChevronRight, Download, FilePenLine, FilePlus2, FolderOpen, Grid2X2, MessageSquare, Minus, Plus, Redo2, RotateCw, ScanLine, Trash2, Undo2, X} from 'lucide-react';
import {useEffect, useRef, useState, type MouseEvent} from 'react';
import KoboConfirmDialog from './KoboConfirmDialog';
import PdfInspector, {type Placement} from './PdfInspector';
import {closePdf, openPdf, originalPoint, pdfDownload, PdfEditorError, pdfPageDetails, pdfPreview, pdfSize, type DraftPage, type ExportOptions, type Mark, type PageDetails, type PdfDocument} from './pdfEditorApi';
import './pdfEditor.css';

const blank = (): DraftPage => ({
  id: crypto.randomUUID(), doc: '', index: -1, info: {box: [0, 0, 595.28, 841.89], rotation: 0}, turn: 0, marks: [], replacements: [], images: {},
});
type History = {past: DraftPage[][]; pages: DraftPage[]; future: DraftPage[][]};
const initial: History = {past: [], pages: [], future: []};
const message = (error: unknown) => error instanceof Error ? error.message : String(error);
export type Translate = (english: string, arabic: string) => string;

function Thumbnail({page}: {page: DraftPage}) {
  const original = pdfSize(page.info), turned = pdfSize(page.info, page.turn);
  return <span className="pdf-thumbnail" style={{aspectRatio: turned.width / turned.height}}>
    {page.index >= 0 && <img src={pdfPreview(page, 180)} alt="" loading="lazy" draggable={false}
      style={{width: 100 * original.width / turned.width + '%', height: 100 * original.height / turned.height + '%',
        transform: `translate(-50%, -50%) rotate(${page.turn}deg)`}}/>}
  </span>;
}

export default function PdfEditor() {
  const [lang, setLang] = useState(() => localStorage.getItem('pdf-editor-language') === 'ar' ? 'ar' : 'en');
  const t: Translate = (en, ar) => lang === 'ar' ? ar : en;
  const [documents, setDocuments] = useState<PdfDocument[]>([]);
  const sessions = useRef(new Map<string, string>());
  const [history, setHistory] = useState(initial);
  const {pages} = history;
  const [activeId, setActiveId] = useState('');
  const index = Math.max(0, pages.findIndex(page => page.id === activeId));
  const active = pages[index];
  const doc = documents.find(item => item.id === active?.doc);
  const [organize, setOrganize] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [zoom, setZoom] = useState(100);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [exported, setExported] = useState(false);
  const [passwordRequest, setPasswordRequest] = useState<File[]>();
  const [password, setPassword] = useState('');
  const [dialogError, setDialogError] = useState('');
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [exportMode, setExportMode] = useState<'all' | 'selection' | 'split'>();
  const [split, setSplit] = useState(1);
  const [protection, setProtection] = useState('');
  const [compression, setCompression] = useState<ExportOptions['compression']>('none');
  const [fields, setFields] = useState<ExportOptions['fields']>({});
  const [layers, setLayers] = useState<ExportOptions['layers']>({});
  const [attachments, setAttachments] = useState<File[]>([]);
  const [details, setDetails] = useState<PageDetails>();
  const [placement, setPlacement] = useState<Placement & {id?: string}>();
  const [markId, setMarkId] = useState('');
  const [preview, setPreview] = useState('');
  const previewRef = useRef('');
  const picker = useRef<HTMLInputElement>(null);
  const replaceOnOpen = useRef(false);
  const dragPage = useRef('');
  const anchor = useRef('');
  const alive = useRef(true);

  function clearPreview() {
    if (previewRef.current) void closePdf(previewRef.current);
    previewRef.current = '';
    setPreview('');
  }

  useEffect(() => {
    alive.current = true;
    const opened = sessions.current;
    return () => {
      alive.current = false;
      for (const token of opened.keys()) void closePdf(token);
      opened.clear();
      if (previewRef.current) void closePdf(previewRef.current);
    };
  }, []);

  useEffect(() => {
    setDetails(undefined);
    setMarkId('');
    setPlacement(undefined);
    clearPreview();
    if (!active) return;
    const abort = new AbortController();
    void pdfPageDetails(active, abort.signal).then(setDetails, reason => {
      if (!abort.signal.aborted) setError(message(reason));
    });
    return () => abort.abort();
  }, [active?.id]);

  function edit(make: (current: DraftPage[]) => DraftPage[]) {
    clearPreview();
    setHistory(state => ({past: [...state.past.slice(-39), state.pages], pages: make(state.pages), future: []}));
  }
  function updatePage(make: (page: DraftPage) => DraftPage) {
    if (active) edit(list => list.map(page => page.id === active.id ? make(page) : page));
  }
  function undo(redo = false) {
    clearPreview();
    setHistory(state => {
      const next = redo ? state.future[0] : state.past.at(-1);
      if (!next) return state;
      return redo ? {past: [...state.past, state.pages], pages: next, future: state.future.slice(1)} :
        {past: state.past.slice(0, -1), pages: next, future: [state.pages, ...state.future]};
    });
  }
  function clearWorkspace() {
    for (const token of sessions.current.keys()) void closePdf(token);
    sessions.current.clear();
    clearPreview();
    setDocuments([]); setHistory(initial); setActiveId(''); setSelected([]);
    setFields({}); setLayers({}); setAttachments([]); setExported(false); setOrganize(false);
  }

  async function importFiles(files: File[], secret = '', replace = false) {
    if (!files.length) return;
    setDialogError(''); setError(''); setExported(false);
    setBusy(t('Opening PDF…', 'جارٍ فتح ملف PDF…'));
    let count = replace ? 0 : pages.length;
    try {
      for (const [i, file] of files.entries()) {
        const usedPassword = i === 0 ? secret : '';
        const opened = await openPdf(file, usedPassword).catch(reason => {
          if (!(reason instanceof PdfEditorError) || reason.status !== 401) throw reason;
          replaceOnOpen.current = replace;
          setPasswordRequest(files.slice(i)); setPassword('');
          if (usedPassword) setDialogError(t('The password was rejected.', 'كلمة المرور غير صحيحة.'));
          return undefined;
        });
        if (!opened) break;
        if (!alive.current || count + opened.pages.length > 500) {
          void closePdf(opened.id);
          if (alive.current) throw new Error(t('The workspace supports up to 500 pages.', 'تدعم مساحة العمل حتى 500 صفحة.'));
          break;
        }
        if (replace) {clearWorkspace(); replace = false;}
        sessions.current.set(opened.id, usedPassword);
        setDocuments(current => [...current, opened]);
        const incoming = opened.pages.map((info, index) => ({...blank(), doc: opened.id, index, info}));
        edit(list => [...list, ...incoming]);
        if (!count) setActiveId(incoming[0].id);
        count += incoming.length;
        setPasswordRequest(undefined); setPassword('');
      }
    } catch (reason) {
      if (passwordRequest) setDialogError(message(reason));
      else setError(message(reason));
    } finally {if (alive.current) setBusy('');}
  }

  const selection = pages.filter(page => selected.includes(page.id));
  const chosen = new Set(selection.length ? selection.map(page => page.id) : active ? [active.id] : []);
  function select(page: DraftPage, event: MouseEvent) {
    const first = pages.findIndex(item => item.id === anchor.current);
    const last = pages.indexOf(page);
    if (event.shiftKey && first >= 0) setSelected(pages.slice(Math.min(first, last), Math.max(first, last) + 1).map(item => item.id));
    else {
      anchor.current = page.id;
      setSelected(current => current.includes(page.id) ? current.filter(id => id !== page.id) : [...current, page.id]);
    }
    setActiveId(page.id);
  }
  function move(direction: -1 | 1) {
    edit(list => {
      const next = [...list];
      const positions = [...next.keys()];
      if (direction > 0) positions.reverse();
      for (const i of positions) {
        const j = i + direction;
        if (next[j] && chosen.has(next[i].id) && !chosen.has(next[j].id)) [next[i], next[j]] = [next[j], next[i]];
      }
      return next;
    });
  }
  function drop(target: string) {
    const source = dragPage.current;
    dragPage.current = '';
    if (!source || source === target) return;
    edit(list => {
      const next = [...list];
      const from = next.findIndex(page => page.id === source), to = next.findIndex(page => page.id === target);
      if (from >= 0 && to >= 0) next.splice(to, 0, next.splice(from, 1)[0]);
      return next;
    });
  }
  function place(event: MouseEvent<HTMLDivElement>) {
    if (!placement || !active || busy) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const [x, y] = originalPoint((event.clientX - rect.left) / rect.width, (event.clientY - rect.top) / rect.height, active.turn);
    const mark = {...placement, id: placement.id ?? crypto.randomUUID(), x: Math.min(.97, Math.max(0, x)), y: Math.min(.97, Math.max(0, y))};
    updatePage(page => ({...page, marks: placement.id ? page.marks.map(item => item.id === placement.id ? mark : item) : [...page.marks, mark]}));
    setMarkId(mark.id); setPlacement(undefined);
  }
  const options = (): ExportOptions => ({split: exportMode === 'split' ? split : 0, password: protection, compression, fields, layers, attachments});
  async function exportDocument() {
    setDialogError('');
    setBusy(t('Preparing export…', 'جارٍ إعداد التصدير…'));
    try {
      const {exportPdf} = await import('./pdfEditorExport');
      const blob = await exportPdf(exportMode === 'selection' ? selection : pages, options());
      const name = (documents[0]?.name || 'document').replace(/\.pdf$/i, '');
      pdfDownload(blob, name + (exportMode === 'split' ? '-split.zip' : exportMode === 'selection' ? '-selected.pdf' : '-edited.pdf'));
      setExported(true);
      setExportMode(undefined); setProtection('');
    } catch (reason) {setDialogError(message(reason));}
    finally {setBusy('');}
  }
  async function previewEdits() {
    if (!active) return;
    if (preview) {clearPreview(); return;}
    setError(''); setBusy(t('Rendering preview…', 'جارٍ عرض المعاينة…'));
    try {
      const {exportPdf} = await import('./pdfEditorExport');
      const blob = await exportPdf([active], {...options(), split: 0, compression: 'none', password: '', attachments: []});
      const rendered = await openPdf(new File([blob], 'preview.pdf'), sessions.current.get(active.doc));
      if (!alive.current) {void closePdf(rendered.id); return;}
      renderedPreview(rendered.id);
    } catch (reason) {setError(message(reason));}
    finally {if (alive.current) setBusy('');}
  }
  function renderedPreview(id: string) {
    clearPreview();
    previewRef.current = id;
    setPreview(id);
    setPlacement(undefined);
  }
  function showExport(mode: NonNullable<typeof exportMode>) {
    setDialogError(''); setExportMode(mode); setSplit(1);
  }
  function pick(replace = false) {
    replaceOnOpen.current = replace;
    picker.current?.click();
  }
  const baseSize = pdfSize(active?.info ?? blank().info);
  const viewSize = pdfSize(active?.info ?? blank().info, active?.turn ?? 0);

  return <section className="pdf-editor" dir={lang === 'ar' ? 'rtl' : 'ltr'} lang={lang} aria-label={t('PDF Edit', 'تحرير PDF')}>
    <input ref={picker} type="file" hidden accept=".pdf,application/pdf" multiple onChange={event => {
      const files = Array.from(event.currentTarget.files ?? []);
      event.currentTarget.value = '';
      void importFiles(files, '', replaceOnOpen.current);
    }}/>
    <header className="pdf-workspace-header glass">
      <div className="pdf-title"><span className="pdf-title-icon"><FilePenLine/></span><div>
        <h1>{t('PDF Edit', 'تحرير PDF')}</h1><p dir="auto">{documents[0]?.name ?? t('Read, edit and organize PDFs', 'اقرأ ملفات PDF وحرّرها ونظّمها')}</p>
      </div></div>
      <div className="pdf-toolbar">
        {pages.length > 0 && <>
          <button className="soft" disabled={!!busy} onClick={() => setConfirmOpen(true)}><FolderOpen/>{t('Open', 'فتح')}</button>
          <button className="soft" disabled={!!busy || pages.length >= 500} onClick={() => pick()}><FilePlus2/>{t('Combine', 'دمج')}</button>
          <button className="primary" disabled={!!busy} onClick={() => showExport('all')}><Download/>{t('Export', 'تصدير')}</button>
        </>}
        <button className="soft" onClick={() => {const next = lang === 'ar' ? 'en' : 'ar'; setLang(next); localStorage.setItem('pdf-editor-language', next);}}>
          {lang === 'ar' ? 'English' : 'العربية'}
        </button>
      </div>
    </header>
    {error && <div className="pdf-message" role="alert">{error}<button className="soft" aria-label={t('Dismiss', 'إغلاق')} onClick={() => setError('')}><X/></button></div>}
    {(busy || exported) && <p className="pdf-status" role="status">{busy || t('Export ready.', 'التصدير جاهز.')}</p>}
    {!active ? <div className="pdf-empty glass" onDragOver={event => event.preventDefault()}
      onDrop={event => {event.preventDefault(); if (!busy) void importFiles(Array.from(event.dataTransfer.files));}}>
      <span className="pdf-empty-icon"><FilePenLine/></span>
      <h2>{t('Open a PDF to get started', 'افتح ملف PDF للبدء')}</h2>
      <p>{t('Choose one or more PDFs or drop them here.', 'اختر ملف PDF واحداً أو أكثر أو أسقطها هنا.')}</p>
      <button className="primary" disabled={!!busy} onClick={() => pick()}><FolderOpen/>{t('Open PDFs', 'فتح ملفات PDF')}</button>
      <button className="soft" disabled={!!busy} onClick={() => {const page = blank(); edit(() => [page]); setActiveId(page.id);}}><Plus/>{t('Start with a blank page', 'ابدأ بصفحة فارغة')}</button>
    </div> : <>
      <div className="pdf-command-bar glass">
        <div className="pdf-toolbar">
          <button className="soft" aria-pressed={!organize} onClick={() => setOrganize(false)}><ScanLine/>{t('Reader', 'القارئ')}</button>
          <button className="soft" aria-pressed={organize} onClick={() => setOrganize(true)}><Grid2X2/>{t('Organize pages', 'تنظيم الصفحات')}</button>
        </div>
        <div className="pdf-toolbar">
          <button className="soft" disabled={!!busy || !history.past.length} onClick={() => undo()} aria-label={t('Undo page edit', 'التراجع عن تعديل الصفحة')}><Undo2/></button>
          <button className="soft" disabled={!!busy || !history.future.length} onClick={() => undo(true)} aria-label={t('Redo page edit', 'إعادة تعديل الصفحة')}><Redo2/></button>
          <button className="soft" disabled={!!busy || index === 0} onClick={() => setActiveId(pages[index - 1].id)} aria-label={t('Previous page', 'الصفحة السابقة')}>{lang === 'ar' ? <ChevronRight/> : <ChevronLeft/>}</button>
          <label className="pdf-page-number"><input aria-label={t('Page number', 'رقم الصفحة')} type="number" min={1} max={pages.length} value={index + 1}
            disabled={!!busy} onChange={event => {const page = pages[Number(event.target.value) - 1]; if (page) setActiveId(page.id);}}/> / {pages.length}</label>
          <button className="soft" disabled={!!busy || index >= pages.length - 1} onClick={() => setActiveId(pages[index + 1].id)} aria-label={t('Next page', 'الصفحة التالية')}>{lang === 'ar' ? <ChevronLeft/> : <ChevronRight/>}</button>
          {!organize && <>
            <button className="soft" disabled={zoom <= 50} onClick={() => setZoom(zoom - 25)} aria-label={t('Zoom out', 'تصغير')}><Minus/></button>
            <button className="soft" onClick={() => setZoom(100)} aria-label={t('Reset zoom', 'إعادة ضبط التكبير')}>{zoom}%</button>
            <button className="soft" disabled={zoom >= 200} onClick={() => setZoom(zoom + 25)} aria-label={t('Zoom in', 'تكبير')}><Plus/></button>
          </>}
        </div>
      </div>
      {organize ? <section className="pdf-organizer glass" aria-label={t('Page organizer', 'منظم الصفحات')}>
        <div className="pdf-organizer-bar">
          <h2>{selection.length ? t(`${selection.length} selected`, `تم تحديد ${selection.length}`) : t('All pages', 'جميع الصفحات')}</h2>
          <div className="pdf-toolbar">
            <button className="soft" onClick={() => setSelected(selection.length ? [] : pages.map(page => page.id))}>{selection.length ? t('Clear selection', 'إلغاء التحديد') : t('Select all', 'تحديد الكل')}</button>
            <button className="soft" disabled={!!busy || pages.length >= 500} onClick={() => {const page = blank(); edit(list => [...list.slice(0, index + 1), page, ...list.slice(index + 1)]); setActiveId(page.id);}}><Plus/>{t('Blank page', 'صفحة فارغة')}</button>
            <button className="soft" disabled={!!busy} onClick={() => edit(list => list.map(page => chosen.has(page.id) ? {...page, turn: (page.turn + 90) % 360} : page))}><RotateCw/>{t('Rotate', 'تدوير')}</button>
            <button className="soft" disabled={!!busy} onClick={() => move(-1)}><ArrowUp/>{t('Earlier', 'إلى الأمام')}</button>
            <button className="soft" disabled={!!busy} onClick={() => move(1)}><ArrowDown/>{t('Later', 'إلى الخلف')}</button>
            <button className="soft" disabled={!!busy || chosen.size >= pages.length} onClick={() => {edit(list => list.filter(page => !chosen.has(page.id))); setSelected([]);}}><Trash2/>{t('Remove', 'إزالة')}</button>
            <button className="soft" disabled={!!busy || !selection.length} onClick={() => showExport('selection')}><Download/>{t('Extract', 'استخراج')}</button>
            <button className="soft" disabled={!!busy || pages.length < 2} onClick={() => showExport('split')}><Download/>{t('Split', 'تقسيم')}</button>
          </div>
        </div>
        <div className="pdf-card-table">{pages.map((page, i) => <button type="button" className="pdf-page-card" key={page.id} draggable={!busy}
          aria-label={t(`Select page ${i + 1}`, `تحديد الصفحة ${i + 1}`)} aria-pressed={selected.includes(page.id)} data-current={page.id === active.id}
          onClick={event => select(page, event)} onDoubleClick={() => setOrganize(false)}
          onDragStart={event => {dragPage.current = page.id; event.dataTransfer.setData('text/plain', page.id);}}
          onDragOver={event => event.preventDefault()} onDrop={event => {event.preventDefault(); if (!busy) drop(page.id);}}>
          <Thumbnail page={page}/><span>{t(`Page ${i + 1}`, `الصفحة ${i + 1}`)}</span>
        </button>)}</div>
      </section> : <div className="pdf-reader-layout">
        <aside className="pdf-page-rail glass" aria-label={t('Page thumbnails', 'مصغرات الصفحات')}>
          {pages.map((page, i) => <button className="pdf-rail-card" key={page.id} disabled={!!busy}
            aria-label={t(`Go to page ${i + 1}`, `انتقل إلى الصفحة ${i + 1}`)} aria-current={page.id === active.id ? 'page' : undefined}
            onClick={() => setActiveId(page.id)}><Thumbnail page={page}/><span>{i + 1}</span></button>)}
        </aside>
        <section className="pdf-reader-surface" aria-label={t('Document canvas', 'لوحة المستند')}>
          {placement && <div className="pdf-placement" role="status">{t('Click the page to place the item.', 'انقر على الصفحة لوضع العنصر.')}
            <button className="soft" onClick={() => setPlacement(undefined)}>{t('Cancel', 'إلغاء')}</button></div>}
          <div className={`pdf-paper${placement ? ' is-placing' : ''}`} style={{
            width: `${Math.round(660 * zoom / 100)}px`, maxWidth: zoom <= 100 ? `${zoom}%` : undefined,
            aspectRatio: viewSize.width / viewSize.height,
          }} onClick={place}>
            {preview ? <img className="pdf-rendered" src={pdfPreview({...active, doc: preview, index: 0}, 1100)} alt={t('Edited page preview', 'معاينة الصفحة المعدّلة')}/> :
              <div className="pdf-paper-base" style={{width: 100 * baseSize.width / viewSize.width + '%', height: 100 * baseSize.height / viewSize.height + '%',
                transform: `translate(-50%, -50%) rotate(${active.turn}deg)`}}>
                {active.index >= 0 && <img className="pdf-rendered" src={pdfPreview(active, zoom > 125 ? 1500 : 950)} alt={t(`Page ${index + 1}`, `الصفحة ${index + 1}`)} draggable={false}
                  onError={() => setError(t('This page could not be displayed. Reopen the PDF if its session expired.', 'تعذّر عرض الصفحة. أعد فتح ملف PDF إذا انتهت جلسته.'))}/>}
                {active.marks.map(mark => <PdfMark key={mark.id} mark={mark} width={baseSize.width} height={baseSize.height}
                  current={mark.id === markId} onSelect={event => {if (!placement) {event.stopPropagation(); setMarkId(mark.id);}}}/>)}
              </div>}
          </div>
        </section>
        <PdfInspector key={active.id} t={t} active={active} doc={doc} busy={!!busy} details={details} preview={!!preview} selectedMark={markId}
          fields={fields} layers={layers} attachments={attachments} updatePage={updatePage} setError={setError} setAttachments={setAttachments}
          onPlacement={item => {clearPreview(); setPlacement(item);}} onMove={item => {clearPreview(); setPlacement(item);}} onPreview={() => void previewEdits()}
          setField={(token, field, value) => {clearPreview(); setFields(current => ({...current, [token]: {...current[token], [field]: value}}));}}
          setLayers={(token, visibility) => {clearPreview(); setLayers(current => ({...current, [token]: visibility}));}}/>
      </div>}
    </>}
    {confirmOpen && <KoboConfirmDialog title={t('Open different PDFs?', 'فتح ملفات أخرى؟')} confirmLabel={t('Choose PDFs', 'اختر ملفات PDF')}
      cancelLabel={t('Cancel', 'إلغاء')} onCancel={() => setConfirmOpen(false)} onConfirm={() => {setConfirmOpen(false); pick(true);}}>
      <p>{t('Opening new files will clear the current workspace. Export edits you want to keep first.', 'فتح ملفات جديدة يمسح مساحة العمل الحالية. صدّر التعديلات التي ترغب بالاحتفاظ بها أولاً.')}</p>
    </KoboConfirmDialog>}
    {passwordRequest && <KoboConfirmDialog title={t('Open protected PDF', 'فتح ملف PDF محمي')} confirmLabel={t('Unlock', 'فتح')}
      cancelLabel={t('Cancel', 'إلغاء')} busy={!!busy} busyLabel={busy} error={dialogError} onCancel={() => {setPasswordRequest(undefined); setPassword('');}}
      onConfirm={() => void importFiles(passwordRequest, password, replaceOnOpen.current)}>
      <label className="pdf-dialog-field">{t('Password', 'كلمة المرور')}<input type="password" autoComplete="off" value={password} onChange={event => setPassword(event.target.value)}/></label>
    </KoboConfirmDialog>}
    {exportMode && <KoboConfirmDialog title={exportMode === 'split' ? t('Split PDF', 'تقسيم PDF') : exportMode === 'selection' ? t('Extract pages', 'استخراج الصفحات') : t('Export PDF', 'تصدير PDF')}
      confirmLabel={t('Download', 'تنزيل')} cancelLabel={t('Cancel', 'إلغاء')} busy={!!busy} busyLabel={busy} error={dialogError}
      onCancel={() => {setExportMode(undefined); setProtection('');}} onConfirm={() => void exportDocument()}>
      <div className="pdf-export-settings">
        {exportMode === 'split' && <label className="pdf-dialog-field">{t('Pages per PDF in the ZIP', 'عدد الصفحات لكل PDF داخل ZIP')}
          <input type="number" min={1} max={pages.length - 1} value={split} onChange={event => setSplit(Math.min(pages.length - 1, Math.max(1, Number(event.target.value))))}/></label>}
        <label className="pdf-dialog-field">{t('Compression', 'الضغط')}<select value={compression} onChange={event => setCompression(event.target.value as ExportOptions['compression'])}>
          <option value="none">{t('None', 'بدون ضغط إضافي')}</option><option value="lossless">{t('Lossless', 'دون فقدان الجودة')}</option>
          <option value="balanced">{t('Balanced', 'متوازن')}</option><option value="smaller">{t('Smaller', 'حجم أصغر')}</option><option value="maximum">{t('Maximum', 'أقصى ضغط')}</option>
        </select></label>
        <label className="pdf-dialog-field">{t('Open password (optional)', 'كلمة مرور الفتح (اختيارية)')}
          <input type="password" maxLength={100} autoComplete="new-password" value={protection} onChange={event => setProtection(event.target.value)}/></label>
        {documents.some(item => item.encrypted) && <p>{t('Encrypted source pages keep password protection in the export.', 'تظل الصفحات المشفرة محمية بكلمة مرور في الملف المصدّر.')}</p>}
        {documents.some(item => item.signed) && <p>{t('Editing may invalidate digital signatures in the exported copy.', 'قد يؤدي التحرير إلى إبطال التوقيعات الرقمية في النسخة المصدّرة.')}</p>}
      </div>
    </KoboConfirmDialog>}
  </section>;
}

function PdfMark({mark, width, height, current, onSelect}: {
  mark: Mark; width: number; height: number; current: boolean; onSelect: (event: MouseEvent) => void;
}) {
  return <button className={`pdf-mark pdf-mark-${mark.kind}`} aria-pressed={current} onClick={onSelect}
    aria-label={mark.kind === 'image' ? mark.name : mark.value} style={{left: mark.x * 100 + '%', top: mark.y * 100 + '%',
      ...(mark.kind === 'image' ? {width: 100 * Math.min(mark.width, 1 - mark.x, (1 - mark.y) * height * mark.aspect / width) + '%'} :
        {color: mark.color, fontSize: 100 * mark.size / width + 'cqw'})}}>
    {mark.kind === 'image' ? <img src={mark.source} alt=""/> : mark.kind === 'comment' ? <MessageSquare aria-hidden="true"/> : <span dir="auto">{mark.value}</span>}
  </button>;
}
