import {findIndicatorItem} from './indicatorCopy';
import type {IndicatorReport, IndicatorSourceRecord} from './types';

export const activityIndicators = {
  idp: [
    {id:'civil-counselling', code:'IND26-26', label:'# of persons receiving legal counselling for civil documentation'},
    {id:'civil-representation', code:'IND26-27', label:'# of persons receiving legal representation for civil documentation'},
    {id:'uid-secured', code:'IND26-28', label:'# of persons who received UIDs'},
    {id:'secured-civil-documentation', code:'IND26-29', label:'# of secured civil documentation', totalOnly:true},
  ],
  refugee: [
    {id:'06-1-1-legal-assistance', code:'IND26-08', label:'06.1.1 Number of people who received legal assistance'},
    {id:'deported', code:'IND26-15', label:'# of persons deported from detention (with immigration related charges)'},
    {id:'detention-immigration', code:'IND26-16', label:'# of persons identified in detention (with immigration related charges)'},
    {id:'legal-counselling', code:'IND26-18', label:'# of persons provided with legal counselling'},
    {id:'legal-representation', code:'IND26-19', label:'# of persons provided with legal representation'},
    {id:'released-immigration', code:'IND26-20', label:'# of persons successfully released from detention based on intervention (with immigration related charges)'},
  ],
} satisfies Record<string, ActivityIndicator[]>;

export interface ActivityIndicator {
  id: string;
  code?: string;
  label: string;
  totalOnly?: boolean;
}

const governorates = [
  ['IQG01', 'Al-Anbar', 'anbar'],
  ['IQG02', 'Al-Basrah', 'basra'],
  ['IQG03', 'Al-Muthanna', 'almuthanna'],
  ['IQG04', 'Al-Najaf', 'najaf'],
  ['IQG05', 'Al-Qadissiya', 'alqadisiyyah'],
  ['IQG06', 'Sulaymaniyah', 'suli', 'North'],
  ['IQG07', 'Babil', 'babil'],
  ['IQG08', 'Baghdad', 'baghdad'],
  ['IQG10', 'Diyala', 'diyala'],
  ['IQG11', 'Erbil', 'erbil', 'North'],
  ['IQG12', 'Kerbala', 'karbala'],
  ['IQG13', 'Kirkuk', 'kirkuk', 'North'],
  ['IQG14', 'Maysan', 'maysan'],
  ['IQG15', 'Ninewa', 'ninewa', 'North'],
  ['IQG16', 'Salah Al-Din', 'salahaldin'],
  ['IQG17', 'Thi Qar', 'dhiqar'],
  ['IQG18', 'Wassit', 'wassit'],
];

function activityLocationKey(project: string, location: string) {
  // The page combines Erbil and Sulaymaniyah project locations by governorate.
  const projectArea = project.split(' - ').at(-1)?.toLowerCase();
  if (projectArea === 'erbil' || projectArea === 'suli') return projectArea;
  return location.toLowerCase().replace(/[^a-z]/g, '');
}

function activityLocationLabel(key: string, location: string) {
  if (key === 'erbil') return 'Erbil';
  if (key === 'suli') return 'Sulaymaniyah';
  return location;
}

export function activityProjectLocations(options: IndicatorReport['filterOptions'], projects: string[]) {
  const order = new Map(['amalcamp', ...governorates.map(([, , key]) => key)].map((key, index) => [key, index]));
  const groups = new Map<string, {rank:number; locations:string[]}>();
  const assigned = new Set<string>();
  function add(project:string, location:string) {
    const key = activityLocationKey(project, location);
    const label = activityLocationLabel(key, location);
    const group = groups.get(label) ?? {rank:order.get(key) ?? order.size, locations:[]};
    if (!group.locations.includes(location)) group.locations.push(location);
    groups.set(label, group);
    assigned.add(location);
  }
  for (const project of projects.length ? projects : options.projects) {
    for (const location of options.locationsByProject[project] ?? []) {
      add(project, location);
    }
  }
  if (!projects.length) {
    for (const location of options.locations) {
      if (!assigned.has(location)) add('', location);
    }
  }
  return new Map([...groups].sort((left, right) => left[1].rank - right[1].rank)
    .map(([label, group]) => [label, group.locations]));
}

export const activityAges = ['0–4', '5–11', '12–17', '18–59', '60+'];
const ageBands = [['00-04'], ['05-11'], ['12-17'], ['18-39', '40-59'], ['60+']];

export interface ActivityCell {
  value: number;
  ids: string[];
  records: IndicatorSourceRecord[];
}
export interface ActivityRow {
  code: string;
  label: string;
  region?: string;
  cells: Record<string, ActivityCell[]>;
  locationTotals?: Map<string, Record<string, number>>;
}

export interface ActivityInfoWorkbook {
  filename:string;
  months:string[];
  reportedMonths:string[];
  rows:{month:string; location:string; indicator:string; values:(number|null)[]}[];
}

export function activityWorkbookValues(workbook: ActivityInfoWorkbook, months: string[]) {
  const rows = new Map(workbook.rows.map(row => [`${row.month}/${row.location}/${row.indicator}`, row.values]));
  return (locations: string[], indicator: string | undefined, column: number): number | null => {
    if (!indicator || !locations.length || !months.length) return null;
    let total = 0;
    for (const month of months) {
      for (const location of locations) {
        const value = rows.get(`${month}/${location}/${indicator}`)?.[column];
        if (value == null) return null;
        total += value;
      }
    }
    return total;
  };
}

const emptyCell = (): ActivityCell => ({value:0, ids:[], records:[]});
function addCell(target: ActivityCell, source: ActivityCell) {
  target.value += source.value;
  target.ids.push(...source.ids);
  target.records.push(...source.records);
}

export function activityRows(report: IndicatorReport, population: keyof typeof activityIndicators, includeLocationTotals = false) {
  const dimensions = population === 'idp' ? [['', 'AMAL Camp', 'amal']] : governorates;
  const rows = new Map<string, ActivityRow>();
  const items: ActivityIndicator[] = activityIndicators[population];
  const available = new Set<string>();
  const ageColumns = [0, report.ageGroups.length].flatMap(offset => ageBands.map(band =>
    band.map(age => report.ageGroups.indexOf(age)).filter(index => index >= 0).map(index => offset + index),
  ));

  for (const indicator of items) {
    const item = findIndicatorItem(report, indicator.id);
    if (!item) continue;
    available.add(indicator.id);
    const columns = indicator.totalOnly ? [] : ageColumns;
    for (const section of item.sections) {
      for (const row of section.rows) {
        const key = population === 'idp' ? 'amal' : activityLocationKey(row.project, row.location);
        if (!rows.has(key)) {
          const dimension = dimensions.find(dimension => dimension[2] === key);
          const [code, label, , region] = dimension ?? ['', row.location];
          rows.set(key, {code, label, region:population === 'refugee' && dimension ? region ?? 'South' : undefined, cells:{}});
        }
        const activityRow = rows.get(key)!;
        const cells = activityRow.cells;
        const totalIndex = report.ageGroups.length * 2;
        if (includeLocationTotals) {
          const totals = activityRow.locationTotals ??= new Map();
          const label = activityLocationLabel(key, row.location);
          const location = totals.get(label) ?? {};
          location[indicator.id] = (location[indicator.id] ?? 0) + (row.values[totalIndex] ?? 0);
          totals.set(label, location);
        }
        const groups = [...columns, [totalIndex]];
        const target = cells[indicator.id] ??= groups.map(emptyCell);
        groups.forEach((indexes, column) => {
          for (const index of indexes) addCell(target[column], {
            value:row.values[index] ?? 0,
            ids:row.beneficiaryIds?.[index] ?? [],
            records:row.sourceRecords?.[index] ?? [],
          });
        });
      }
    }
  }

  const ordered = dimensions.flatMap(([, , key]) => {
    const row = rows.get(key);
    if (!row) return [];
    rows.delete(key);
    return [row];
  });
  return {rows:[...ordered, ...rows.values()], available};
}

export function sumActivityRows(rows: ActivityRow[], label: string): ActivityRow {
  const cells: ActivityRow['cells'] = {};
  for (const row of rows) {
    for (const [id, values] of Object.entries(row.cells)) {
      const totals = cells[id] ??= values.map(emptyCell);
      values.forEach((cell, index) => addCell(totals[index], cell));
    }
  }
  return {code:'', label, cells};
}
