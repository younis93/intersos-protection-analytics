import {CheckCircle2, ChevronDown, FolderOpen, RefreshCw, Search} from 'lucide-react';
import {useEffect, useMemo, useRef, useState} from 'react';
import {
  exportIndicatorReconciliation, getIndicatorReconciliationMetadata, getLegalIndicators,
  reconcileLegalIndicators, selectIndicatorMasterSheet, uploadIndicatorMasterWorkbook,
} from './api';
import {formatFilterMonth} from './dateFormat';
import {formatProjectLabel, formatProjectLocationLabel} from './formatting';
import {defaultIndicatorReport} from './indicatorReportCache';
import {CheckboxMultiSelect, ExcelDownloadButton} from './SelectionControls';
import {Pager} from './TableControls';
import type {IndicatorReconciliation, IndicatorReconciliationMetadata, IndicatorReconciliationRow} from './types';
import {useDebouncedValue} from './useDebouncedValue';
import {ValueTable} from './ValueTable';

const reportingSheet = 'Reporting Tool';
const pageSize = 50;
const number = new Intl.NumberFormat('en');
const signed = new Intl.NumberFormat('en', {signDisplay:'exceptZero'});
const statusLabels = {
  matched:'Matched', different:'Different', 'workbook-only':'Missing from Platform',
  'platform-only':'Missing from workbook', 'missing-workbook':'Blank in workbook',
  'incomplete-total':'Incomplete totals',
};

function IndicatorDifferences({rows, aggregateMonths, initiallyOpen}:{
  rows:IndicatorReconciliationRow[]; aggregateMonths:boolean; initiallyOpen:boolean;
}) {
  const [expanded, setExpanded] = useState(initiallyOpen);
  const [page, setPage] = useState(1);
  useEffect(() => setPage(1), [rows]);
  const headers = [...(aggregateMonths ? [] : ['Month']), 'Project / location', 'Population', 'Sex / age',
    'Platform', 'Reporting Tool', 'Difference', 'Status'];
  return <details className="report-check-indicator" open={expanded} onToggle={event => setExpanded(event.currentTarget.open)}>
    <summary>
      <h4>{rows[0].indicator}</h4>
      <span>{number.format(rows.length)} {rows.length === 1 ? 'difference' : 'differences'}</span>
      <ChevronDown size={16} aria-hidden="true"/>
    </summary>
    {expanded && <>
      <div className="legal-table-wrap indicator-reconciliation-table"><ValueTable>
        <thead><tr>{headers.map(label => <th key={label} scope="col" className="no-sort">{label}</th>)}</tr></thead>
        <tbody>{rows.slice((page - 1) * pageSize, page * pageSize).map(row =>
          <tr key={JSON.stringify([row.month,row.project,row.location,row.population,row.sex,row.ageGroup])}>
            {!aggregateMonths && <td>{formatFilterMonth(row.month)}</td>}
            <td><strong>{formatProjectLabel(row.project)}</strong><small>{formatProjectLocationLabel(row.location)}</small></td>
            <td>{row.population === 'all' ? 'All reporting populations' : row.population.replaceAll('-', ' ')}</td>
            <td>{row.sex === 'total' ? 'Total' : `${row.sex} · ${row.ageGroup}`}</td>
            <td className="indicator-reconciliation-figure">{row.platformValue === null ? '—' : number.format(row.platformValue)}</td>
            <td className="indicator-reconciliation-figure">{row.workbookValue === null ? '—' : number.format(row.workbookValue)}</td>
            <td className="indicator-reconciliation-figure">{row.variance === null ? '—' : signed.format(row.variance)}</td>
            <td><span className={`indicator-reconciliation-status ${row.status}`}>{statusLabels[row.status]}</span></td>
          </tr>)}</tbody>
      </ValueTable></div>
      {rows.length > pageSize && <Pager variant="reconciliation" page={page} total={rows.length} pageSize={pageSize} onChange={setPage}/>}
    </>}
  </details>;
}

interface DesktopWorkbookPicker {
  choose_indicator_master_workbook?: () => Promise<string|null>;
  process_indicator_master_workbook?: (path:string) => Promise<IndicatorReconciliationMetadata>;
  refresh_indicator_master_workbook?: () => Promise<IndicatorReconciliationMetadata>;
}

function workbookPicker() {
  return (window as Window & {pywebview?:{api?:DesktopWorkbookPicker}}).pywebview?.api;
}

export function IndicatorReportingCheck({projects, locations, months, revision}:{
  projects:string[]; locations:string[]; months:string[]; revision:number;
}) {
  const [metadata, setMetadata] = useState<IndicatorReconciliationMetadata|null>(null);
  const [options, setOptions] = useState(() => defaultIndicatorReport()?.filterOptions);
  const [checkProjects, setCheckProjects] = useState(projects);
  const [checkLocations, setCheckLocations] = useState(locations);
  const [checkMonths, setCheckMonths] = useState(months);
  const [importBusy, setImportBusy] = useState(false);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [aggregateMonths, setAggregateMonths] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const metadataRequest = useRef<AbortController|null>(null);

  const projectOptions = options?.projects ?? [];
  const selectedProjects = useMemo(() => checkProjects.filter(project => options?.projects.includes(project)), [checkProjects, options]);
  const locationOptions = useMemo(() => selectedProjects.length
    ? [...new Set(selectedProjects.flatMap(project => options?.locationsByProject[project] ?? []))]
    : options?.locations ?? [], [selectedProjects, options]);
  const selectedLocations = useMemo(() => checkLocations.filter(location => locationOptions.includes(location)), [checkLocations, locationOptions]);
  const monthOptions = useMemo(() => (options?.months ?? []).filter(month => metadata?.months.includes(month)).sort().reverse(), [options, metadata]);
  const selectedMonths = useMemo(() => {
    const selected = checkMonths.filter(month => monthOptions.includes(month));
    return selected.length ? selected : monthOptions.slice(0, 1);
  }, [checkMonths, monthOptions]);
  const scope = useMemo(() => ({selectedProjects, selectedLocations, selectedMonths, metadata, revision, attempt, aggregateMonths}),
    [selectedProjects, selectedLocations, selectedMonths, metadata, revision, attempt, aggregateMonths]);
  const debounced = useDebouncedValue(scope, 180);
  const [completed, setCompleted] = useState<{scope:typeof scope; result?:IndicatorReconciliation; error?:string}>();

  useEffect(() => {
    const controller = new AbortController();
    getLegalIndicators([], [], [], [], [], [], controller.signal)
      .then(report => {if (!controller.signal.aborted) setOptions(report.filterOptions)})
      .catch(error => {if (!controller.signal.aborted) setError(error.message)});
    return () => controller.abort();
  }, [revision]);

  useEffect(() => {
    const controller = new AbortController();
    metadataRequest.current = controller;
    getIndicatorReconciliationMetadata(controller.signal)
      .then(async next => {
        if (controller.signal.aborted) return;
        const selected = next.availableSheets.includes(reportingSheet) && next.sheet !== reportingSheet
          ? await selectIndicatorMasterSheet(reportingSheet) : next;
        if (!controller.signal.aborted) setMetadata(selected);
      })
      .catch(error => {if (!controller.signal.aborted) setError(error.message)});
    return () => controller.abort();
  }, []);

  const canCompare = Boolean(metadata?.ready && metadata.sheet === reportingSheet && selectedMonths.length);
  useEffect(() => {
    if (importBusy || !canCompare || scope !== debounced) return;
    const controller = new AbortController();
    reconcileLegalIndicators(debounced.selectedProjects, debounced.selectedLocations, [], debounced.selectedMonths, [], controller.signal, debounced.aggregateMonths)
      .then(result => {
        if (controller.signal.aborted) return;
        setCompleted({scope:debounced, result});
      })
      .catch(error => {
        if (!controller.signal.aborted) setCompleted({scope:debounced, error:error.message});
      });
    return () => controller.abort();
  }, [scope, debounced, canCompare, importBusy]);

  async function importWorkbook(load:() => Promise<IndicatorReconciliationMetadata|null>) {
    metadataRequest.current?.abort();
    setImportBusy(true);
    setError('');
    try {
      const next = await load();
      if (next) {
        setMetadata(next);
        setQuery('');
      }
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Unable to read the reporting workbook.');
    } finally {
      setImportBusy(false);
    }
  }

  function chooseWorkbook() {
    const picker = workbookPicker();
    if (!picker?.choose_indicator_master_workbook || !picker.process_indicator_master_workbook) {
      fileInput.current?.click();
      return;
    }
    void importWorkbook(async () => {
      const path = await picker.choose_indicator_master_workbook!();
      return path ? picker.process_indicator_master_workbook!(path) : null;
    });
  }

  async function download() {
    setError('');
    try {
      await exportIndicatorReconciliation(selectedProjects, selectedLocations, [], selectedMonths, [], aggregateMonths);
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Unable to export the reporting check.');
    }
  }

  const current = !importBusy && completed?.scope === scope ? completed : undefined;
  const result = current?.result;
  const differences = useMemo(() => result?.rows.filter(row => row.status !== 'matched') ?? [], [result]);
  const filtered = useMemo(() => {
    const term = query.trim().toLowerCase();
    return term ? differences.filter(row => [
      row.indicator, row.month, row.project, row.location, row.population, row.sex, row.ageGroup, statusLabels[row.status],
    ].some(value => value.toLowerCase().includes(term))) : differences;
  }, [differences, query]);
  const groups = useMemo(() => {
    const byIndicator = new Map<string, IndicatorReconciliationRow[]>();
    for (const row of filtered) {
      const group = byIndicator.get(row.indicatorId);
      if (group) group.push(row);
      else byIndicator.set(row.indicatorId, [row]);
    }
    return [...byIndicator];
  }, [filtered]);

  return <section className="indicator-reconciliation-page" aria-label="Reporting Tool Checking">
    <div className="glass indicator-reconciliation-source">
      <div><h2>Reporting Tool Checking</h2><p>Compare Platform figures with the Reporting Tool sheet.</p></div>
      <div className="indicator-reconciliation-file">
        <input ref={fileInput} hidden type="file" accept=".xlsx" aria-label="Import Reporting Tool workbook"
          onChange={event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = '';
            if (file) void importWorkbook(() => uploadIndicatorMasterWorkbook(file));
          }}/>
        <span>{metadata?.ready ? 'Current workbook' : 'Excel workbook'}</span>
        <strong>{metadata?.filename || 'Choose the master reporting workbook'}</strong>
        {metadata?.sheet === reportingSheet && <small>{reportingSheet}</small>}
      </div>
      <div className="indicator-reconciliation-source-actions">
        <button className="primary" type="button" disabled={importBusy} onClick={chooseWorkbook}>
          <FolderOpen/>{importBusy ? 'Reading workbook…' : metadata?.ready ? 'Replace workbook' : 'Import workbook'}
        </button>
        {metadata?.remembered && <button className="soft" type="button" disabled={importBusy} onClick={() => {
          const picker = workbookPicker();
          if (picker?.refresh_indicator_master_workbook) void importWorkbook(() => picker.refresh_indicator_master_workbook!());
          else fileInput.current?.click();
        }}><RefreshCw/>Refresh</button>}
      </div>
      <div className="indicator-reconciliation-filters">
        <CheckboxMultiSelect label="Months" values={monthOptions} selected={selectedMonths} onChange={setCheckMonths}
          preserveOrder allowExclude={false} showSingleSelection formatCaption={formatFilterMonth}/>
        <CheckboxMultiSelect label="Project" values={projectOptions} selected={selectedProjects} allowExclude={false}
          onChange={next => {
            setCheckProjects(next);
            if (next.length) setCheckLocations(previous => previous.filter(location =>
              next.some(project => options?.locationsByProject[project]?.includes(location))));
          }}/>
        <CheckboxMultiSelect label="Project location" values={locationOptions} selected={selectedLocations} onChange={setCheckLocations} allowExclude={false}/>
      </div>
      <div className="report-check-view" role="group" aria-label="Reporting period view">
        <button type="button" aria-pressed={!aggregateMonths} onClick={() => setAggregateMonths(false)}>By month</button>
        <button type="button" aria-pressed={aggregateMonths} onClick={() => setAggregateMonths(true)}>Selected months total</button>
      </div>
    </div>
    {error && <div role="alert" className="error glass">{error}</div>}
    {!importBusy && metadata?.ready && metadata.sheet !== reportingSheet &&
      <div role="alert" className="error glass">The workbook needs a worksheet named Reporting Tool.</div>}
    {!importBusy && metadata?.ready && metadata.sheet === reportingSheet && options && !selectedMonths.length &&
      <div className="legal-empty">No reporting months are available in both sources.</div>}
    {!importBusy && canCompare && !current && <div role="status" className="legal-empty">Checking the selected figures…</div>}
    {current?.error && <div role="alert" className="error glass">
      {current.error} <button type="button" className="soft" onClick={() => setAttempt(value => value + 1)}>Retry</button>
    </div>}
    {(metadata?.warnings.length ?? 0) > 0 && <details className="reconciliation-warnings">
      <summary>{metadata?.warnings.length} workbook warnings</summary>
      {metadata?.warnings.map(warning => <p key={warning}>{warning}</p>)}
    </details>}
    {result && <div className="glass indicator-reconciliation-results">
      <header>
        <div><h3>{number.format(differences.length)} {differences.length === 1 ? 'difference' : 'differences'}</h3><p>{result.months.map(formatFilterMonth).join(', ')}</p></div>
        {differences.length > 0 && <div className="indicator-reconciliation-result-actions">
          <label><Search/><input aria-label="Search differences" value={query} onChange={event => setQuery(event.target.value)}
            placeholder="Search differences"/></label>
          <ExcelDownloadButton title="Export differences to Excel" onClick={download}/>
        </div>}
      </header>
      {groups.length ? <div className="report-check-indicators">
        {groups.map(([indicator, rows], index) => <IndicatorDifferences key={indicator}
          rows={rows} aggregateMonths={aggregateMonths} initiallyOpen={index === 0 || Boolean(query.trim())}/>)}
      </div> : <div className="reconciliation-empty"><CheckCircle2/><strong>
        {differences.length ? 'No differences match this search.' : 'No differences found for the selected filters.'}
      </strong></div>}
    </div>}
  </section>;
}
