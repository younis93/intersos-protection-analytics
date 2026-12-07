import type {Layout, PlotData} from 'plotly.js';
import type {ChartTableModel} from './chartTableModel';

export type ChartTableAxis={left:number;band:number;count:number;width:number;bottomGap:number};

export function hasColumnTable(model:ChartTableModel|null,data:readonly Partial<PlotData>[],layout:Partial<Layout>){
  return Boolean(model?.shown&&layout.xaxis?.type==='category'&&data.length&&
    data.every(trace=>trace.type==='bar'&&trace.orientation!=='h'&&trace.x?.length===model.total));
}

export type TableLegend={align:'left'|'center'|'right';items:{index:number;label:string;color:string}[]};

export function tableLegend(layout:Partial<Layout>):TableLegend|undefined{
  const meta=(layout as {meta?:{chartTableLegend?:TableLegend}}).meta;
  return meta?.chartTableLegend;
}

export function columnTableLayout(layout:Partial<Layout>,aligned:boolean,complete=true,data:readonly Partial<PlotData>[]=[]):Partial<Layout>{
  if(!aligned)return layout;
  const bottomLegend=layout.showlegend&&layout.legend?.orientation==='h'&&(layout.legend.y??1)<.1;
  const legend=bottomLegend?{
    align:layout.legend?.xanchor==='right'?'right':layout.legend?.xanchor==='center'?'center':'left',
    items:data.flatMap((trace,index)=>{
      if(trace.showlegend===false||!trace.name)return [];
      const color=Array.isArray(trace.marker?.color)?trace.marker?.color[0]:trace.marker?.color;
      return [{index,label:trace.name.replace(/<br\s*\/?>/gi,' ').replace(/&(?:amp|lt|gt);/g,match=>({'&amp;':'&','&lt;':'<','&gt;':'>'}[match]??match)),
        color:typeof color==='string'?color:'#476b91'}];
    }),
  } satisfies TableLegend:undefined;
  return {...layout,
    ...(complete?{xaxis:{...layout.xaxis,showticklabels:false,ticks:''}}:{}),
    margin:{...layout.margin,l:Math.max(88,layout.margin?.l??0),b:complete?2:bottomLegend?36:layout.margin?.b},
    ...(legend?.items.length?{showlegend:false,meta:{chartTableLegend:legend}}:{}),
  };
}

export function readChartTableAxis(graph:unknown):ChartTableAxis|null{
  const full=(graph as {_fullLayout?:{width:number;height:number;yaxis?:{_offset:number;_length:number};xaxis?:{_offset:number;_length:number;_categories?:unknown[];range?:number[]}}}|null)?._fullLayout;
  const axis=full?.xaxis;
  const count=axis?._categories?.length??0;
  if(!axis||!count||!axis._length)return null;
  const start=axis.range?.[0]??-.5,end=axis.range?.[1]??count-.5;
  const band=axis._length/(end-start);
  const left=axis._offset+(-.5-start)*band;
  const yaxis=full?.yaxis;
  const bottomGap=yaxis&&full?Math.max(0,full.height-yaxis._offset-yaxis._length):0;
  return Number.isFinite(left)&&band>0?{left,band,count,width:full!.width,bottomGap}:null;
}

export function columnTableRows(model:ChartTableModel){
  return {
    headers:model.rows.map(row=>row[0]),
    series:model.headers.slice(1).map((label,index)=>({label,values:model.rows.map(row=>row[index+1]),total:model.totals?.[index+1]})),
  };
}
