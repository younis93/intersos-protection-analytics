import {BarChart3, Download, HardDrive, Minimize2, RotateCcw, X} from 'lucide-react';
import {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {downloadQueueTotals, formatDownloadSize as size, resetDownloadQueueTotals, type QueueSizes, type QueueTotals} from './legalDownloadsApi';

const SPEED_HISTORY_MS = 30_000;
const SPEED_ANIMATION_MS = 250;
const CHART_WIDTH = 300;
const CHART_HEIGHT = 48;
const CHART_END = 294;
const CHART_BASELINE = 43;
const GAUGE_BASE_RATE = 256 * 1024;
const GAUGE_FULL_SCALE = 100 * 1024 ** 2;

function DownloadSpeed({speed, transfers, revision, connected}: {
  speed: number; transfers: number; revision: string; connected: boolean;
}) {
  const moving = connected && speed > 0;
  const [samples, setSamples] = useState<{time: number; speed: number}[]>([]);
  const [reducedMotion, setReducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const [displaySpeed, setDisplaySpeed] = useState(speed);
  const displayed = useRef(speed);
  const trace = useRef<SVGGElement>(null);

  useEffect(() => {
    const preference = window.matchMedia('(prefers-reduced-motion: reduce)');
    const update = () => setReducedMotion(preference.matches);
    preference.addEventListener('change', update);
    return () => preference.removeEventListener('change', update);
  }, []);

  useEffect(() => {
    if (!connected) return;
    const time = performance.now();
    setSamples(previous => {
      const last = previous.at(-1);
      if (last?.speed === speed && (speed === 0 || time - last.time < 750)) return previous;
      const recent = previous.filter(sample => time - sample.time <= SPEED_HISTORY_MS);
      return [...recent, {time, speed}];
    });
  }, [connected, speed, revision]);

  useEffect(() => {
    const from = displayed.current;
    if (reducedMotion || !moving || speed === from) {
      displayed.current = speed;
      setDisplaySpeed(speed);
      return;
    }
    const started = performance.now();
    let frame: number;
    const tick = (now: number) => {
      const progress = Math.max(0, Math.min(1, (now - started) / SPEED_ANIMATION_MS));
      displayed.current = Math.round(from + (speed - from) * (1 - (1 - progress) ** 3));
      setDisplaySpeed(displayed.current);
      if (progress < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [moving, reducedMotion, speed]);

  const latest = samples.at(-1);
  const previous = samples.at(-2);
  useLayoutEffect(() => {
    if (reducedMotion || !moving || !latest || !previous) return;
    const shift = (latest.time - previous.time) * CHART_END / SPEED_HISTORY_MS;
    const animation = trace.current?.animate([{transform: `translateX(${shift}px)`}, {transform: 'translateX(0)'}], {
      duration: SPEED_ANIMATION_MS,
      easing: 'ease-out',
    });
    return () => animation?.cancel();
  }, [latest, previous, moving, reducedMotion]);

  const peak = Math.max(1, ...samples.map(sample => sample.speed)) * 1.1;
  const points = latest ? samples.map(sample => ({
    x: CHART_END - (latest.time - sample.time) * CHART_END / SPEED_HISTORY_MS,
    y: CHART_BASELINE - (CHART_BASELINE - 5) * sample.speed / peak,
  })) : [];
  const line = points.map(({x, y}) => `${x},${y}`).join(' ');
  const first = points[0];
  const end = points.at(-1);
  const activeLabel = `${transfers.toLocaleString()} active ${transfers === 1 ? 'download' : 'downloads'}`;
  const visibleSpeed = moving && !reducedMotion ? displaySpeed : speed;
  const gaugeLevel = Math.min(1, Math.log1p(visibleSpeed / GAUGE_BASE_RATE) / Math.log1p(GAUGE_FULL_SCALE / GAUGE_BASE_RATE));

  return <section className="ld-indicator-card ld-speed-card" aria-label="Download speed">
    <span className="ld-queue-metric-icon">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true" focusable="false">
        <path d="M3 16a9 9 0 0 1 18 0M12 7v2M5.6 9.6l1.3 1.3m10.2 0 1.3-1.3"/>
        <line className="ld-speed-needle" x1="12" x2="12" y1="16" y2="10" transform={`rotate(${gaugeLevel * 180 - 90} 12 16)`}/>
        <circle cx="12" cy="16" r="1.2" fill="currentColor" stroke="none"/>
      </svg>
    </span>
    <div className="ld-speed-text">
      <span>Download speed</span>
      <strong aria-hidden="true">{size(visibleSpeed)}/s</strong>
      <span className="sr-only">{size(speed)}/s</span>
      <small>{!connected ? 'Last reported' : moving ? activeLabel : 'Waiting for data'}</small>
    </div>
    <div className="ld-speed-history" data-active={moving || undefined}>
      <div className="ld-speed-plot" aria-hidden="true">
        <svg viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`} preserveAspectRatio="none" focusable="false">
          <line className="ld-speed-baseline" x1="0" x2={CHART_END} y1={CHART_BASELINE} y2={CHART_BASELINE} vectorEffect="non-scaling-stroke"/>
          <g ref={trace}>
            {first && end && points.length > 1 && <>
              <polygon className="ld-speed-fill" points={`${first.x},${CHART_BASELINE} ${line} ${end.x},${CHART_BASELINE}`}/>
              <polyline className="ld-speed-line" points={line} vectorEffect="non-scaling-stroke"/>
            </>}
          </g>
        </svg>
        {moving && end && <span className="ld-speed-endpoint" style={{left: `${CHART_END / CHART_WIDTH * 100}%`, top: `${end.y / CHART_HEIGHT * 100}%`}}/>}
      </div>
      <span className="ld-speed-window">Last 30 seconds</span>
    </div>
  </section>;
}

function sizeChangePercent(original: number, change: number) {
  if (!original) return '';
  const percent = Math.abs(change / original * 100);
  return percent > 0 && percent < .1 ? '<0.1%' : `${percent.toLocaleString(undefined, {maximumFractionDigits: 1})}%`;
}

export function QueueProgress({count, completed, sizes, speed, transfers, revision, connected}: {
  count: number; completed: number; sizes: QueueSizes; speed: number; transfers: number; revision: string; connected: boolean;
}) {
  const moving = connected && transfers > 0 && speed > 0;
  if (!count) return null;
  const {downloadedBytes, completedOriginalBytes, finalBytes} = sizes;
  const change = completedOriginalBytes - finalBytes;
  const percent = sizeChangePercent(completedOriginalBytes, change);
  const savings = !completed ? 'No completed files yet' : !change ? 'No size change'
    : `${size(Math.abs(change))} ${change > 0 ? 'saved' : 'increase'}${percent ? ` · ${percent} ${change > 0 ? 'smaller' : 'larger'}` : ''}`;
  const completion = Math.floor(completed / count * 100);

  return <div className="ld-current-indicators">
    {completed > 0 && <section className="ld-indicator-card" aria-label="Current queue progress">
      <span className="ld-queue-metric-icon ld-completion-percent" aria-hidden="true">{completion || '<1'}%</span>
      <div className="ld-queue-progress-summary">
        <strong>{completed.toLocaleString()} of {count.toLocaleString()} {count === 1 ? 'file' : 'files'} completed</strong>
        <div className="ld-meter" data-active={moving || undefined}>
          <progress aria-label="Current queue completion" max={count || 1} value={completed}/>
        </div>
      </div>
    </section>}
    <section className="ld-indicator-card" aria-label="Downloaded size">
      <span className="ld-queue-metric-icon"><Download aria-hidden="true"/></span>
      <div className="ld-size-text"><span>Downloaded size</span><strong>{size(downloadedBytes)}</strong></div>
    </section>
    <section className="ld-indicator-card" aria-label="Final size">
      <span className="ld-queue-metric-icon"><HardDrive aria-hidden="true"/></span>
      <div className="ld-size-text">
        <span>Final size</span><strong>{size(finalBytes)}</strong>
        <small className={change > 0 ? 'ld-size-savings' : undefined}>{savings}</small>
      </div>
    </section>
    {transfers > 0 && <DownloadSpeed speed={speed} transfers={transfers} revision={revision} connected={connected}/>}
  </div>;
}

export function QueueTotalsDialog({onClose}: {onClose: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const resetButton = useRef<HTMLButtonElement>(null);
  const keepButton = useRef<HTMLButtonElement>(null);
  const pending = useRef(false);
  const generation = useRef(0);
  const [totals, setTotals] = useState<QueueTotals>();
  const [confirming, setConfirming] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [resetError, setResetError] = useState('');
  const [notice, setNotice] = useState('');
  useEffect(() => {
    const target = dialog.current;
    const opener = document.activeElement;
    target?.showModal();
    close.current?.focus({preventScroll: true});
    return () => {
      target?.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({preventScroll: true});
    };
  }, []);
  useEffect(() => {
    if (resetting) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function refresh() {
      const request = generation.current;
      try {
        const next = await downloadQueueTotals(controller.signal);
        if (controller.signal.aborted || request !== generation.current) return;
        setTotals(next);
        setLoadError('');
      } catch (reason) {
        if (controller.signal.aborted || request !== generation.current) return;
        setLoadError((reason as Error).message);
      }
      if (!controller.signal.aborted) timer = window.setTimeout(refresh, 1500);
    }
    void refresh();
    return () => {controller.abort(); window.clearTimeout(timer);};
  }, [resetting]);

  useEffect(() => {
    if (confirming) keepButton.current?.focus({preventScroll: true});
  }, [confirming]);

  function keepTotals() {
    setConfirming(false);
    setResetError('');
    requestAnimationFrame(() => resetButton.current?.focus({preventScroll: true}));
  }

  async function reset() {
    if (pending.current) return;
    pending.current = true;
    generation.current += 1;
    setResetting(true);
    setResetError('');
    try {
      setTotals(await resetDownloadQueueTotals());
      setNotice('Queue totals reset.');
      keepTotals();
    } catch (reason) {
      setResetError((reason as Error).message);
      requestAnimationFrame(() => keepButton.current?.focus({preventScroll: true}));
    } finally {
      pending.current = false;
      setResetting(false);
    }
  }

  const change = totals ? totals.original - totals.final : 0;
  const percentLabel = totals ? sizeChangePercent(totals.original, change) : '';
  const metrics = totals ? [
    {name: 'Downloaded', value: size(totals.downloaded), icon: Download, detail: totals.partial ? `${size(totals.partial)} from unfinished files` : 'File data received'},
    {name: change < 0 ? 'Size increase' : 'Space saved', value: size(Math.abs(change)), icon: Minimize2, detail: percentLabel && change ? `${percentLabel} ${change > 0 ? 'smaller' : 'larger'} across completed files` : change ? 'Across completed files' : 'No net size change'},
    {name: 'Final size', value: size(totals.final), icon: HardDrive, detail: 'Completed output files'},
    {name: 'Retained originals', value: size(totals.copies), icon: HardDrive, detail: 'Extra copies saved alongside output'},
  ] : [];
  const period = totals?.resetAt ? `Since ${new Date(totals.resetAt).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'})}` : 'Lifetime totals';
  return <dialog ref={dialog} className="ld-dialog ld-totals-dialog" aria-labelledby="ld-totals-title" onCancel={event => {
    event.preventDefault();
    if (!pending.current) confirming ? keepTotals() : onClose();
  }}>
    <header className="ld-dialog-heading">
      <span className="ld-queue-metric-icon"><BarChart3 aria-hidden="true"/></span>
      <div><h2 id="ld-totals-title">Queue totals</h2>{totals && <p><span className="ld-totals-period">{period}</span></p>}</div>
      <button ref={close} type="button" className="ld-dialog-close" aria-label="Close queue totals" disabled={resetting} onClick={onClose}><X aria-hidden="true"/></button>
    </header>
    {loadError && <p className="ld-error" role="alert">{loadError}</p>}
    {!totals && !loadError && <p className="ld-totals-loading" role="status"><span className="button-spinner"/>Loading queue totals…</p>}
    {totals && <>
    <dl className="ld-lifetime-metrics">{metrics.map(({name, value, detail, icon: Icon}) => <div key={name}>
      <dt><Icon aria-hidden="true"/>{name}</dt><dd><strong>{value}</strong><small>{detail}</small></dd>
    </div>)}</dl>
    <dl className="ld-lifetime-counts">
      <div><dt>Completed</dt><dd>{totals.completed.toLocaleString()}</dd></div>
      <div><dt>Failed</dt><dd>{totals.failed.toLocaleString()}</dd></div>
      <div><dt>Cancelled</dt><dd>{totals.cancelled.toLocaleString()}</dd></div>
    </dl>
    <footer className="ld-totals-footer">
      {confirming ? <div className="ld-totals-confirm">
        <strong>Reset queue totals?</strong>
        <p>Start all totals at zero, including bytes already received by active downloads. Saved files, queue entries, and history are kept.</p>
        {resetError && <p className="ld-error" role="alert">{resetError}</p>}
        <div className="ld-actions">
          <button ref={keepButton} className="soft" type="button" disabled={resetting} onClick={keepTotals}>Keep totals</button>
          <button className="ld-reset-confirm" type="button" disabled={resetting} onClick={() => void reset()}><RotateCcw aria-hidden="true"/>{resetting ? 'Resetting…' : 'Confirm reset'}</button>
        </div>
      </div> : <>
        <p role="status">{notice || 'Includes cleared queue entries.'}</p>
        <button ref={resetButton} className="soft ld-reset-trigger" type="button" onClick={() => {setNotice(''); setConfirming(true);}}><RotateCcw aria-hidden="true"/>Reset totals</button>
      </>}
    </footer>
    </>}
  </dialog>;
}
