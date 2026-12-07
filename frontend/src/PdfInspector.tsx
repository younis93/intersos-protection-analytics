import {Download, FilePenLine, ImagePlus, Layers3, MessageSquare, Move, Paperclip, SlidersHorizontal, Trash2, Type, X} from 'lucide-react';
import {useRef, useState, type Dispatch, type SetStateAction} from 'react';
import type {Translate} from './PdfEditor';
import {getPdfAttachment, pdfDownload, type DraftPage, type ExportOptions, type Mark, type MarkContent, type PageDetails, type PdfDocument} from './pdfEditorApi';

export type Placement = MarkContent;
const panels = [
  ['edit', FilePenLine, 'Edit', 'تحرير'], ['comments', MessageSquare, 'Comments', 'التعليقات'],
  ['forms', SlidersHorizontal, 'Forms', 'النماذج'], ['layers', Layers3, 'Layers', 'الطبقات'],
  ['attachments', Paperclip, 'Attachments', 'المرفقات'],
] as const;

type Props = {
  t: Translate; active: DraftPage; doc?: PdfDocument; busy: boolean; details?: PageDetails; preview: boolean; selectedMark: string;
  fields: ExportOptions['fields']; layers: ExportOptions['layers']; attachments: File[];
  updatePage: (make: (page: DraftPage) => DraftPage) => void; setError: (error: string) => void;
  setAttachments: Dispatch<SetStateAction<File[]>>; onPlacement: (mark: Placement) => void; onPreview: () => void;
  onMove: (mark: Mark) => void;
  setField: (token: string, field: string, value: string) => void; setLayers: (token: string, visibility: boolean[]) => void;
};
const assetLimit = 12 * 1024 * 1024;

export default function PdfInspector(props: Props) {
  const {t, active, doc, busy, details, preview, selectedMark, fields, layers, attachments, updatePage, setError,
    setAttachments, onPlacement, onMove, onPreview, setField, setLayers} = props;
  const [panel, setPanel] = useState<typeof panels[number][0]>('edit');
  const [text, setText] = useState('');
  const [comment, setComment] = useState('');
  const [size, setSize] = useState(20);
  const [color, setColor] = useState('#19304a');
  const [find, setFind] = useState('');
  const [replacement, setReplacement] = useState('');
  const [imageName, setImageName] = useState('');
  const stampPicker = useRef<HTMLInputElement>(null);
  const replacePicker = useRef<HTMLInputElement>(null);
  const attachPicker = useRef<HTMLInputElement>(null);
  const mark = active.marks.find(item => item.id === selectedMark);
  const comments = doc?.comments.filter(note => note.page === active.index) ?? [];
  const pending = active.marks.filter(item => item.kind === 'comment');
  const visibility = doc ? layers[doc.id] ?? doc.layers.map(layer => layer.visible) : [];
  const fillable = doc?.fields.filter(field => ['/Tx', '/Ch', '/Btn'].includes(field.type)) ?? [];

  async function stamp(file: File) {
    if (file.size > assetLimit) {setError(t('Choose an image up to 12 MB.', 'اختر صورة بحجم لا يتجاوز 12 ميغابايت.')); return;}
    try {
      const image = await createImageBitmap(file);
      try {
        const canvas = document.createElement('canvas');
        const scale = Math.min(1, 2200 / Math.max(image.width, image.height));
        canvas.width = Math.max(1, Math.round(scale * image.width));
        canvas.height = Math.max(1, Math.round(scale * image.height));
        canvas.getContext('2d')!.drawImage(image, 0, 0, canvas.width, canvas.height);
        onPlacement({kind: 'image', source: canvas.toDataURL('image/png'), aspect: canvas.width / canvas.height, width: .25, name: file.name});
      } finally {image.close();}
    } catch {setError(t('This image could not be opened.', 'تعذّر فتح الصورة.'));}
  }
  const removeMark = (id: string) => updatePage(page => ({...page, marks: page.marks.filter(item => item.id !== id)}));
  const previewButton = <button className="soft" disabled={busy} onClick={onPreview}>
    {preview ? t('Return to editor', 'العودة إلى المحرر') : t('Preview page changes', 'معاينة تغييرات الصفحة')}
  </button>;
  return <aside className="pdf-inspector glass" aria-label={t('PDF inspector', 'فاحص PDF')}>
    <nav className="pdf-inspector-tabs" aria-label={t('Inspector tools', 'أدوات الفاحص')}>
      {panels.map(([id, Icon, en, ar]) => <button key={id} className="soft" aria-pressed={panel === id}
        aria-label={t(en, ar)} title={t(en, ar)} onClick={() => setPanel(id)}><Icon/></button>)}
    </nav>
    <input type="file" hidden accept="image/png,image/jpeg,image/webp" ref={stampPicker} onChange={event => {
      const file = event.currentTarget.files?.[0]; event.currentTarget.value = ''; if (file) void stamp(file);
    }}/>
    <input type="file" hidden accept="image/png,image/jpeg,image/webp" ref={replacePicker} onChange={event => {
      const file = event.currentTarget.files?.[0]; event.currentTarget.value = '';
      if (!file || !imageName) return;
      if (file.size > assetLimit) {setError(t('Choose an image up to 12 MB.', 'اختر صورة بحجم لا يتجاوز 12 ميغابايت.')); return;}
      updatePage(page => ({...page, images: {...page.images, [imageName]: file}}));
    }}/>
    <input type="file" hidden multiple ref={attachPicker} onChange={event => {
      const files = Array.from(event.currentTarget.files ?? []); event.currentTarget.value = '';
      if (files.some(file => file.size > assetLimit) || attachments.length + files.length > 20) {
        setError(t('Attach up to 20 files of 12 MB each.', 'أرفق حتى 20 ملفاً بحد 12 ميغابايت لكل ملف.'));
      } else setAttachments(current => [...current, ...files]);
    }}/>
    {panel === 'edit' && <div className="pdf-inspector-body">
      <h2>{t('Edit page', 'تحرير الصفحة')}</h2>
      <label>{t('New text', 'نص جديد')}<textarea dir="auto" maxLength={4000} value={text} onChange={event => setText(event.target.value)}/></label>
      <div className="pdf-inline-inputs">
        <label>{t('Size', 'الحجم')}<input type="number" min={6} max={120} value={size} onChange={event => setSize(Math.min(120, Math.max(6, Number(event.target.value))))}/></label>
        <label>{t('Color', 'اللون')}<input type="color" value={color} onChange={event => setColor(event.target.value)}/></label>
      </div>
      <button className="soft" disabled={busy || !text.trim()} onClick={() => onPlacement({kind: 'text', value: text, size, color})}><Type/>{t('Place text', 'وضع النص')}</button>
      <button className="soft" disabled={busy} onClick={() => stampPicker.current?.click()}><ImagePlus/>{t('Add image or signature', 'إضافة صورة أو توقيع')}</button>
      {mark && mark.kind !== 'comment' && <div className="pdf-inspector-section">
        <h3>{t('Selected item', 'العنصر المحدد')}</h3>
        {mark.kind === 'text' ? <label>{t('Text', 'النص')}<textarea dir="auto" disabled={busy} value={mark.value} maxLength={4000} onChange={event => {
          const value = event.target.value; updatePage(page => ({...page, marks: page.marks.map(item => item.id === mark.id ? {...mark, value} : item)}));
        }}/></label> : <label>{t('Image width', 'عرض الصورة')}<input type="range" min={5} max={90} value={100 * mark.width} disabled={busy} onChange={event => {
          const width = Number(event.target.value) / 100; updatePage(page => ({...page, marks: page.marks.map(item => item.id === mark.id ? {...mark, width} : item)}));
        }}/></label>}
        <div className="pdf-toolbar">
          <button className="soft" disabled={busy} onClick={() => onMove(mark)}><Move/>{t('Move', 'نقل')}</button>
          <button className="soft" disabled={busy} onClick={() => removeMark(mark.id)}><Trash2/>{t('Remove item', 'إزالة العنصر')}</button>
        </div>
      </div>}
      {active.index >= 0 && <details className="pdf-inspector-section">
        <summary>{t('Replace existing text', 'استبدال نص موجود')}</summary>
        <p>{t('Direct replacement works with unique English text in standard fonts.', 'الاستبدال المباشر متاح للنص الإنجليزي الفريد المكتوب بخطوط قياسية.')}</p>
        <label>{t('Text to find', 'النص المطلوب')}<input value={find} maxLength={500} onChange={event => setFind(event.target.value)}/></label>
        <label>{t('Replacement', 'النص البديل')}<input value={replacement} maxLength={500} onChange={event => setReplacement(event.target.value)}/></label>
        <button className="soft" disabled={busy || !find.trim()} onClick={() => {
          updatePage(page => ({...page, replacements: [...page.replacements.filter(([old]) => old !== find), [find, replacement]]}));
          setFind(''); setReplacement('');
        }}>{t('Queue replacement', 'إضافة الاستبدال')}</button>
        <ul className="pdf-items">{active.replacements.map(([old, value]) => <li key={old}><span>{old} → {value}</span>
          <button className="soft" disabled={busy} aria-label={t('Remove replacement', 'إلغاء الاستبدال')}
            onClick={() => updatePage(page => ({...page, replacements: page.replacements.filter(([key]) => key !== old)}))}><X/></button>
        </li>)}</ul>
      </details>}
      {!!details?.images.length && <details className="pdf-inspector-section">
        <summary>{t('Replace existing image', 'استبدال صورة موجودة')}</summary>
        <label>{t('Page image', 'صورة الصفحة')}<select value={imageName} onChange={event => setImageName(event.target.value)}>
          <option value="">{t('Choose an image', 'اختر صورة')}</option>
          {details.images.map((name, index) => <option key={name} value={name}>{t(`Image ${index + 1}`, `الصورة ${index + 1}`)} {name}</option>)}
        </select></label>
        <button className="soft" disabled={busy || !imageName} onClick={() => replacePicker.current?.click()}>{t('Choose replacement image', 'اختر الصورة البديلة')}</button>
        <ul className="pdf-items">{Object.entries(active.images).map(([key, file]) => <li key={key}><span>{key} → {file.name}</span>
          <button className="soft" disabled={busy} aria-label={t('Remove replacement', 'إلغاء الاستبدال')} onClick={() => updatePage(page => {
            const images = {...page.images}; delete images[key]; return {...page, images};
          })}><X/></button>
        </li>)}</ul>
      </details>}
      {previewButton}
      {active.index >= 0 && <details className="pdf-inspector-section"><summary>{t('Page text', 'نص الصفحة')}</summary>
        <textarea readOnly dir="auto" value={details?.text ?? ''} aria-label={t('Extracted page text', 'النص المستخرج من الصفحة')}/>
      </details>}
    </div>}
    {panel === 'comments' && <div className="pdf-inspector-body">
      <h2>{t('Comments', 'التعليقات')}</h2>
      <label>{t('New comment', 'تعليق جديد')}<textarea dir="auto" value={comment} maxLength={4000} onChange={event => setComment(event.target.value)}/></label>
      <button className="soft" disabled={busy || !comment.trim()} onClick={() => onPlacement({kind: 'comment', value: comment, size: 16, color: '#845318'})}><MessageSquare/>{t('Place comment', 'وضع التعليق')}</button>
      {!comments.length && !pending.length && <p>{t('No comments on this page.', 'لا توجد تعليقات على الصفحة.')}</p>}
      <ul className="pdf-items">{comments.map((note, i) => <li key={i} dir="auto">{note.text}</li>)}
        {pending.map(note => <li key={note.id}><span dir="auto">{note.value}</span><button className="soft" disabled={busy}
          aria-label={t('Remove comment', 'إزالة التعليق')} onClick={() => removeMark(note.id)}><X/></button></li>)}
      </ul>
    </div>}
    {panel === 'forms' && <div className="pdf-inspector-body">
      <h2>{t('Fill form fields', 'تعبئة حقول النموذج')}</h2>
      {!fillable.length && <p>{t('No fillable fields in this PDF.', 'لا توجد حقول قابلة للتعبئة.')}</p>}
      {doc && fillable.map(field => {
        const value = fields[doc.id]?.[field.name] ?? field.value;
        const change = (next: string) => setField(doc.id, field.name, next);
        const disabled = field.readOnly || busy;
        if (field.type === '/Btn' && field.states.filter(state => state !== '/Off').length > 1) {
          return <label key={field.name}><span dir="auto">{field.name}</span>
            <select disabled={disabled} value={value || '/Off'} onChange={event => change(event.target.value)}>
              <option value="/Off">{t('Choose', 'اختر')}</option>
              {field.states.filter(state => state !== '/Off').map(state => <option key={state} value={state}>{state.slice(1)}</option>)}
            </select>
          </label>;
        }
        if (field.type === '/Btn') {
          const checked = field.states.find(state => state !== '/Off') ?? '/Yes';
          return <label className="pdf-check" key={field.name}><input type="checkbox" disabled={disabled} checked={value === checked}
            onChange={event => change(event.target.checked ? checked : '/Off')}/><span dir="auto">{field.name}</span></label>;
        }
        return <label key={field.name}><span dir="auto">{field.name}</span>
          {field.options.length ? <select disabled={disabled} value={value} onChange={event => change(event.target.value)}>
            <option value="">{t('Choose', 'اختر')}</option>{field.options.map(option => <option key={option}>{option}</option>)}
          </select> : <input disabled={disabled} dir="auto" maxLength={4000} value={value} onChange={event => change(event.target.value)}/>}
        </label>;
      })}
      {!!fillable.length && previewButton}
    </div>}
    {panel === 'layers' && <div className="pdf-inspector-body">
      <h2>{t('Layer visibility', 'إظهار الطبقات')}</h2>
      {!doc?.layers.length && <p>{t('No optional layers in this PDF.', 'لا توجد طبقات اختيارية في الملف.')}</p>}
      {doc?.layers.map(({name}, index) => <label className="pdf-check" key={index}><input type="checkbox" disabled={busy} checked={visibility[index]}
        onChange={event => setLayers(doc.id, visibility.map((value, i) => i === index ? event.target.checked : value))}/><span dir="auto">{name}</span></label>)}
      {!!doc?.layers.length && previewButton}
    </div>}
    {panel === 'attachments' && <div className="pdf-inspector-body">
      <h2>{t('Embedded attachments', 'المرفقات المضمّنة')}</h2>
      <button className="soft" disabled={busy} onClick={() => attachPicker.current?.click()}><Paperclip/>{t('Attach files', 'إرفاق ملفات')}</button>
      {!doc?.attachments.length && !attachments.length && <p>{t('No attached files.', 'لا توجد ملفات مرفقة.')}</p>}
      <ul className="pdf-items">
        {doc?.attachments.map((name, index) => <li key={index}><span dir="auto">{name}</span><button className="soft" aria-label={t(`Download ${name}`, `تنزيل ${name}`)}
          onClick={() => void getPdfAttachment(doc.id, index).then(blob => pdfDownload(blob, name), reason => setError(String(reason)))}><Download/></button></li>)}
        {attachments.map((file, index) => <li key={index}><span dir="auto">{file.name}</span><button className="soft" disabled={busy}
          aria-label={t('Remove attached file', 'إزالة الملف المرفق')} onClick={() => setAttachments(current => current.filter((_, i) => i !== index))}><X/></button></li>)}
      </ul>
    </div>}
  </aside>;
}
