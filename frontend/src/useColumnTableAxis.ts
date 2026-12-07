import {useCallback,useRef,useState} from 'react';
import {readChartTableAxis,type ChartTableAxis} from './chartTableAlignment';

export function useColumnTableAxis(enabled:boolean){
  const graph=useRef<HTMLElement|null>(null);
  const [hiddenTraces,setHiddenTraces]=useState<number[]>([]);
  const [axis,setAxis]=useState<ChartTableAxis|null>(null);
  const measure=useCallback(()=>{
    if(!enabled)return;
    const next=readChartTableAxis(graph.current);
    const traces=(graph.current as (HTMLElement&{data?:{visible?:boolean|'legendonly'}[]})|null)?.data??[];
    const hidden=traces.flatMap((trace,index)=>trace.visible===false||trace.visible==='legendonly'?[index]:[]);
    setHiddenTraces(current=>current.length===hidden.length&&current.every((value,index)=>value===hidden[index])?current:hidden);
    setAxis(current=>current?.left===next?.left&&current?.band===next?.band&&current?.count===next?.count&&current?.bottomGap===next?.bottomGap?current:next);
  },[enabled]);
  const setGraph=(element:HTMLElement|null)=>{
    graph.current=element;
    measure();
  };
  const toggleTrace=async(index:number)=>{
    const element=graph.current as (HTMLElement&{data?:{visible?:boolean|'legendonly'}[]})|null;
    if(!element?.data?.[index])return;
    const trace=element.data[index],hidden=trace.visible===false||trace.visible==='legendonly';
    if(!hidden&&element.data.filter(item=>item.visible!==false&&item.visible!=='legendonly').length<=1)return;
    const Plotly=(await import('./plotlyEngine')).default;
    if(graph.current===element)await Plotly.restyle(element,{visible:hidden?true:'legendonly'},[index]);
  };
  return {axis:enabled?axis:null,setGraph,measure,toggleTrace,hiddenTraces};
}
