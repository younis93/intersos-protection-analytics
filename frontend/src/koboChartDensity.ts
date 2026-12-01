import {projectKoboChartAxes} from './chartAxisSwitch';
import type {KoboResult} from './koboTypes';
import {fixedChartWidth,resolveAppearance} from './koboAppearance';
import {chartPercent,percentageDecimals,type PercentageValue} from './koboPercentages';

export const projectKoboChart=<T extends KoboResult>(result:T):T=>{
 const stack=result.answerStack;
 if(stack&&(result.chart==='bar'||result.chart==='column')){
  const id=(answer:string)=>JSON.stringify(['stack answer',stack.questionId,answer]);
  const breakdowns=stack.answers.map(answer=>({...answer,id:id(answer.id),denominator:0}));
  const rows=stack.groups.flatMap(group=>{
   const total=Object.values(group.counts).reduce((sum,count)=>sum+count,0);
   if(!total)return [];
   const series=stack.answers.map(answer=>{
    const count=Object.hasOwn(group.counts,answer.id)?group.counts[answer.id]:0;
    return {id:id(answer.id),count,percent:100*count/total};
   });
   return [{id:group.id,label:group.label,count:total,percent:100,series}];
  });
  return {...result,label:stack.questionLabel,kind:'category',denominator:rows.length,rows,breakdowns,
   chartProjection:null,measure:null,trend:null,answerStack:null,
   stackedAnswers:{mode:stack.mode,highlightedSeries:stack.highlightedAnswer?id(stack.highlightedAnswer):''},
   appearance:{...result.appearance,bars:'stack',metric:stack.mode},
   allBarsColor:null,pointColors:{}};
 }
 return result.chartProjection?{...result,...result.chartProjection,chartProjection:null}:result;
};

// A pie or donut can render as bars in a paged chart or a PDF panel.
export type KoboChartPanel=KoboResult&{chartMaximum?:number;heatmapRamp?:string[];sourceChart?:KoboResult['chart']};

export function koboChartRows(result:KoboResult){
 result=projectKoboChart(result);
 const rows=result.rows.filter(row=>row.id!=='__blank__');
 return result.kind==='text'&&!result.chartTopN?rows.slice(0,20):rows;
}
/** Use the same chart type for live and exported comparisons. */
export function readableKoboChartType(result:KoboResult):KoboResult['chart']{
 if(result.chart==='pie'||result.chart==='donut'){
  return result.breakdowns.length||koboChartRows(result).length>8?'bar':result.chart;
 }
 return result.chart;
}


/** Dense screen views do not change saved answer order or export row selection. */
export function isDenseKoboChart(result:KoboResult){
 if(['column','line','histogram','heatmap'].includes(result.chart)||result.kind==='date')return false;
 const count=result.rows.filter(row=>row.id!=='__blank__').length;
 if(count>12)return true;
 const appearance=resolveAppearance(result.appearance),series=appearance.bars==='stack'?1:result.breakdowns.length;
 const band=Math.max(40,series*((appearance.fontSize||14)*1.5+8)/.8);
 return result.breakdowns.length>0&&readableKoboChartType(result)==='bar'&&count*band+110>720;
}
export function koboScreenChartRows(result:KoboResult){
 result=projectKoboChart(result);
 if(!isDenseKoboChart(result)&&!(result.chart==='column'&&result.rows.filter(row=>row.id!=='__blank__').length>12))return koboChartRows(result);
 return result.rows.filter(row=>row.id!=='__blank__');
}

/** Bound a single live plot as well as the number of cached plots. Exports use the full result. */
export function koboScreenChartPage(result:KoboResult,rows:KoboResult['rows'],requestedPage=0){
 result=projectKoboChart(result);
 const pageSize=Math.max(1,Math.min(100,Math.floor(1000/Math.max(1,result.breakdowns.length))));
 const paged=!fixedChartWidth(result.appearance)&&!result.trend&&rows.length>pageSize;
 const pages=paged?Math.ceil(rows.length/pageSize):1;
 const page=Math.max(0,Math.min(pages-1,requestedPage));
 const start=paged?page*pageSize:0,end=paged?Math.min(rows.length,start+pageSize):rows.length;
 const panel:KoboChartPanel=paged?{...result,sourceChart:result.chart,chart:isDenseKoboChart(result)?'bar':readableKoboChartType(result),rows:rows.slice(start,end)}:result;
 return{result:panel,paged,page,pages,start,end,total:rows.length};
}

/** Bound printed panels so labels stay legible after proportional page placement. */
export function koboPdfChartPanels(result:KoboResult){
 result=projectKoboChartAxes(result);
 if(result.pivotHasHiddenColumns&&!result.breakdowns.length)return [];
 if(result.chart==='line'&&result.trend)return [result as KoboChartPanel];
 const rows=koboScreenChartRows(result),chart=isDenseKoboChart(result)?'bar':readableKoboChartType(result);
 const limit=chart==='heatmap'?8:['bar','column','line'].includes(chart)?Math.max(1,Math.min(8,Math.floor(20/Math.max(1,result.breakdowns.length)))):Math.max(1,rows.length);
 const appearance=resolveAppearance(result.appearance),metric=(entry:PercentageValue&{count:number})=>appearance.metric==='percent'?chartPercent(entry,percentageDecimals(result))??0:entry.count;
 const chartMaximum=Math.max(0,...rows.map(row=>result.breakdowns.length?(appearance.bars==='stack'&&chart!=='heatmap'?(row.series||[]).reduce((sum,entry)=>sum+metric(entry),0):Math.max(0,...(row.series||[]).map(metric))):metric(row)));
 const panels:KoboChartPanel[]=[];
 const count=Math.ceil(rows.length/limit),base=Math.floor(rows.length/Math.max(1,count)),extra=rows.length%Math.max(1,count);
 let start=0;
 for(let index=0;index<count;index++){const size=base+(index<extra?1:0);panels.push({...result,sourceChart:result.chart,chart,chartMaximum,rows:rows.slice(start,start+size)});start+=size}
 if(chart==='heatmap'){const matrix:KoboChartPanel[]=[];for(const panel of panels)for(let column=0;column<result.breakdowns.length;column+=5)matrix.push({...panel,breakdowns:result.breakdowns.slice(column,column+5)});return matrix.length?matrix:panels}
 return panels;
}
export const koboPdfChartKey=(result:KoboResult)=>JSON.stringify([result.id,result.chart,result.rows.map(row=>row.id),result.breakdowns.map(column=>column.id)]);
