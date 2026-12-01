import type {ChartTableModel} from './chartTableModel';
import {useRef,useState} from 'react';
import {Copy,Download,FileText} from 'lucide-react';
import KoboActionMenu from './KoboActionMenu';
import {ExcelDownloadButton} from './SelectionControls';
import {exportTableWorkbook} from './api';
import {copyChartPng} from './koboCopy';
import type {StudioView} from './studioChart';
import './koboOrganization.css';

type ChartGraph = HTMLElement & {data: unknown[]; layout: object};
const workbookUnit = {
  count:'Count', 'percent-total':'% of filtered total', 'percent-series':'% within series', 'percent-row':'% within row',
};

export function builderPivotWorkbook(view:StudioView, rowLabel:string, table:boolean) {
  const measure = table ? 'Count' : workbookUnit[view.valueMode];
  const headers = view.columns.flatMap(column=>{
    const heading = view.columns.length===1&&column==='Total' ? measure : column+' ('+measure+')';
    return table ? [heading,column+' (% of filtered total)'] : [heading];
  });
  const used = new Set<string>();
  const columns = [rowLabel || 'Category',...headers,...(table?['Row total (count)']:[])].map(header=>{
    let unique = header;
    for(let suffix=2;used.has(unique);suffix++)unique=header+' ('+suffix+')';
    used.add(unique);
    return unique;
  });
  const rows = view.rows.map((row,index)=>{
    const cells = view.cells.slice(index*view.columns.length,(index+1)*view.columns.length);
    const values = cells.flatMap(cell=>table?[cell.count,cell.totalShare*100]:[cell.value]);
    if(table)values.push(cells.reduce((sum,cell)=>sum+cell.count,0));
    return Object.fromEntries(columns.map((column,i)=>[column,i===0?row:values[i-1]]));
  });
  return {columns,rows};
}

export default function StudioExport({graph,title,view,rowLabel,table,busy,chartTable}: {
  graph:ChartGraph|null;
  title:string;
  view:StudioView|null;
  rowLabel:string;
  table:boolean;
  busy:boolean;
  chartTable?:ChartTableModel|null;
}) {
  const running=useRef(false);
  const [working,setWorking]=useState(false);
  const [status,setStatus]=useState<{text:string;error?:boolean}|null>(null);
  const run=async(action:()=>Promise<void>,text:string)=>{
    if(running.current)return;
    running.current=true;
    setWorking(true);
    setStatus(null);
    try{await action();setStatus({text});}
    catch(error){setStatus({text:error instanceof Error?error.message:'Export failed. Try again.',error:true});}
    finally{running.current=false;setWorking(false);}
  };
  const imageDisabled=busy||working||!graph;
  const excelDisabled=busy||working||!view?.rows.length;
  const downloadChart=(format:'png'|'pdf')=>run(async()=>{
    const {exportChart}=await import('./chartExport');
    await exportChart(graph,title,format,true,chartTable);
  },format==='png'?'Chart PNG downloaded':'Chart PDF downloaded');
  const copyImage=()=>run(()=>copyChartPng(async()=>{
    const {chartPngBlob}=await import('./chartExport');
    return chartPngBlob(graph,title,true,chartTable);
  }),'Chart image copied');
  const downloadExcel=()=>run(async()=>{
    if(!view)return;
    const {columns,rows}=builderPivotWorkbook(view,rowLabel,table);
    const filename=title.replace(/[<>:"/\\|?*\x00-\x1f]/g,'_').trim().slice(0,80)||'analysis';
    await exportTableWorkbook(filename+'-pivot.xlsx',columns,rows);
  },'Pivot Excel downloaded');
  return <div className="kobo-shell studio-export-scope">
    <KoboActionMenu label={working?'Exporting…':'Export'} ariaLabel="Export" icon={<Download aria-hidden="true"/>}
      primary disabled={imageDisabled&&excelDisabled} className="studio-export-menu">
      <button type="button" className="soft" disabled={imageDisabled} onClick={()=>void copyImage()}><Copy aria-hidden="true"/> Copy chart image</button>
      <button type="button" className="soft" disabled={imageDisabled} onClick={()=>void downloadChart('png')}><Download aria-hidden="true"/> Chart PNG</button>
      <button type="button" className="soft" disabled={imageDisabled} onClick={()=>void downloadChart('pdf')}><FileText aria-hidden="true"/> Chart PDF</button>
      <ExcelDownloadButton className="soft" title="Pivot Excel" disabled={excelDisabled} onClick={downloadExcel}>Pivot Excel</ExcelDownloadButton>
    </KoboActionMenu>
    {status&&<span className={status.error?'export-error':'studio-export-status'} role={status.error?'alert':'status'}>{status.text}</span>}
  </div>;
}
