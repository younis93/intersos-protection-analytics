import {projectResponseError} from './projectProtection';
import {legalFetch as fetch, setLegalRevision} from "./legalQueryCache";
import {defaultIndicatorReport,indicatorReportGeneration,retainDefaultIndicatorReport} from './indicatorReportCache';
import {legalExportMonth,legalProjectFilename} from './legalProjectBackup';
import type {OverviewFilters, LegalOverviewResult} from "./types";
import type {ActivityInfoWorkbook} from "./activityInfo";

const overviewBody=(selection:OverviewFilters)=>JSON.stringify({...selection,filters:Object.fromEntries(Object.entries(selection.filters).filter(([,values])=>values.length))});
export const getLegalOverview = (filters:OverviewFilters, signal?:AbortSignal) =>
  fetch(`${API}/legal/overview`, {method:"POST",headers:{"Content-Type":"application/json"},body:overviewBody(filters),signal}).then(parse<LegalOverviewResult>);
export const getLegalOverviewFilters = (filters:OverviewFilters, signal?:AbortSignal) =>
  fetch(`${API}/legal/overview-filters`, {method:"POST",headers:{"Content-Type":"application/json"},body:overviewBody(filters),signal}).then(parse<Pick<LegalOverviewResult,"filterOptions">>);
import type {
  Dashboard,
  ExplorerFilter,
  ExplorerResult,
  Filters,
  LegalExplorerResult,
  LegalMetadata,
  LegalAnalyticsDashboard,
  IndicatorReport,
  IndicatorReconciliation,
  IndicatorReconciliationMetadata,
  LegalReview,
  DuplicateExclusion,
  Metadata,
  QualityRow,
  StudioResult,
  UpdateCheck,
  UpdateStatus,
} from "./types";
export const API = import.meta.env.DEV ? "http://127.0.0.1:8000/api" : "/api";
async function parse<T>(r: Response): Promise<T> {
  if (!r.ok) {
    const x = await r.json().catch(() => ({ detail: r.statusText }));
    throw new Error(x.detail || "Request failed");
  }
  const data = await r.json();
  if (data && typeof data === "object" && "ready" in data && "availability" in data) setLegalRevision(data.revision || null);
  return data;
}
export const getMetadata = () =>
  fetch(`${API}/metadata`, { cache: "no-store" }).then(parse<Metadata>);
export const getQuality = () =>
  fetch(`${API}/quality`, { cache: "no-store" }).then(
    parse<{ rows: QualityRow[]; source: string; loadedAt: string }>,
  );
export const getDashboard = (page: string, filters: Filters, measure: string) =>
  fetch(`${API}/dashboard/${page}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filters, measure, defaultYtd: false }),
  }).then(parse<Dashboard>);
export const uploadWorkbook = async (
  file: File,
  onProgress?: (percent: number) => void,
) => {
  const body = new FormData();
  body.append("file", file);
  let progress = 4;
  onProgress?.(progress);
  const timer = window.setInterval(() => {
    progress = Math.min(
      progress + (progress < 70 ? 7 : progress < 90 ? 3 : 1),
      95,
    );
    onProgress?.(progress);
  }, 450);
  try {
    const result = await fetch(`${API}/upload`, { method: "POST", body }).then(
      parse<Metadata>,
    );
    onProgress?.(100);
    return result;
  } finally {
    window.clearInterval(timer);
  }
};
export const exportUrl = (page: string, filters: Filters) =>
  `${API}/export/${page}?filters=${encodeURIComponent(JSON.stringify(filters))}&default_ytd=false`;
export const getStudio = (
  page: string,
  rowDimension: string,
  columnDimension: string,
  filters: Filters,
  measure: string,
  signal?: AbortSignal,
  _secondColumnDimension?: string,
) =>
  fetch(`${API}/studio`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      page,
      rowDimension,
      columnDimension: columnDimension || null,
      filters,
      measure,
      defaultYtd: false,
    }),
    signal,
  }).then(parse<StudioResult>);
export const getLegalStudio = (dataset:string,rowDimension:string,columnDimension:string,filters:Filters,measure:string,signal?:AbortSignal,secondColumnDimension="") => fetch(`${API}/legal/studio`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({dataset,rowDimension,columnDimension,secondColumnDimension,filters,measure}),signal}).then(parse<StudioResult>);
export const getLegalAnalyticsDashboard = ({columnFilters=[],...query}:{dataset:string;filters:Filters;search:string;page:number;pageSize:number;sortColumn:string;sortDirection:"asc"|"desc";columnFilters?:import('./columnFilters').ColumnFilter[]},signal?:AbortSignal) => fetch(`${API}/legal/analytics-dashboard`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...query,...(columnFilters.length?{columnFilters}:{})}),signal}).then(parse<LegalAnalyticsDashboard>);
export interface ExplorerQuery {
  sheetId: string;
  search: string;
  filters: ExplorerFilter[];
  sortColumn: string | null;
  sortDirection: "asc" | "desc";
  page: number;
  pageSize: number;
  columns: string[];
}
export const getExplorer = (query: ExplorerQuery, signal?: AbortSignal) =>
  fetch(`${API}/data-explorer/query`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(query),
    signal,
  }).then(parse<ExplorerResult>);
export const exportExplorer = async (
  format: "csv" | "xlsx",
  query: ExplorerQuery,
  signal?: AbortSignal,
) => {
  const response = await fetch(`${API}/data-explorer/export/${format}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(query),
    signal,
  });
  if (!response.ok) {
    const issue = await response
      .json()
      .catch(() => ({ detail: response.statusText }));
    throw new Error(issue.detail || "Export failed");
  }
  const blob = await response.blob();
  const disposition = response.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="?([^";]+)"?/i);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = match?.[1] || `filtered-data.${format}`;
  link.click();
  URL.revokeObjectURL(url);
};
export const downloadExcelUrl = async (url:string, fallbackFilename="export.xlsx") => {
  const response=await fetch(url);
  if(!response.ok)throw new Error(await response.text()||"Excel export failed");
  const disposition=response.headers.get("Content-Disposition")||"",match=disposition.match(/filename="?([^";]+)"?/i),blobUrl=URL.createObjectURL(await response.blob()),link=document.createElement("a");
  const filename=(match?.[1]||fallbackFilename).trim();link.href=blobUrl;link.download=/\.xlsx$/i.test(filename)?filename:`${filename}.xlsx`;document.body.appendChild(link);link.click();link.remove();window.setTimeout(()=>URL.revokeObjectURL(blobUrl),1500);
};
export const checkForUpdates = async () => {
  const signal = AbortSignal.timeout(20_000);
  try {
    const response = await fetch(`${API}/update/check`, { cache: "no-store", signal });
    const info = await parse<UpdateCheck>(response);
    if (!info || typeof info.enabled !== "boolean" || typeof info.available !== "boolean"
      || typeof info.currentVersion !== "string" || (info.available && !info.latestVersion)) {
      throw new Error("Invalid update check response");
    }
    // Older backends include raw exception text in this field.
    if (!info.checkFailed && info.message?.startsWith("Unable to check for updates")) {
      return {
        ...info,
        available: false,
        checkFailed: true,
        message: "The app couldn’t reach GitHub. Check your internet connection and try again.",
      };
    }
    return info;
  } catch {
    throw new Error(signal.aborted
      ? "The update check timed out. Check your internet connection and try again."
      : "The app couldn’t get update information. Try again in a moment.");
  }
};
export const getUpdateStatus = () =>
  fetch(`${API}/update/status`, { cache: "no-store" }).then(
    parse<UpdateStatus>,
  );
export const installUpdate = () =>
  fetch(`${API}/update/install`, { method: "POST" }).then(parse<UpdateStatus>);
export const getLegalMetadata = (signal?: AbortSignal) =>
  fetch(`${API}/legal/metadata`, { cache: "no-store", signal }).then(
    parse<LegalMetadata>,
  );
export const getLegalDeportationDashboard = (filters:Filters={},signal?:AbortSignal,search="") => fetch(`${API}/legal/deportation-dashboard`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({dataset:"deportationrecords",filters,search}),signal}).then(parse<Dashboard>);
export const getLegalIndicators = (projects:string[],projectLocations:string[],years:string[],quarters:string[],months:string[],communityTypes:string[]=[],signal?:AbortSignal) => {
  if(signal?.aborted)return Promise.reject(new DOMException('Request superseded','AbortError'));
  const unfiltered=[projects,projectLocations,years,quarters,months,communityTypes].every(values=>!values.length);
  const ready=unfiltered?defaultIndicatorReport():null;
  if(ready)return Promise.resolve(ready);
  const generation=indicatorReportGeneration();
  return fetch(`${API}/legal/indicators`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(Object.fromEntries(Object.entries({projects,projectLocations,years,quarters,months,communityTypes}).map(([key, values])=>[key,[...new Set(values)].sort()]))),signal}).then(parse<IndicatorReport>).then(next=>{
    if(signal?.aborted)throw new DOMException('Request superseded','AbortError');
    if(unfiltered)retainDefaultIndicatorReport(next,generation);
    return next;
  });
};
const ACTIVITY_INFO_WORKBOOK_PATH = '/legal/indicators/activity-info/workbook';
export const getActivityInfoWorkbook = (signal?:AbortSignal) =>
  fetch(`${API}${ACTIVITY_INFO_WORKBOOK_PATH}`, {signal, cache:'no-store'}).then(parse<ActivityInfoWorkbook|null>);
export function uploadActivityInfoWorkbook(file:File) {
  const body = new FormData();
  body.append('file',file);
  return fetch(`${API}${ACTIVITY_INFO_WORKBOOK_PATH}`, {method:'POST',body}).then(parse<ActivityInfoWorkbook>);
}
export const exportIndicatorSourceRecords = async (revision:string,records:import('./types').IndicatorSourceRecord[]) => {
  const response=await fetch(`${API}/legal/indicators/records-export`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({revision,records})});
  if(!response.ok){const issue=await response.json().catch(()=>({detail:response.statusText}));throw new Error(typeof issue.detail==="string"?issue.detail:"Unable to export source records. Refresh Indicator Reporting and try again.")}
  const url=URL.createObjectURL(await response.blob()),link=document.createElement("a");link.href=url;link.download="indicator-source-records.xlsx";link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1500);
};
export const getLegalIndicatorsMonthly = (projects:string[],projectLocations:string[],years:string[],quarters:string[],months:string[],communityTypes:string[]=[],signal?:AbortSignal) =>
  fetch(`${API}/legal/indicators/monthly`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(Object.fromEntries(Object.entries({projects,projectLocations,years,quarters,months,communityTypes}).map(([key,values])=>[key,[...new Set(values)].sort()]))),signal}).then(parse<{months:string[];reports:{month:string;report:IndicatorReport}[]}>);
export const exportLegalDetention = async (search:string,filters:Record<string,string[]>,sortColumn:string,sortDirection:"asc"|"desc",columnFilters:import("./columnFilters").ColumnFilter[]=[]) => {
  const response=await fetch(`${API}/legal/detention/export`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({search,filters,sortColumn,sortDirection,...(columnFilters.length?{columnFilters}:{})})});
  if(!response.ok)throw new Error(await response.text()||"Could not export detention table data.");
  const url=URL.createObjectURL(await response.blob()),link=document.createElement("a");
  link.href=url;link.download="detention-cases.xlsx";document.body.appendChild(link);link.click();link.remove();window.setTimeout(()=>URL.revokeObjectURL(url),2000);
};
export const exportLegalIndicators = async (projects:string[],projectLocations:string[],years:string[],quarters:string[],months:string[],communityTypes:string[]=[]) => {
  const response=await fetch(`${API}/legal/indicators/export`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({projects,projectLocations,years,quarters,months,communityTypes})});
  if(!response.ok)throw new Error(await response.text()||"Unable to export indicator report");
  const url=URL.createObjectURL(await response.blob()),link=document.createElement("a");
  link.href=url;link.download="professional-indicator-report.xlsx";link.style.display="none";document.body.appendChild(link);link.click();link.remove();window.setTimeout(()=>URL.revokeObjectURL(url),2000);
};
export const exportLegalNarrative = async (projects:string[],projectLocations:string[],years:string[],quarters:string[],months:string[],communityTypes:string[]=[]) => {
  const response=await fetch(`${API}/legal/indicators/narrative-export`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({projects,projectLocations,years,quarters,months,communityTypes})});
  if(!response.ok)throw new Error(await response.text()||"Unable to export narrative report");
  const url=URL.createObjectURL(await response.blob()),link=document.createElement("a");link.href=url;link.download="indicator-narrative-report.xlsx";link.click();URL.revokeObjectURL(url);
};
const indicatorReconciliationBody=(projects:string[],projectLocations:string[],quarters:string[],months:string[],communityTypes:string[],aggregateMonths:boolean)=>({projects,projectLocations,years:[],quarters,months,communityTypes,differencesOnly:true,aggregateMonths});
export const getIndicatorReconciliationMetadata=(signal?:AbortSignal)=>fetch(`${API}/legal/indicators/reconciliation/metadata`,{cache:"no-store",signal}).then(parse<IndicatorReconciliationMetadata>);
export const uploadIndicatorMasterWorkbook=(file:File)=>{const body=new FormData();body.append("file",file);return fetch(`${API}/legal/indicators/reconciliation/import`,{method:"POST",body}).then(parse<IndicatorReconciliationMetadata>)};
export const selectIndicatorMasterSheet=(sheet:string)=>fetch(`${API}/legal/indicators/reconciliation/sheet?sheet=${encodeURIComponent(sheet)}`,{method:"POST"}).then(parse<IndicatorReconciliationMetadata>);
export const reconcileLegalIndicators=(projects:string[],projectLocations:string[],quarters:string[],months:string[],communityTypes:string[]=[],signal?:AbortSignal,aggregateMonths=false)=>fetch(`${API}/legal/indicators/reconciliation`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(indicatorReconciliationBody(projects,projectLocations,quarters,months,communityTypes,aggregateMonths)),signal}).then(parse<IndicatorReconciliation>);
export const exportIndicatorReconciliation=async(projects:string[],projectLocations:string[],quarters:string[],months:string[],communityTypes:string[]=[],aggregateMonths=false)=>{const response=await fetch(`${API}/legal/indicators/reconciliation/export`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(indicatorReconciliationBody(projects,projectLocations,quarters,months,communityTypes,aggregateMonths))});if(!response.ok){const issue=await response.json().catch(()=>({detail:response.statusText}));throw new Error(issue.detail||"Unable to export the reporting check")};const url=URL.createObjectURL(await response.blob()),link=document.createElement("a");link.href=url;link.download="indicator-reporting-check.xlsx";link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1500)};
const uploadLegalSource = async (
  files: File[],
  onProgress?: (status: {
    phase: "uploading" | "processing";
    percent: number | null;
  }) => void,
  operationId?:string,
  signal?:AbortSignal,
  project=false,
  password?:string,
) => {
  const body = new FormData();
  if(project&&password!==undefined)body.append('password',password);
  files.forEach((file) => body.append(project?"file":"files", file));
  return new Promise<LegalMetadata>((resolve, reject) => {
    const request = new XMLHttpRequest();
    const abort=()=>request.abort();
    const cleanup=()=>signal?.removeEventListener('abort',abort);
    request.onloadend=cleanup;
    request.onabort=()=>reject(new DOMException('Import cancelled','AbortError'));
    if(signal?.aborted){reject(new DOMException('Import cancelled','AbortError'));return;}
    request.open("POST", `${API}/legal/${project?'backups/restore':'upload'}${operationId?"?operationId="+encodeURIComponent(operationId):""}`);
    onProgress?.({ phase: "uploading", percent: 0 });
    request.upload.onprogress = (event) => {
      if (!event.lengthComputable) return;
      onProgress?.({
        phase: "uploading",
        percent: Math.min(100, Math.round((event.loaded / event.total) * 100)),
      });
    };
    request.upload.onload = () =>
      onProgress?.({ phase: "processing", percent: null });
    request.onerror = () =>
      reject(new Error(project?"Unable to upload the project ZIP.":"Unable to upload the selected folder."));
    request.onload = () => {
      if(signal?.aborted){reject(new DOMException('Import cancelled','AbortError'));return;}
      let payload: any;
      try {
        payload = JSON.parse(request.responseText || "{}");
      } catch {
        payload = {};
      }
      if (request.status >= 200 && request.status < 300) {
        setLegalRevision(payload.revision || null);
        resolve(payload as LegalMetadata);
      } else {
        reject(
          project?projectResponseError(payload.detail,"Unable to import project."):new Error(payload.detail || request.statusText || "Folder upload failed"),
        );
      }
    };
    signal?.addEventListener('abort',abort,{once:true});
    request.send(body);
  });
};
export const uploadLegalFolder=(files:File[],onProgress?:Parameters<typeof uploadLegalSource>[1],operationId?:string,signal?:AbortSignal)=>uploadLegalSource(files,onProgress,operationId,signal);
export const importLegalProject=(file:File,onProgress?:Parameters<typeof uploadLegalSource>[1],operationId?:string,signal?:AbortSignal,password?:string)=>uploadLegalSource([file],onProgress,operationId,signal,true,password);
export const exportLegalProject=async(password?:string)=>{
  const date=new Date();
  const response=await fetch(`${API}/legal/backup?exportMonth=${encodeURIComponent(legalExportMonth(date))}`,{cache:'no-store',method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password})});
  if(!response.ok){const issue=await response.json().catch(()=>({detail:'Unable to export project.'}));throw projectResponseError(issue.detail,'Unable to export project.');}
  const url=URL.createObjectURL(await response.blob()),link=document.createElement('a');
  link.href=url;link.download=legalProjectFilename(date).replace(/\.zip$/,password===undefined?'.zip':'.intersos');document.body.appendChild(link);link.click();link.remove();window.setTimeout(()=>URL.revokeObjectURL(url),1500);
};
export const getLegalReview = (
  dataset: string,
  search: string,
  rule: string,
  page: number,
  filters: Record<string, string> = {},
  comparisonMonth = "",
  nameCompareChars = 15,
  allowNameVariations = false,
  exactMatchesOnly = false,
  signal?: AbortSignal,
  fieldFilters: Record<string,string[]> = {},
) =>
  fetch(`${API}/legal/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      dataset,
      search,
      rule,
      page,
      // Review findings are displayed as one complete table, without paging.
      pageSize: 5000,
      nameCompareChars,
      allowNameVariations,
      exactMatchesOnly,
      ...filters,
      filters: fieldFilters,
      comparisonMonth,
    }),
    signal,
  }).then(async response=>{
    const first=await parse<LegalReview>(response);
    if(!rule||page!==1||!first.rows||first.total<=first.rows.length)return first;
    const rows=[...first.rows];
    for(let nextPage=2;nextPage<=Math.ceil(first.total/5000);nextPage++){
      const next=await getLegalReview(dataset,search,rule,nextPage,filters,comparisonMonth,nameCompareChars,allowNameVariations,exactMatchesOnly,signal,fieldFilters);
      rows.push(...next.rows);
    }
    return {...first,rows};
  });
export const legalReviewExportUrl = (
  dataset: string,
  comparisonMonth = "",
  nameCompareChars = 15,
  allowNameVariations = false,
  exactMatchesOnly = false,
  rules: string[] = [],
  filters: Record<string, string> = {},
  search = "",
  ignoreCourtVerdictRules: string[] = [],
  fieldFilters: Record<string,string[]> = {},
) =>
  `${API}/legal/review-export/${dataset}?comparison_month=${encodeURIComponent(comparisonMonth)}&name_compare_chars=${nameCompareChars}&allow_name_variations=${allowNameVariations}&exact_matches_only=${exactMatchesOnly}&rules=${encodeURIComponent(rules.join(","))}&severity=${encodeURIComponent(filters.severity || "")}&lawyer=${encodeURIComponent(filters.lawyer || "")}&project=${encodeURIComponent(filters.project || "")}&location=${encodeURIComponent(filters.location || "")}&date=${encodeURIComponent(filters.date || "")}&search=${encodeURIComponent(search)}&ignore_court_verdict_rules=${encodeURIComponent(ignoreCourtVerdictRules.join(","))}&filters=${encodeURIComponent(JSON.stringify(fieldFilters))}`;
export const getDuplicateExclusions = () =>
  fetch(`${API}/legal/duplicate-exclusions`, { cache: "no-store" }).then(parse<{rows: DuplicateExclusion[]; count: number}>);
export const claimDuplicateRecheckNotice = (dataset: string, pendingSince: string, previouslySeen: boolean) =>
  fetch(`${API}/legal/duplicate-exclusions/recheck-notice`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ dataset, pendingSince, previouslySeen }),
  }).then(parse<{show: boolean}>);
export const createDuplicateExclusion = (record: Pick<DuplicateExclusion, "caseId" | "rule" | "name" | "project" | "source"> & Partial<Pick<DuplicateExclusion,"dataset"|"identifierType"|"identifierValue"|"duplicateContext">>) =>
  fetch(`${API}/legal/duplicate-exclusions`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(record) }).then(parse<{rows: DuplicateExclusion[]; count: number}>);
export const createDuplicateExclusionsBulk = (records: Array<Pick<DuplicateExclusion, "caseId" | "rule" | "name" | "project" | "source"> & Partial<Pick<DuplicateExclusion,"dataset"|"identifierType"|"identifierValue"|"duplicateContext">>>) =>
  fetch(`${API}/legal/duplicate-exclusions/bulk`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ records }) }).then(parse<{created:number; duplicates:number; rows: DuplicateExclusion[]; count: number}>);
export const restoreDuplicateExclusion = (caseId: string, rule: string, dataset="", identifierType="") =>
  fetch(`${API}/legal/duplicate-exclusions/${encodeURIComponent(caseId)}?rule=${encodeURIComponent(rule)}&dataset=${encodeURIComponent(dataset)}&identifier_type=${encodeURIComponent(identifierType)}`, { method: "DELETE" }).then(parse<{rows: DuplicateExclusion[]; count: number}>);
export const importDuplicateExclusions = (file: File, dataset: string, identifierType: string, rules: string[]) => { const body=new FormData(); body.append("file",file); body.append("dataset",dataset); body.append("identifier_type",identifierType); body.append("rules",rules.join(",")); return fetch(`${API}/legal/duplicate-exclusions/import`,{method:"POST",body}).then(parse<{imported:number;duplicates:number;invalid:number;column:string;identifierType:string;rows:DuplicateExclusion[];count:number}>); };
export const duplicateExclusionsExportUrl = () => `${API}/legal/duplicate-exclusions-export`;
export const getLegalExplorer = (
  dataset: string,
  search: string,
  page: number,
  filters: Record<string, string[]> = {},
  sortColumn = "",
  sortDirection: "asc" | "desc" = "asc",
  pageSize = 100,
  signal?: AbortSignal,
  columnFilters: import('./columnFilters').ColumnFilter[] = [],
) =>
  fetch(`${API}/legal/explorer`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ dataset, search, page, pageSize, filters, sortColumn, sortDirection, ...(columnFilters.length?{columnFilters}:{}) }),
    signal,
  }).then(parse<LegalExplorerResult>);
export const getLegalExplorerFilters = (dataset: string, signal?: AbortSignal, filters:Record<string,string[]>={}, search="",columnFilters:import("./columnFilters").ColumnFilter[]=[]) =>
  fetch(`${API}/legal/explorer-filters/${dataset}`, { method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({dataset,filters,search,...(columnFilters.length?{columnFilters}:{})}), cache: "no-store", signal }).then(
    parse<{ columns: { name: string; values: string[]; valueCount?: number; truncated?: boolean }[] }>,
  );
/** Fetch matching rows in bounded API pages for the explicit select-all action. */
export async function getAllLegalExplorer(dataset:string,search:string,filters:Record<string,string[]>,sortColumn:string,sortDirection:'asc'|'desc',columnFilters:import('./columnFilters').ColumnFilter[],signal?:AbortSignal){
  const first=await getLegalExplorer(dataset,search,1,filters,sortColumn,sortDirection,500,signal,columnFilters);
  const rows=[...first.rows];
  for(let page=2;page<=Math.ceil(first.total/500);page++){
    const next=await getLegalExplorer(dataset,search,page,filters,sortColumn,sortDirection,500,signal,columnFilters);
    rows.push(...next.rows);
  }
  return rows;
}
export const exportLegalExplorer = async (
  format: "csv" | "xlsx",
  dataset: string,
  search: string,
  filters: Record<string, string[]> = {},
  signal?: AbortSignal,
  columnFilters: import('./columnFilters').ColumnFilter[] = [],
) => {
  const response = await fetch(`${API}/legal/explorer-export/${format}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ dataset, search, filters, ...(columnFilters.length?{columnFilters}:{}) }),
    signal,
  });
  if (!response.ok) {
    const issue = await response
      .json()
      .catch(() => ({ detail: response.statusText }));
    throw new Error(issue.detail || "Export failed");
  }
  const blob = await response.blob(),
    url = URL.createObjectURL(blob),
    link = document.createElement("a");
  link.href = url;
  link.download = `${dataset}-filtered.${format}`;
  link.click();
  URL.revokeObjectURL(url);
};
export const exportTableWorkbook = async (filename:string,columns:string[],rows:Record<string,unknown>[],style="default") => {
  const response=await fetch(`${API}/table-workbook`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({filename,columns,rows,style})});
  if(!response.ok){const issue=await response.json().catch(()=>({detail:response.statusText}));throw new Error(issue.detail||"Excel export failed");}
  const url=URL.createObjectURL(await response.blob()),link=document.createElement("a");link.href=url;link.download=filename.endsWith(".xlsx")?filename:`${filename}.xlsx`;link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1500);
};

export const getLegalSampling = (query:import('./samplingTypes').SamplingState,signal?:AbortSignal) =>
  fetch(`${API}/legal/sampling`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...query,pageSize:100}),signal}).then(parse<import('./samplingTypes').SamplingResult>);

export const exportLegalSampling = async (query:import('./samplingTypes').SamplingState) => {
  const {page:_,...settings}=query;
  const response=await fetch(`${API}/legal/sampling/export`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(settings)});
  if(!response.ok){const issue=await response.json().catch(()=>({detail:response.statusText}));throw new Error(issue.detail||'Sampling export failed');}
  const url=URL.createObjectURL(await response.blob()),link=document.createElement('a');
  link.href=url;link.download='sampling.xlsx';link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1500);
};
export const exportTableWorkbookSheets = async (filename:string,sheets:{title:string;columns:string[];rows:Record<string,unknown>[]}[]) => {
  const response=await fetch(`${API}/table-workbook`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({filename,sheets})});
  if(!response.ok){const issue=await response.json().catch(()=>({detail:response.statusText}));throw new Error(issue.detail||"Excel export failed");}
  const url=URL.createObjectURL(await response.blob()),link=document.createElement("a");link.href=url;link.download=filename.endsWith(".xlsx")?filename:`${filename}.xlsx`;link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1500);
};
export const getLegalCase = (
  query: string,
  filters: Record<string, string[]> = {},
  {columnFilters=[],...options}: {caseIds?: string[];viewMode?: "cards" | "table";page?: number;pageSize?: number;sortColumn?: string;sortDirection?: "asc" | "desc";columns?:string[];columnFilters?:import("./columnFilters").ColumnFilter[]} = {},
  signal?: AbortSignal,
) =>
  fetch(`${API}/legal/case`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, filters, ...options, ...(columnFilters.length?{columnFilters}:{}) }),
    signal,
  }).then(parse<{ query: string; cases: any[];rows:any[];columns:{key:string;label:string;dataset:string}[];availableColumns:{key:string;label:string;dataset:string}[];totalRows:number;totalCases:number;page:number;pageSize:number }>);
export const getLegalCaseFilters = (signal?: AbortSignal,filters:Record<string,string[]>={},query="") =>
  fetch(`${API}/legal/case-filters`, { method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({filters,query}), cache: "no-store", signal }).then(
    parse<{ groups: {dataset:string;label:string;columns:{key:string;name:string;values:string[]}[]}[] }>,
  );
export const exportLegalCases = async (
  query: string,
  filters: Record<string, string[]> = {},
  filename = "beneficiary-cases.xlsx",
  caseIds: string[] = [],
  signal?: AbortSignal,
  columnFilters: import("./columnFilters").ColumnFilter[] = [],
) => {
  const response = await fetch(`${API}/legal/case-export`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, filters, caseIds, ...(columnFilters.length?{columnFilters}:{}) }),
    signal,
  });
  if (!response.ok) {
    const issue = await response
      .json()
      .catch(() => ({ detail: response.statusText }));
    throw new Error(issue.detail || "Export failed");
  }
  const blob = await response.blob(),
    url = URL.createObjectURL(blob),
    link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
};
export const getLegalLawyers = (filters: Record<string, string[]> = {}) =>
  fetch(`${API}/legal/lawyers`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filters }),
  }).then(
    parse<{
      rows: { lawyer: string; metric: string; count: number }[];
      monthlyAssessments: {
        lawyer: string;
        month: string;
        count: number;
        average: number;
      }[];
      breakdowns: {
        lawyer: string;
        dimension: string;
        value: string;
        count: number;
      }[];
      charts: {
        title: string;
        dimension: string;
        kind: string;
        items: { label: string; count: number }[];
      }[];
      kpis: { label: string; value: number; detail: string }[];
      filterOptions: Record<"lawyer" | "createdBy" | "project" | "location" | "assessmentMonth", string[]>;
      activeFilters: Record<string, string[]>;
      availability: Record<string, boolean>;
    }>,
  );
export type RepresentationCaseLoadService = {serviceId:string;beneficiaryId:string;assessmentId:string;lawyer:string;document:string;status:string;provisionDate:string;closeDate:string;month:string};
export type RepresentationCaseLoad = {status:"open"|"closed";months:string[];rows:{lawyer:string;document:string;month:string;count:number;services:RepresentationCaseLoadService[]}[]};
export const getRepresentationCaseLoad = (status:"open"|"closed", filters: Record<string, string[]> = {}, signal?:AbortSignal) =>
  fetch(`${API}/legal/representation-case-load/${status}`, {
    method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({filters}),signal,
  }).then(parse<RepresentationCaseLoad>);
export type LegalIntelligence = {
  page: string;
  period: string;
  kpis: { label: string; value: number; format: "number" | "currency" }[];
  funnel: { label: string; value: number }[];
  monthly: ({ month: string } & Record<string, string | number>)[];
  geography: ({ label: string } & Record<string, string | number>)[];
  breakdowns: { title: string; total: number; items: { label: string; value: number }[] }[];
  lawyers: { project: string; lawyer: string; assessments: number; monthlyAverage: number; services: number; completedServices: number; completionRate: number; followups: number; fees: number; averageCost: number; deportations: number; awareness: number }[];
  lawyerSummary: { rows: { lawyer: string; metric: string; count: number }[]; monthlyAssessments: { lawyer: string; month: string; count: number; average: number }[]; charts: { title: string; dimension: string; kind: string; items: { label: string; count: number }[] }[] };
  risks: { label: string; value: number; severity: string }[];
  insights: { title: string; detail: string; tone: string }[];
  finance: { total: number; averagePerCompletedService: number; records: number };
  filterOptions: Record<"lawyer" | "createdBy" | "project" | "location" | "assessmentMonth", string[]>;
  activeFilters: Record<string, string[]>;
  availability: Record<string, boolean>;
};
export const getLegalIntelligence = (page: string, filters: Record<string, string[]> = {}, signal?:AbortSignal) =>
  fetch(`${API}/legal/intelligence/${page}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filters }),signal,
  }).then(parse<LegalIntelligence>);
export const getLegalDetention = (
  search: string,
  page: number,
  filters: Record<string, string[]> = {},
  sortColumn = "",
  sortDirection: "asc" | "desc" = "asc",
  signal?: AbortSignal,
  columnFilters: import("./columnFilters").ColumnFilter[] = [],
) =>
  fetch(`${API}/legal/detention`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ search, page, pageSize: 100, filters, sortColumn, sortDirection, ...(columnFilters.length?{columnFilters}:{}) }),signal,
  }).then(
    parse<{
      total: number;
      page: number;
      pageSize: number;
      columns: string[];
      rows: Record<string, unknown>[];
      filterOptions: Record<string, string[]>;
      kpis: { label: string; value: number }[];
      trend: {month:string;detainedAssessments:number;released:number}[];
      charts: {id:string;title:string;items:{label:string;count:number}[]}[];
      map: {items:{label:string;count:number;detained:number;released:number;values:string[]}[]};
    }>,
  );
export interface DetentionReconciliation {
  month: string;
  months: string[];
  project: string;
  projects: string[];
  filename: string;
  sheet: string;
  sheets: string[];
  platformRecords: number;
  comparisonRecords: number;
  missingCaseIds: {assessments:number; excel:number};
  matched: number;
  unmatched: number;
  comparedFields: string[];
  rows: { beneficiaryId: string; caseAvailable: boolean; name: unknown; lawyer: string; note: string; relatedCases?: {caseId:string;caseAvailable:boolean}[]; differences: {field:string; assessment:unknown; excel:unknown}[] }[];
  warnings: string[];
}
export const getDetentionWorkbookSheets = (file: File) => {
  const body = new FormData();
  body.append("file", file);
  return fetch(`${API}/legal/detention/reconcile-sheets`, {method:"POST",body}).then(parse<{sheets:string[];selected:string}>);
};
export const reconcileLegalDetention = (file: File, months: string[], projects: string[], sheet: string) => {
  const body = new FormData();
  body.append("file", file);
  const query = new URLSearchParams({month:months.join(","),sheet});
  projects.forEach((project)=>query.append("project",project));
  return fetch(`${API}/legal/detention/reconcile?${query.toString()}`, {
    method: "POST",
    body,
  }).then(parse<DetentionReconciliation>);
};
export const exportLegalDetentionReconciliation = async (file: File, months: string[], projects: string[], sheet: string) => {
  const body=new FormData();body.append("file",file);
  const query=new URLSearchParams({month:months.join(","),sheet});projects.forEach((project)=>query.append("project",project));
  const response=await fetch(`${API}/legal/detention/reconcile-export?${query.toString()}`,{method:"POST",body});
  if(!response.ok){const issue=await response.json().catch(()=>({detail:response.statusText}));throw new Error(issue.detail||"Export failed")}
  const url=URL.createObjectURL(await response.blob()),link=document.createElement("a");link.href=url;link.download="detention-comparison-issues.xlsx";link.click();URL.revokeObjectURL(url);
};
export const legalExportUrl = (dataset: string) =>
  `${API}/legal/export/${dataset}`;
export const legalAttachmentDownloadUrl = (url: string) =>
  `${API}/legal/attachment-download?${new URLSearchParams({url}).toString()}`;

export const getLegalHotlineDashboard = (filters:Filters={},signal?:AbortSignal,search="") => fetch(`${API}/legal/hotline-dashboard`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({dataset:"legalhotlines",filters,search}),signal}).then(parse<Omit<Dashboard,"trend"> & {trend:{label:string;count:number;percent:number;detained:number;notDetained:number}[];missingContactDates:number;map:{items:{label:string;count:number;detained:number;notDetained:number;values:string[]}[]}}>);
