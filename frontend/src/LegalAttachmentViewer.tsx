import {File, FileArchive, X} from 'lucide-react';
import {useEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';

export function attachmentPreviewUrl(value: string) {
  try {
    const url = new URL(value);
    if ((url.protocol === 'http:' || url.protocol === 'https:') && !url.username && !url.password) return url;
  } catch {
    // Invalid links already have their own review status.
  }
  return undefined;
}

export function attachmentDisplayName(url: URL) {
  const filename = url.pathname.split('/').pop() || 'Attachment';
  try {
    return decodeURIComponent(filename);
  } catch {
    return filename;
  }
}

export function attachmentPreviewFormat(url: URL, extension?: string) {
  return /[.](pdf|zip|rar|7z|gz|docx?|docm|xlsx?|xlsm|pptx?|pptm|odt|ods|odp|rtf|csv|tsv|txt|mp3|wav|mp4|m4a|mov)$/i.exec(extension || attachmentDisplayName(url))?.[1].toLowerCase();
}

export const isAttachmentArchive = (format?: string) => format === 'zip' || format === 'rar' || format === '7z' || format === 'gz';

export function LegalAttachmentViewer({url, filename, extension, onClose}: {url: URL; filename?: string; extension?: string; onClose: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const [imageError, setImageError] = useState(false);
  const name = filename || attachmentDisplayName(url);
  const format = attachmentPreviewFormat(url, extension);
  const archive = isAttachmentArchive(format);
  const fileIcon = archive ? <FileArchive aria-hidden="true"/> : <File aria-hidden="true"/>;

  useEffect(() => {
    const opener = document.activeElement;
    const element = dialog.current;
    element?.showModal();
    closeButton.current?.focus({preventScroll: true});
    return () => {
      element?.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({preventScroll: true});
    };
  }, []);

  return createPortal(
    <dialog ref={dialog} className="attachment-preview-dialog" aria-label={'Preview ' + name} onCancel={event => {
      event.preventDefault();
      event.stopPropagation();
      onClose();
    }}>
      <div className="attachment-viewer-modal">
        <button className="case-modal-backdrop" type="button" aria-label="Close document preview" tabIndex={-1} onClick={onClose}/>
        <section className="attachment-viewer-panel">
          <header>
            <div><h2>{name}</h2><p>{format === 'pdf' ? 'PDF preview' : format ? `${format.toUpperCase()} ${archive ? 'archive' : 'file'}` : 'Image preview'}</p></div>
            <div className="attachment-viewer-actions">
              <a href={url.href} target="_blank" rel="noreferrer">Open in browser</a>
              <button ref={closeButton} className="icon" type="button" onClick={onClose} aria-label="Close document preview"><X aria-hidden="true"/></button>
            </div>
          </header>
          <div className="attachment-viewer-content">
            {format === 'pdf' ? <iframe src={url.href} title={name} referrerPolicy="no-referrer"/>
              : format ? <div className="attachment-archive-message">{fileIcon}<p>{archive ? 'Download this archive to view its contents.' : 'Download this attachment to open it on your device.'}</p></div>
              : imageError ? <p role="status">This attachment could not be displayed. Try opening it in your browser.</p>
              : <img src={url.href} alt={name} referrerPolicy="no-referrer" onError={() => setImageError(true)}/>}
          </div>
        </section>
      </div>
    </dialog>,
    document.body,
  );
}
