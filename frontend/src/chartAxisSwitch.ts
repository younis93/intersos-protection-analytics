import type {KoboResult,KoboRow} from './koboTypes';
import type {StudioView} from './studioChart';
import {projectKoboChart} from './koboChartDensity';

export function transposeStudioChart(view:StudioView):StudioView{
  const {rows,columns,cells}=view;
  return {...view,rows:columns,columns:rows,cells:columns.flatMap((column,j)=>rows.map((row,i)=>({
    ...cells[i*columns.length+j],row:column,column:row,
  })))};
}

type ChartResult=KoboResult&{chartAxesSwitched?:boolean};
export function canSwitchKoboChart(source:KoboResult){
  const result=projectKoboChart(source);
  return !!result.breakdowns.length&&!!result.rows.length&&!result.trend&&!result.answerStack&&!result.stackedAnswers&&
    !result.measure&&['bar','column','line','heatmap'].includes(result.chart);
}
export function projectKoboChartAxes<T extends ChartResult>(source:T):T{
  const result=projectKoboChart(source);
  if(!result.appearance?.switchAxes||result.chartAxesSwitched||!canSwitchKoboChart(result))return result;
  const answers=result.rows.filter(row=>row.id!=='__blank__');
  const cells=answers.map(row=>new Map(row.series?.map(entry=>[entry.id,entry])));
  const rows:KoboRow[]=result.breakdowns.map(column=>({
    id:column.id,label:column.label,count:column.totalCount??0,percent:column.totalPercent??null,
    series:answers.map((row,index)=>{
      const entry=cells[index].get(column.id);
      return {count:0,percent:null,...entry,id:row.id};
    }),
  }));
  const breakdowns=answers.map(row=>({id:row.id,label:row.label,denominator:row.count,totalCount:row.count,totalPercent:row.percent}));
  return {...result,rows,breakdowns,chartAxesSwitched:true,chartProjection:null};
}
