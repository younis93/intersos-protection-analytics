import {ChevronDown, ClipboardList, Copy, MapPin, RotateCcw, Upload, Users, X} from 'lucide-react';
import {useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode} from 'react';
import {activityAges, activityIndicators, activityProjectLocations, activityRows, activityWorkbookValues, sumActivityRows, type ActivityIndicator, type ActivityInfoWorkbook, type ActivityRow} from './activityInfo';
import {getActivityInfoWorkbook, getLegalIndicators, getLegalIndicatorsMonthly, uploadActivityInfoWorkbook} from './api';
import {matchesSelection} from './filterSelection';
import {formatProjectLocationLabel} from './formatting';
import {defaultIndicatorReport} from './indicatorReportCache';
import {writeKoboClipboard} from './koboClipboard';
import {LegalSkeleton} from './LegalSkeleton';
import {AppSelect, CheckboxMultiSelect} from './SelectionControls';
import type {IndicatorReport, IndicatorSourceRecord} from './types';
import {useDebouncedValue} from './useDebouncedValue';
import './legalActivityInfo.css';

type OpenRecords = (ids:string[], count:number, title:string, records:IndicatorSourceRecord[], revision?:string) => void;
type Population = keyof typeof activityIndicators;
const monthFormat = new Intl.DateTimeFormat('en', {month:'long', year:'numeric', timeZone:'UTC'});
const formatMonth = (month:string) => monthFormat.format(new Date(`${month}-01T00:00:00Z`));
const deltaFormat = new Intl.NumberFormat('en', {signDisplay:'exceptZero'});
const workbookLocation = (row:ActivityRow) => row.code || (row.label === 'AMAL Camp' ? 'AMAL' : '');

function observeStickyHeights(container:HTMLElement, elements:[string, Element|null][]) {
  const update = () => {
    for (const [property, element] of elements) {
      container.style.setProperty(property, `${element?.getBoundingClientRect().height ?? 0}px`);
    }
  };
  update();
  const observer = new ResizeObserver(update);
  for (const [, element] of elements) if (element) observer.observe(element);
  return () => observer.disconnect();
}

interface ActivityDifference {
  location:string;
  indicator:string;
  breakdown:string;
  activity:number|null;
  platform:number;
  months:MonthDifference[];
}

interface MonthDifference {
  month:string;
  activity:number;
  platform:number;
}

type MonthlyActivityReport = {month:string; report:IndicatorReport};

interface ActivityComparison {
  workbookValue:ReturnType<typeof activityWorkbookValues>;
  monthly:{month:string; workbookValue:ReturnType<typeof activityWorkbookValues>; report:IndicatorReport}[];
  openDifference:(difference:ActivityDifference) => void;
}

interface ActivityIndicatorView {
  indicator:ActivityIndicator;
  workbookCells?: (number|null)[];
  differences?:number;
  monthDifferences?:MonthDifference[][];
}

function activitySections(report:IndicatorReport, population:Population, comparison?:ActivityComparison) {
  const {rows, available} = activityRows(report, population, population === 'refugee');
  const indicators:ActivityIndicator[] = activityIndicators[population];
  const monthly = comparison?.monthly.map(({month, workbookValue, report}) => {
    const scoped = activityRows(report, population);
    return {month, workbookValue, available:scoped.available, platformRows:new Map(scoped.rows.map(row => [workbookLocation(row), row]))};
  }) ?? [];
  let hasComparableFigures = false;
  function buildSection(row:ActivityRow, sources = [row], includeMatching = false) {
    const locations = sources.map(workbookLocation);
    const items = indicators.flatMap((indicator):ActivityIndicatorView[] => {
      if (!comparison) return [{indicator}];
      if (!available.has(indicator.id)) return includeMatching ? [{indicator}] : [];
      const platform = row.cells[indicator.id];
      const length = indicator.totalOnly ? 1 : activityAges.length * 2 + 1;
      const workbookCells = Array.from({length}, (_, column) => comparison.workbookValue(locations, indicator.code, column));
      if (workbookCells.some(value => value !== null)) hasComparableFigures = true;
      const monthDifferences = Array.from({length}, (_, column) => monthly.flatMap(entry => {
        if (!entry.available.has(indicator.id)) return [];
        const activity = entry.workbookValue(locations, indicator.code, column);
        if (activity === null || locations.some(location => !entry.platformRows.has(location))) return [];
        hasComparableFigures = true;
        const platformValue = locations.reduce((sum, location) =>
          sum + (entry.platformRows.get(location)?.cells[indicator.id]?.[column]?.value ?? 0), 0);
        return activity === platformValue ? [] : [{month:entry.month, activity, platform:platformValue}];
      }));
      const differences = workbookCells.filter((value, index) =>
        monthDifferences[index].length || (value !== null && value !== (platform?.[index]?.value ?? 0)),
      ).length;
      return differences || includeMatching ? [{indicator, workbookCells, differences, monthDifferences}] : [];
    });
    return {row, items};
  }
  const locations = rows.map(row => buildSection(row)).filter(section => section.items.length);
  const overallRow = sumActivityRows(rows, population === 'idp' ? 'IDP' : 'Refugees');
  const overall = buildSection(overallRow, rows, true);
  const regional = population === 'idp' || !rows.length ? [] : [
    {row:{...overallRow, label:'All governorates'}, items:comparison ? overall.items.filter(item => item.differences) : overall.items},
    ...['North', 'South'].map(region => {
      const sources = rows.filter(row => row.region === region);
      return buildSection(sumActivityRows(sources, region), sources);
    }),
  ].filter(section => section.items.length);
  return {locations, regional, available, indicators, overall, hasComparableFigures};
}

function ActivityDifferenceDialog({difference, onClose}:{difference:ActivityDifference; onClose:() => void}) {
  const ref = useRef<HTMLDialogElement>(null);
  const headingId = useId();
  useEffect(() => {ref.current?.showModal()}, []);
  return <dialog ref={ref} className="activity-difference-dialog" aria-labelledby={headingId} onClose={onClose}>
    <header>
      <div><h3 id={headingId}>{difference.location}</h3><p>{difference.indicator} · {difference.breakdown}</p></div>
      <button type="button" className="soft" aria-label="Close comparison" onClick={() => ref.current?.close()}><X size={16}/></button>
    </header>
    <dl>
      <div><dt>Activity Info</dt><dd>{difference.activity?.toLocaleString() ?? '—'}</dd></div>
      <div><dt>Platform</dt><dd>{difference.platform.toLocaleString()}</dd></div>
      <div><dt>Difference</dt><dd>{difference.activity === null ? '—' : deltaFormat.format(difference.platform - difference.activity)}</dd></div>
    </dl>
    {difference.months.length > 0 && <div className="activity-difference-months">
      <h4>Months with differences</h4>
      <table>
        <thead><tr><th className="no-sort" scope="col">Month</th><th className="no-sort" scope="col">Platform</th><th className="no-sort" scope="col">Activity Info</th><th className="no-sort" scope="col">Difference</th></tr></thead>
        <tbody>{difference.months.map(({month, platform, activity}) => <tr key={month}>
          <th className="no-sort" scope="row">{formatMonth(month)}</th>
          <td>{platform.toLocaleString()}</td><td>{activity.toLocaleString()}</td>
          <td>{deltaFormat.format(platform - activity)}</td>
        </tr>)}</tbody>
      </table>
    </div>}
  </dialog>;
}

function ActivityIndicatorSection({item, row, available, totalLabel, reportingMonth, revision, onOpenRecords, openDifference}:{
  item:ActivityIndicatorView;
  row:ActivityRow;
  available:boolean;
  totalLabel:string;
  reportingMonth?:string;
  revision?:string;
  onOpenRecords:OpenRecords;
  openDifference?:ActivityComparison['openDifference'];
}) {
  const headingId = useId();
  const {indicator, workbookCells, differences, monthDifferences} = item;
  const [copyStatus, setCopyStatus] = useState('');
  const cells = row.cells[indicator.id];
  const total = cells?.at(-1)?.value ?? 0;
  const cellCount = indicator.totalOnly ? 1 : activityAges.length * 2 + 1;
  const columns = Array.from({length:cellCount}, (_, index) => index);
  const columnClass = (index:number) => index === cellCount - 1
    ? 'indicator-total' : index < activityAges.length ? 'indicator-male' : 'indicator-female';

  async function copyReportingValues(trigger:HTMLButtonElement) {
    if (!reportingMonth || !indicator.code) return;
    const values = (indicator.totalOnly ? columns : columns.slice(0, -1))
      .map(index => cells?.[index]?.value ?? 0);
    try {
      await writeKoboClipboard(`ACTIVITY-INFO\t${reportingMonth}\t${indicator.code}\n${values.join('\t')}`, trigger);
      setCopyStatus('Copied');
    } catch {
      setCopyStatus('Copy failed');
    }
  }

  function comparisonRow(source:'Platform'|'Activity Info') {
    return <tr>
      <th scope="row" className="activity-comparison-source no-sort">{source}</th>
      {columns.map(index => {
        const activity = workbookCells?.[index] ?? null;
        const platform = cells?.[index]?.value ?? 0;
        const count = source === 'Platform' ? platform : activity;
        const isTotal = index === cellCount - 1;
        const months = monthDifferences?.[index] ?? [];
        const delta = activity === null ? null : platform - activity;
        if (!delta && !months.length) return <td key={index} className={columnClass(index)}>
          {count === null ? <span className="activity-check-unavailable" aria-label="No comparable Activity Info figure">—</span> : count.toLocaleString()}
        </td>;
        const breakdown = isTotal ? totalLabel : `${index < activityAges.length ? 'Male' : 'Female'}, ${activityAges[index % activityAges.length]}`;
        const description = `Activity Info: ${activity?.toLocaleString() ?? 'Unavailable'} · Platform: ${platform.toLocaleString()}` +
          (months.length ? ` · ${months.length} ${months.length === 1 ? 'month differs' : 'months differ'}` : '');
        return <td key={index} className="activity-check-difference">
          <button type="button" title={description} aria-label={`${source}, ${breakdown}. ${description}`}
            onClick={() => openDifference?.({location:row.label, indicator:indicator.label, breakdown, activity, platform, months})}>
            {count?.toLocaleString() ?? '—'}
            {source === 'Platform' && <small className="activity-difference-delta">{delta
              ? deltaFormat.format(delta) : `${months.length} ${months.length === 1 ? 'month' : 'months'}`}</small>}
          </button>
        </td>;
      })}
    </tr>;
  }

  return <details className="activity-indicator" open>
    <summary>
      <span className="activity-indicator-heading">
        {indicator.code && <span className="activity-indicator-code">{indicator.code}</span>}
        <span id={headingId} className="activity-indicator-label" aria-label={`${row.label}: ${indicator.label}`}>{indicator.label}</span>
      </span>
      <span className="activity-indicator-meta">
        {available && !openDifference && <button type="button" className="activity-summary-button activity-copy-values"
          disabled={!reportingMonth || !indicator.code} title={!reportingMonth ? 'Select one reporting month to copy figures' : undefined}
          aria-label={`Copy figures for ${indicator.label}, ${row.label}`}
          onClick={event => {
            event.stopPropagation();
            void copyReportingValues(event.currentTarget);
          }}>
          <Copy size={15} aria-hidden="true"/> <span aria-live="polite">{copyStatus || 'Copy figures'}</span>
        </button>}
        <span className="activity-indicator-count">
          <strong>{!available ? 'Unavailable' : differences ?? total.toLocaleString()}</strong>
          {available && <span>{workbookCells ? differences === 1 ? 'Difference' : 'Differences' : totalLabel}</span>}
        </span>
        <ChevronDown size={17} aria-hidden="true"/>
      </span>
    </summary>
    {available ? <div className="activity-table-scroll" role="region" aria-labelledby={headingId} tabIndex={0}>
      <table className={workbookCells ? 'activity-matrix' : 'activity-matrix activity-values-matrix'}>
        <thead>
          <tr>
            {workbookCells && <th scope="col" rowSpan={indicator.totalOnly ? 1 : 2} className="activity-comparison-source no-sort">Source</th>}
            {!indicator.totalOnly && <>
              <th scope="colgroup" colSpan={activityAges.length} className="indicator-male no-sort">Male</th>
              <th scope="colgroup" colSpan={activityAges.length} className="indicator-female no-sort">Female</th>
            </>}
            <th scope="col" rowSpan={indicator.totalOnly ? 1 : 2} className="indicator-total no-sort">{indicator.totalOnly ? 'Indicator value' : totalLabel}</th>
          </tr>
          {!indicator.totalOnly && <tr>
            {['male', 'female'].flatMap(sex => activityAges.map(age =>
              <th scope="col" aria-label={`${sex}, age ${age}`} className={`indicator-${sex} no-sort`} key={`${sex}-${age}`}>{age}</th>
            ))}
          </tr>}
        </thead>
        <tbody>{workbookCells ? <>{comparisonRow('Platform')}{comparisonRow('Activity Info')}</> : <tr>
          {columns.map(index => {
            const cell = cells?.[index];
            const count = cell?.value ?? 0;
            return <td key={index} className={`${columnClass(index)}${count === 0 ? ' activity-zero' : ''}`}>
              {cell && count > 0 && (cell.ids.length > 0 || cell.records.length > 0)
                ? <button type="button" className="indicator-value-button" onClick={() => onOpenRecords(
                  cell.ids, count, indicator.label, cell.records, revision,
                )}>{count.toLocaleString()}</button>
                : count.toLocaleString()}
            </td>;
          })}
        </tr>}</tbody>
      </table>
    </div> : <p className="activity-source-note">This indicator is unavailable in Indicator Reporting.</p>}
  </details>;
}

type ActivitySection = ReturnType<typeof activitySections>['overall'];

function ActivitySummaryDialog({title, children, onClose}:{title:string; children:ReactNode; onClose:() => void}) {
  const ref = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useEffect(() => {ref.current?.showModal()}, []);
  return <dialog ref={ref} className="activity-difference-dialog activity-summary-dialog" aria-labelledby={heading} onClose={onClose}>
    <header>
      <h3 id={heading}><ClipboardList size={19} aria-hidden="true"/> {title}</h3>
      <button className="soft" type="button" aria-label="Close summary" onClick={() => ref.current?.close()}><X size={16}/></button>
    </header>
    {children}
  </dialog>;
}

function ActivitySummaryButton({label, onOpen}:{label:string; onOpen:() => void}) {
  return <button type="button" className="activity-summary-button" aria-haspopup="dialog" aria-label={`Open ${label} summary`}
    onClick={event => {event.preventDefault(); event.stopPropagation(); onOpen()}}>
    <ClipboardList size={15} aria-hidden="true"/> Summary
  </button>;
}

function ActivitySectionCounts({section, checking}:{section:ActivitySection; checking:boolean}) {
  const items = section.items.filter(({indicator}) => section.row.cells[indicator.id]);
  if (!items.length) return null;
  const platform = items.reduce((sum, {indicator}) => sum + (section.row.cells[indicator.id].at(-1)?.value ?? 0), 0);
  const workbook = items.map(({workbookCells}) => workbookCells?.at(-1) ?? null);
  const activity = workbook.every(value => value !== null) ? workbook.reduce<number>((sum, value) => sum + (value ?? 0), 0) : null;
  return <span className="activity-section-counts" title="Sum of the indicator counts shown for this section. A person may be counted under multiple indicators.">
    {checking ? <>
      <span className="activity-section-count">Platform total <strong>{platform.toLocaleString()}</strong></span>
      <span className="activity-section-count">Activity Info total <strong>{activity?.toLocaleString() ?? '—'}</strong></span>
    </> : <span className="activity-section-count">Indicator total <strong>{platform.toLocaleString()}</strong></span>}
  </span>;
}

function ActivityTotals({section, title, totalLabel, available, openDifference}:{
  section:ActivitySection; title:string; totalLabel:string; available:Set<string>;
  openDifference?:ActivityComparison['openDifference'];
}) {
  if (!section.items.length) return null;
  return <div className="activity-totals-scroll">
    <table className={`activity-matrix activity-totals-table${openDifference ? '' : ' activity-values-matrix'}`}>
      <caption>{title} totals by indicator</caption>
      <thead><tr>
        <th scope="col" className="no-sort">Indicator</th>
        <th scope="col" className="indicator-total no-sort">{openDifference ? 'Platform' : totalLabel}</th>
        {openDifference && <>
          <th scope="col" className="indicator-total no-sort">Activity Info</th>
          <th scope="col" className="no-sort">Difference</th>
        </>}
      </tr></thead>
      <tbody>{section.items.map(({indicator, workbookCells, monthDifferences}) => {
        const platform = section.row.cells[indicator.id]?.at(-1)?.value ?? 0;
        const activity = workbookCells?.at(-1) ?? null;
        const months = monthDifferences?.at(-1) ?? [];
        const delta = activity === null ? null : platform - activity;
        const differs = Boolean(delta || months.length);
        const totalClass = differs ? 'activity-check-difference' : 'indicator-total';
        return <tr key={indicator.id}>
          <th scope="row" className="activity-total-label no-sort"><strong>{indicator.code}</strong> {indicator.label}</th>
          <td className={`${totalClass}${!openDifference && platform === 0 ? ' activity-zero' : ''}`}>{available.has(indicator.id) ? platform.toLocaleString() : '—'}</td>
          {openDifference && <>
            <td className={totalClass}>{activity?.toLocaleString() ?? '—'}</td>
            <td className={differs ? 'activity-check-difference' : undefined}>
              {differs ? <button type="button" aria-label={`View total difference for ${indicator.label}`}
                onClick={() => openDifference({location:section.row.label, indicator:indicator.label, breakdown:totalLabel, activity, platform, months})}>
                {delta ? deltaFormat.format(delta) : `${months.length} ${months.length === 1 ? 'month' : 'months'}`}
              </button> : delta === null ? '—' : '0'}
            </td>
          </>}
        </tr>;
      })}</tbody>
    </table>
  </div>;
}

function ProjectLocationTotals({section, checking}:{section:ActivitySection; checking:boolean}) {
  const totals = section.row.locationTotals;
  if (!totals?.size) return null;
  const columns = section.items.filter(({indicator}) => section.row.cells[indicator.id]);
  if (!columns.length) return null;
  return <div className="activity-totals-scroll">
    <table className={`activity-matrix activity-totals-table${checking ? '' : ' activity-values-matrix'}`}>
      <caption>{checking ? 'Platform totals by project location' : 'Project location totals'}</caption>
      <thead><tr>
        <th scope="col" className="no-sort">Project location</th>
        {columns.map(({indicator}) => <th key={indicator.id} scope="col" className="indicator-total no-sort"
          title={indicator.label} aria-label={`${indicator.code} ${indicator.label}`}>{indicator.code}</th>)}
      </tr></thead>
      <tbody>{[...totals].map(([location, counts]) => <tr key={location}>
        <th scope="row" className="activity-total-label no-sort">{formatProjectLocationLabel(location)}</th>
        {columns.map(({indicator}) => <td key={indicator.id}
          className={`indicator-total${!checking && counts[indicator.id] === 0 ? ' activity-zero' : ''}`}>
          {counts[indicator.id]?.toLocaleString() ?? '—'}
        </td>)}
      </tr>)}</tbody>
    </table>
  </div>;
}

function ActivityInfoMatrix({data, population, totalLabel, reportingMonth, revision, onOpenRecords, openDifference}:{
  data:ReturnType<typeof activitySections>; population:Population; totalLabel:string;
  revision?:string; onOpenRecords:OpenRecords; openDifference?:ActivityComparison['openDifference'];
  reportingMonth?:string;
}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [governorate, setGovernorate] = useState('');
  const [summaryDialog, setSummaryDialog] = useState<{kind:'population'}|{kind:'location'; key:string}|null>(null);
  const sectionRef = useRef<HTMLElement>(null);
  const headerRef = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    if (sectionRef.current) {
      return observeStickyHeights(sectionRef.current, [['--activity-section-height', headerRef.current]]);
    }
  }, []);
  const headingId = useId();
  const isIdp = population === 'idp';
  const {locations, regional, available, indicators} = data;
  const rowKey = (row:ActivityRow) => row.code || row.label;
  const scopedLocations = governorate ? locations.filter(({row}) => rowKey(row) === governorate) : locations;
  const filterIndicators = (section:typeof locations[number]) => ({
    ...section, items:section.items.filter(({indicator}) => matchesSelection(indicator.id, selected)),
  });
  const visibleLocations = scopedLocations.map(filterIndicators).filter(section => section.items.length);
  const visibleRegional = governorate ? [] : regional.map(filterIndicators).filter(section => section.items.length);
  const indicatorOptions = openDifference
    ? indicators.filter(indicator => [...locations, ...regional].some(section => section.items.some(item => item.indicator.id === indicator.id)))
    : indicators;
  const summary = filterIndicators(governorate ? scopedLocations[0] ?? data.overall : data.overall);
  const shownIndicatorIds = new Set(indicatorOptions.map(indicator => indicator.id));
  const visibleSummary = {...summary, items:summary.items.filter(({indicator}) =>
    shownIndicatorIds.has(indicator.id) && available.has(indicator.id))};
  const title = isIdp ? 'IDP' : 'Refugees';
  const summaryTitle = governorate ? visibleSummary.row.label : title;
  const summaryLocation = summaryDialog?.kind === 'location'
    ? visibleLocations.find(section => rowKey(section.row) === summaryDialog.key) : undefined;
  const Icon = isIdp ? MapPin : Users;
  const renderIndicators = ({row, items}:typeof locations[number]) => <div className="activity-indicators">
    {items.map(item => <ActivityIndicatorSection key={item.indicator.id}
      item={item} row={row} available={available.has(item.indicator.id)}
      totalLabel={totalLabel} reportingMonth={reportingMonth} revision={revision} onOpenRecords={onOpenRecords} openDifference={openDifference}/>)}
  </div>;
  const renderLocation = (section:typeof locations[number]) => <details key={rowKey(section.row)} className="activity-governorate" open>
    <summary className="activity-governorate-header">
      <h4>{section.row.label}</h4>
      {section.row.code && <span>{section.row.code}</span>}
      <ActivitySectionCounts section={section} checking={Boolean(openDifference)}/>
      {!isIdp && !!section.row.locationTotals?.size && <ActivitySummaryButton label={section.row.label}
        onOpen={() => setSummaryDialog({kind:'location', key:rowKey(section.row)})}/>}
      <ChevronDown size={17} aria-hidden="true"/>
    </summary>
    {renderIndicators(section)}
  </details>;

  return <section ref={sectionRef} className="activity-card" aria-labelledby={headingId}>
    <header ref={headerRef} className="activity-card-header">
      <div className="activity-card-title">
        <span className="activity-icon"><Icon size={19} aria-hidden="true"/></span>
        <div>
          <div className="activity-section-title">
            <h3 id={headingId}>{title}</h3>
            <ActivitySectionCounts section={visibleSummary} checking={Boolean(openDifference)}/>
            {!!visibleSummary.items.length && <ActivitySummaryButton label={summaryTitle}
              onOpen={() => setSummaryDialog({kind:'population'})}/>}
          </div>
          {!isIdp && <p>Governorate breakdown</p>}
        </div>
      </div>
      <div className="activity-view-selects">
        {!isIdp && <AppSelect label="Governorate" icon={MapPin} value={governorate}
          onChange={setGovernorate} searchable preserveOrder disabled={!locations.length}
          options={[[ '', 'All governorates' ], ...locations.map(({row}):[string, string] => [rowKey(row), row.label])]}/>}
        <CheckboxMultiSelect label="Indicators" values={indicatorOptions.map(indicator => indicator.id)}
          selected={selected} onChange={setSelected} preserveOrder allowExclude={false}
          formatCaption={id => {
            const indicator = indicators.find(item => item.id === id);
            return indicator?.code ? `${indicator.code} · ${indicator.label}` : indicator?.label ?? id;
          }}/>
      </div>
    </header>
    {visibleLocations.length || visibleRegional.length ? <div className="activity-governorates">
      {visibleLocations.map(renderLocation)}
      {visibleRegional.length > 0 && <details className="activity-regional-totals">
        <summary>Regional totals <ChevronDown size={17} aria-hidden="true"/></summary>
        <div className="activity-governorates">{visibleRegional.map(renderLocation)}</div>
      </details>}
    </div> : <div className="legal-empty">{openDifference ? 'No differences match the selected filters.' : `No ${title.toLowerCase()} project locations match the selected filters.`}</div>}
    {summaryDialog?.kind === 'population' && <ActivitySummaryDialog title={`${summaryTitle} summary`} onClose={() => setSummaryDialog(null)}>
      <ActivityTotals section={visibleSummary} title={summaryTitle} totalLabel={totalLabel} available={available} openDifference={openDifference}/>
    </ActivitySummaryDialog>}
    {summaryLocation && <ActivitySummaryDialog title={`${summaryLocation.row.label} project location summary`} onClose={() => setSummaryDialog(null)}>
      <ProjectLocationTotals section={summaryLocation} checking={Boolean(openDifference)}/>
    </ActivitySummaryDialog>}
  </section>;
}

function ActivityInfoResults({report, comparison, totalLabel, reportingMonth, onOpenRecords}:{
  report:IndicatorReport; comparison?:ActivityComparison; totalLabel:string; onOpenRecords:OpenRecords;
  reportingMonth?:string;
}) {
  const populations = useMemo(() => (['idp', 'refugee'] as const)
    .filter(population => report.groups.some(group => group.id === population))
    .map(population => ({population, data:activitySections(report, population, comparison)})), [report, comparison]);
  const visible = comparison ? populations.filter(({data}) => data.locations.length || data.regional.length) : populations;
  if (!visible.length) return <div className="legal-empty" role="status">
    {comparison ? populations.some(({data}) => data.hasComparableFigures)
      ? 'No differences found in the comparable figures.'
      : 'No comparable figures match the selected filters.'
      : 'No IDP or refugee activity matches the selected filters.'}
  </div>;
  return <>{visible.map(({population, data}) => <ActivityInfoMatrix key={population}
    data={data} population={population} totalLabel={totalLabel} reportingMonth={reportingMonth} revision={report.revision}
    onOpenRecords={onOpenRecords} openDifference={comparison?.openDifference}/>)}</>;
}

export default function LegalActivityInfo({revision, onOpenRecords, checking = false}:{
  revision:number; onOpenRecords:OpenRecords; checking?:boolean;
}) {
  const pageRef = useRef<HTMLElement>(null);
  const filtersRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const page = pageRef.current;
    if (!page) return;
    const tabs = page.parentElement?.querySelector(':scope > .indicator-subnav') ?? null;
    return observeStickyHeights(page, [
      ['--activity-tabs-height', tabs],
      ['--activity-filters-height', filtersRef.current],
    ]);
  }, []);
  const [options, setOptions] = useState(() => defaultIndicatorReport()?.filterOptions);
  const [selectedMonths, setSelectedMonths] = useState<string[]>([]);
  const [projects, setProjects] = useState<string[]>([]);
  const [locations, setLocations] = useState<string[]>([]);
  const [report, setReport] = useState<IndicatorReport|null>(null);
  const [monthlyReports, setMonthlyReports] = useState<MonthlyActivityReport[]>([]);
  const [optionsError, setOptionsError] = useState('');
  const [reportError, setReportError] = useState('');
  const [workbook, setWorkbook] = useState<ActivityInfoWorkbook|null>(null);
  const [workbookLoading, setWorkbookLoading] = useState(checking);
  const [workbookError, setWorkbookError] = useState('');
  const [difference, setDifference] = useState<ActivityDifference|null>(null);
  const months = useMemo(() => Array.from(new Set(options?.months ?? []))
    .filter(month => /^\d{4}-(0[1-9]|1[0-2])$/.test(month) && (!checking || workbook?.reportedMonths.includes(month)))
    .sort().reverse(), [options, workbook, checking]);
  const defaultMonth = months[0];
  const activeMonths = useMemo(() => {
    const selected = selectedMonths.filter(month => months.includes(month));
    return selected.length ? selected : defaultMonth ? [defaultMonth] : [];
  }, [months, selectedMonths, defaultMonth]);
  const hasMonths = activeMonths.length > 0;
  const totalLabel = activeMonths.length > 1 ? 'Selected months total' : 'Monthly total';
  const projectOptions = options?.projects ?? [];
  const activeProjects = useMemo(() => projects.filter(project => options?.projects.includes(project)), [options, projects]);
  const locationGroups = useMemo(() => options ? activityProjectLocations(options, activeProjects) : new Map<string, string[]>(), [activeProjects, options]);
  const locationOptions = useMemo(() => [...locationGroups.keys()], [locationGroups]);
  const selectedLocations = useMemo(() => locations.filter(location => locationGroups.has(location)), [locations, locationGroups]);
  const activeLocations = useMemo(() => [...new Set(selectedLocations.flatMap(location => locationGroups.get(location) ?? []))],
    [selectedLocations, locationGroups]);
  const query = useMemo(() => ({activeMonths, activeProjects, activeLocations, revision}), [activeMonths, activeProjects, activeLocations, revision]);
  const debounced = useDebouncedValue(query, 150);
  const [loadedQuery, setLoadedQuery] = useState<typeof query>();
  const comparison = useMemo<ActivityComparison|undefined>(() => {
    if (!workbook) return undefined;
    return {
      workbookValue:activityWorkbookValues(workbook, activeMonths),
      monthly:monthlyReports
        .filter(({month}) => activeMonths.includes(month))
        .sort((left, right) => left.month.localeCompare(right.month))
        .map(entry => ({...entry, workbookValue:activityWorkbookValues(workbook, [entry.month])})),
      openDifference:setDifference,
    };
  }, [workbook, activeMonths, monthlyReports]);

  useEffect(() => {
    if (!checking) return;
    const controller = new AbortController();
    getActivityInfoWorkbook(controller.signal)
      .then(next => {if (!controller.signal.aborted) setWorkbook(next);})
      .catch(error => {if (!controller.signal.aborted) setWorkbookError(error.message);})
      .finally(() => {if (!controller.signal.aborted) setWorkbookLoading(false);});
    return () => controller.abort();
  }, [checking]);

  async function loadWorkbook(file:File) {
    setWorkbookLoading(true);
    setWorkbookError('');
    try {
      setWorkbook(await uploadActivityInfoWorkbook(file));
      setSelectedMonths([]);
    } catch (error) {
      setWorkbookError(error instanceof Error ? error.message : 'Unable to load the Activity Info export.');
    } finally {
      setWorkbookLoading(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    getLegalIndicators([], [], [], [], [], [], controller.signal)
      .then(next => {if (!controller.signal.aborted) {setOptions(next.filterOptions); setOptionsError('');}})
      .catch(error => {if (!controller.signal.aborted) setOptionsError(error.message);});
    return () => controller.abort();
  }, [revision]);

  useEffect(() => {
    if ((checking && !workbook) || !debounced.activeMonths.length || query !== debounced) return;
    const controller = new AbortController();
    setReportError('');
    const {activeProjects, activeLocations, activeMonths} = debounced;
    const monthly = checking && activeMonths.length > 1
      ? getLegalIndicatorsMonthly(activeProjects, activeLocations, [], [], activeMonths, [], controller.signal).then(result => result.reports)
      : Promise.resolve([]);
    Promise.all([
      getLegalIndicators(activeProjects, activeLocations, [], [], activeMonths, [], controller.signal),
      monthly,
    ]).then(([next, monthReports]) => {
        if (controller.signal.aborted) return;
        setReport(next);
        setMonthlyReports(monthReports);
        setLoadedQuery(debounced);
      })
      .catch(error => {
        if (controller.signal.aborted) return;
        setReport(null);
        setReportError(error.message);
        setLoadedQuery(debounced);
      });
    return () => controller.abort();
  }, [debounced, query, checking, workbook]);

  function changeProjects(next:string[]) {
    setProjects(next);
    if (options) {
      const compatible = activityProjectLocations(options, next);
      setLocations(current => current.filter(location => compatible.has(location)));
    }
  }

  return <section ref={pageRef} className="activity-info" aria-label={checking ? 'Activity Info Checking' : 'Activity Info'}>
    {checking && <div className="activity-check-toolbar">
      <div>
        <strong>{workbook?.filename ?? 'Activity Info workbook'}</strong>
        <p>Only indicators with differences are shown. The signed difference is Platform minus Activity Info. Click a highlighted cell for details.</p>
      </div>
      <label className="activity-workbook-choice">
        <Upload size={16} aria-hidden="true"/> {workbook ? 'Replace workbook' : 'Upload workbook'}
        <input type="file" accept=".xlsx" aria-label={workbook ? 'Replace Activity Info workbook' : 'Upload Activity Info workbook'}
          disabled={workbookLoading} onChange={event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = '';
            if (file) void loadWorkbook(file);
          }}/>
      </label>
    </div>}
    {workbookError && <div className="error glass" role="alert">{workbookError}</div>}
    <div ref={filtersRef} className="activity-filters" aria-label="Activity Info filters">
      <CheckboxMultiSelect label="Months" values={months} selected={activeMonths} onChange={setSelectedMonths}
        preserveOrder allowExclude={false} showSingleSelection formatCaption={formatMonth}/>
      <CheckboxMultiSelect label="Project" values={projectOptions} selected={activeProjects} onChange={changeProjects} allowExclude={false}/>
      <CheckboxMultiSelect label="Project location" values={locationOptions} selected={selectedLocations} onChange={setLocations} allowExclude={false} preserveOrder/>
      <button type="button" className="soft activity-reset"
        disabled={activeMonths.length <= 1 && activeMonths[0] === defaultMonth && !activeProjects.length && !activeLocations.length}
        onClick={() => {setSelectedMonths([]); setProjects([]); setLocations([]);}}><RotateCcw size={15}/>Reset</button>
    </div>
    {checking && workbookLoading ? <div role="status" className="legal-empty">Loading Activity Info workbook…</div>
      : checking && !workbook ? <div className="legal-empty">Upload an Activity Info export to start comparing figures.</div>
      : optionsError ? <div className="error glass" role="alert">{optionsError}</div>
      : !options || (hasMonths && loadedQuery !== query) ? <div role="status" aria-label="Loading Activity Info"><LegalSkeleton variant="indicator"/></div>
        : reportError && hasMonths ? <div className="error glass" role="alert">{reportError}</div>
          : !hasMonths || !report ? <div className="legal-empty">{checking
            ? 'No reporting months have figures in both Activity Info and the Platform.'
            : 'No reporting months are available.'}</div>
            : <ActivityInfoResults report={report} comparison={comparison} totalLabel={totalLabel}
              reportingMonth={activeMonths.length === 1 ? activeMonths[0] : undefined} onOpenRecords={onOpenRecords}/>}
    {difference && <ActivityDifferenceDialog difference={difference} onClose={() => setDifference(null)}/>}
  </section>;
}
