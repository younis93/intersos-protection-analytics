import type {ChartTableOptions} from './koboAppearance';
import type {KoboResult} from './koboTypes';
import {chartPercent,percentageDecimals} from './koboPercentages';
import type {StudioView} from './studioChart';
import {projectKoboChart,koboScreenChartRows} from './koboChartDensity';

type TableCell={count:number|null;percent:number|null};
export type ChartTableModel={headers:string[];rows:string[][];totals?:string[];shown:number;total:number;compact:boolean;hiddenValueLabel?:boolean};
function buildTable(options:ChartTableOptions|undefined,language:string,first:string,columns:string[],rows:{label:string;cells:TableCell[]}[],total?:TableCell[]){
  if(!options?.visible||!rows.length)return null;
  const count=new Intl.NumberFormat(language,{maximumFractionDigits:2});
  const percent=new Intl.NumberFormat(language,{style:'percent',maximumFractionDigits:2});
  const render=(cell:TableCell)=>{
    const n=cell.count==null?'–':count.format(cell.count),p=cell.percent==null?'–':percent.format(cell.percent/100);
    return options.values==='both'?n+' / '+p:options.values==='percent'?p:n;
  };
  const visible=rows.slice(0,options.limit===0?rows.length:options.limit??20);
  const model:ChartTableModel={headers:[first,...columns],rows:visible.map(row=>[row.label,...row.cells.map(render)]),
    shown:visible.length,total:rows.length,compact:options.density==='compact'};
  if(columns.length===1){
    model.headers[1]=options.valueLabel?.trim()||model.headers[1];
    if(options.hideValueLabel)model.hiddenValueLabel=true;
  }
  if(options.totals&&total)model.totals=[language==='ar'?'الإجمالي':'Total',...total.map(render)];
  return model;
}

export function builderChartTable(view:StudioView,options:ChartTableOptions|undefined,rowLabel:string){
  if(!options?.visible)return null;
  const percent=(cell:StudioView['cells'][number])=>view.valueMode==='count'?cell.totalShare*100:cell.displayPercent*100;
  const rows=view.rows.map((row,i)=>({label:row,cells:view.cells.slice(i*view.columns.length,(i+1)*view.columns.length)
    .map(cell=>({count:cell.count,percent:percent(cell)}))}));
  const totals=view.columns.map((_,i)=>({count:rows.reduce((sum,row)=>sum+(row.cells[i].count??0),0),
    percent:view.valueMode==='percent-row'||view.valueMode==='percent-series'?null:rows.reduce((sum,row)=>sum+(row.cells[i].percent??0),0)}));
  return buildTable(options,'en',rowLabel,view.columns.length===1&&view.columns[0]==='Total'
    ?[options.values==='both'?'Count / %':options.values==='percent'?'Percent':'Count']:view.columns,rows,totals);
}

export function koboChartTable(source:KoboResult,language:string){
  if(!source.appearance?.chartTable?.visible)return null;
  const result=projectKoboChart(source);
  const decimals=percentageDecimals(result),options=result.appearance?.chartTable;
  const cell=(entry:KoboResult['rows'][number]|NonNullable<KoboResult['rows'][number]['series']>[number]|undefined):TableCell=>({
    count:entry?(result.measure?entry.value??null:entry.count):null,
    percent:chartPercent(entry,decimals)??null,
  });
  if(result.trend){
    const {series,periods}=result.trend;
    return buildTable(options,language,language==='ar'?'الفترة':'Period',series.map(item=>item.label),
      periods.map((period,index)=>({label:period,cells:series.map(item=>cell(item.points[index] ? {...item.points[index],id:item.id} : undefined))})));
  }
  const columns=result.breakdowns;
  const rows=koboScreenChartRows(result).map(row=>({label:row.label,cells:columns.length
    ?columns.map(column=>cell(row.series?.find(entry=>entry.id===column.id))):[cell(row)]}));
  const total=columns.length?columns.map(column=>({
    count:result.measure?column.totalValue??column.value??null:column.totalCount??null,percent:column.totalPercent??null,
  })): [{count:result.measure?result.measureTotal?.value??null:result.denominator,percent:result.pivotTotal?.percent??null}];
  const metric=result.measure?.label??(options?.values==='both'?'Count / %':options?.values==='percent'?'Percent':'Count');
  return buildTable(options,language,language==='ar'?'الإجابة':'Category',columns.length?columns.map(column=>column.label):[metric],rows,total);
}
