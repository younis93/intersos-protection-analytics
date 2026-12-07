
import {
FileQuestion,
X
} from "lucide-react";
import { useEffect,useRef,useState,type ReactNode } from "react";
import {
getLegalCase
} from "./api";
import { CaseTree } from './LegalCaseTree';
import { LegalSkeleton } from './LegalSkeleton';
import type { LegalMetadata } from "./types";

const normalizeCaseId = (value: unknown) => String(value ?? '').trim().replace(/^(\d+)\.0$/, '$1');

export function CaseReviewModal({ caseId, metadata, onClose, fallback, showFallbackWithCase = false }: { caseId: string; metadata?: LegalMetadata; onClose: () => void; fallback?: ReactNode; showFallbackWithCase?: boolean }) {
  const [data, setData] = useState<any>(null), [error, setError] = useState("");
  const exact = fallback !== undefined;
  const lookup = exact ? !!metadata?.availability.beneficiaries : !!metadata;
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const element = dialog.current;
    const trigger = document.activeElement;
    element?.showModal();
    closeButton.current?.focus({preventScroll: true});
    return () => {
      element?.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({preventScroll: true});
    };
  }, [caseId]);
  useEffect(() => {
    if (!lookup) return;
    const controller = new AbortController();
    setData(null);setError("");
    getLegalCase(exact ? '' : caseId, {}, exact ? {caseIds: [caseId]} : {}, controller.signal).then(next => {if(!controller.signal.aborted)setData(next)}).catch((reason) => {
      if (reason.name !== "AbortError") setError(reason.message || "Unable to open this case.");
    });
    return () => controller.abort();
  }, [caseId, exact, lookup]);
  const item = fallback ? data?.cases?.find((candidate: {beneficiary?: Record<string, unknown>}) => normalizeCaseId(candidate.beneficiary?.['Case ID']) === normalizeCaseId(caseId)) : data?.cases?.[0];
  return <dialog ref={dialog} className="case-review-modal" aria-modal="true" aria-label={`Case ${caseId}`} onCancel={event => {
    event.preventDefault();
    onClose();
  }}>
    <button className="case-modal-backdrop" aria-label="Close case" tabIndex={-1} onClick={onClose} />
    <section className="case-modal-panel">
      <header><div><span className="eyebrow">CASE REVIEW</span><h2 data-copy-value={caseId} title="Click to copy Case ID">Case {caseId}</h2></div><button ref={closeButton} className="soft" onClick={onClose} aria-label="Close case review" title="Close"><X /></button></header>
      <div className="case-modal-scroll">
        {error && <div className="error">{error}</div>}
        {lookup && !data && !error ? <LegalSkeleton variant="cases" /> : item && metadata ? <><CaseTree item={item} metadata={metadata} showBeneficiary />{showFallbackWithCase && fallback}</> : fallback ?? <div className="legal-empty"><FileQuestion /><h3>Case not found</h3></div>}
      </div>
    </section>
  </dialog>;
}
