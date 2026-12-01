import {Pencil, X} from 'lucide-react';
import {useEffect, useRef, useState} from 'react';

export default function SpreadsheetRenameDialog({name, onRename, onClose}: {
  name: string; onRename: (value: string) => Promise<void>; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [value, setValue] = useState(name);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const target = dialog.current;
    const opener = document.activeElement;
    target?.showModal();
    input.current?.select();
    return () => {
      target?.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({preventScroll: true});
    };
  }, []);

  async function save() {
    if (saving || !value.trim()) return;
    setSaving(true);
    setError('');
    try {
      await onRename(value.trim());
      onClose();
    } catch (reason) {
      setError(String((reason as Error).message));
      setSaving(false);
    }
  }

  return <dialog ref={dialog} className="ld-dialog ld-rename-dialog" aria-labelledby="ld-rename-title" onCancel={event => {event.preventDefault(); if (!saving) onClose();}}>
    <header className="ld-dialog-heading">
      <span className="ld-queue-metric-icon"><Pencil aria-hidden="true"/></span>
      <div><h2 id="ld-rename-title">Rename spreadsheet</h2></div>
      <button type="button" className="ld-dialog-close" aria-label="Close rename spreadsheet" disabled={saving} onClick={onClose}><X aria-hidden="true"/></button>
    </header>
    <form onSubmit={event => {event.preventDefault(); void save();}}>
      <label>Display name<input ref={input} required maxLength={120} value={value} disabled={saving} onChange={event => setValue(event.target.value)}/></label>
      {error && <p role="alert" className="ld-error">{error}</p>}
      <footer><button className="soft" type="button" disabled={saving} onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={saving || !value.trim()}>{saving ? 'Saving…' : 'Save name'}</button></footer>
    </form>
  </dialog>;
}
