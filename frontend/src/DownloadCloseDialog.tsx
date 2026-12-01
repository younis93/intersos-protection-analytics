import {AppWindow, Download, History, Trash2, X} from 'lucide-react';
import {useEffect, useRef, useState} from 'react';
import './downloadCloseDialog.css';

type ExitChoice = 'keep' | 'resume' | 'cancel';
type CloseNotice = {count: number; busy?: ExitChoice; error?: string};
type DesktopWindow = Window & {
  pywebview?: {api?: {resolve_download_close?: (decision: ExitChoice) => Promise<void>}};
  intersosRequestDownloadClose?: (count: number) => boolean;
  intersosFinishDownloadClose?: (error?: string) => boolean;
};

const actions = [
  {choice: 'keep', icon: AppWindow, label: 'Keep app open', description: 'Stay in the app and let downloads continue.'},
  {choice: 'resume', icon: History, label: 'Close and resume later', description: 'Save download progress before closing.'},
  {choice: 'cancel', icon: Trash2, label: 'Cancel downloads and close', description: 'Discard unfinished downloads before closing.'},
] as const;

export default function DownloadCloseDialog() {
  const [notice, setNotice] = useState<CloseNotice>();
  const dialog = useRef<HTMLDialogElement>(null);
  const keepOpen = useRef<HTMLButtonElement>(null);
  const visible = notice !== undefined;
  useEffect(() => {
    const host = window as DesktopWindow;
    host.intersosRequestDownloadClose = count => {
      if (!host.pywebview?.api?.resolve_download_close) return false;
      setNotice({count, busy: undefined});
      return true;
    };
    host.intersosFinishDownloadClose = error => {
      setNotice(current => error && current ? {...current, error, busy: undefined} : undefined);
      return true;
    };
    return () => {
      delete host.intersosRequestDownloadClose;
      delete host.intersosFinishDownloadClose;
    };
  }, []);

  useEffect(() => {
    const target = dialog.current;
    if (!visible || !target) return;
    const opener = document.activeElement;
    target.showModal();
    keepOpen.current?.focus();
    return () => {
      target.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({preventScroll: true});
    };
  }, [visible]);

  if (!notice) return null;

  async function decide(decision: ExitChoice) {
    if (!notice || notice.busy) return;
    const count = notice.count;
    if (decision !== 'keep') setNotice({count, busy: decision});
    try {
      await (window as DesktopWindow).pywebview?.api?.resolve_download_close?.(decision);
      if (decision === 'keep') setNotice(undefined);
    } catch {
      setNotice({count, busy: undefined, error: 'The app could not process the close request. Please try again.'});
    }
  }

  return <dialog ref={dialog} className="download-close-dialog" aria-labelledby="download-close-title"
    aria-describedby="download-close-description" onCancel={event => {event.preventDefault(); void decide('keep');}}>
    <header>
      <span className="download-close-icon"><Download aria-hidden="true"/></span>
      <button className="download-close-dismiss" type="button" aria-label="Dismiss close confirmation"
        disabled={Boolean(notice.busy)} onClick={() => void decide('keep')}><X aria-hidden="true"/></button>
    </header>
    <h2 id="download-close-title">Close app with unfinished downloads?</h2>
    <p id="download-close-description"><strong>{notice.count.toLocaleString()}</strong> {notice.count === 1 ? 'download is' : 'downloads are'} unfinished.</p>
    <footer>
      {actions.map(({choice, icon: Icon, label, description}) => <button key={choice} ref={choice === 'keep' ? keepOpen : undefined}
        className="download-close-action" data-choice={choice} type="button" disabled={Boolean(notice.busy || (choice !== 'keep' && notice.error))}
        aria-labelledby={`download-close-${choice}-label`} aria-describedby={`download-close-${choice}-detail`}
        onClick={() => void decide(choice)}>
        <span className="download-close-action-icon"><Icon aria-hidden="true"/></span>
        <span className="download-close-action-text">
          <strong id={`download-close-${choice}-label`}>{label}</strong>
          <span id={`download-close-${choice}-detail`}>{description}</span>
        </span>
      </button>)}
    </footer>
    {notice.error && <p className="download-close-feedback download-close-error" role="alert">{notice.error}</p>}
    {notice.busy && <p className="download-close-feedback" role="status"><span className="button-spinner" aria-hidden="true"/>{notice.busy === 'resume' ? 'Saving download progress…' : 'Cancelling downloads…'}</p>}
  </dialog>;
}
