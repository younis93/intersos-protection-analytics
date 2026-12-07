import type {Layout, PlotData} from 'plotly.js';
import type {KoboAppearance} from './koboAppearance';

// Apply after building the traces so screen and export use identical mark styling.
export function decorateBars(data:Partial<PlotData>[],layout:Partial<Layout>,appearance?:KoboAppearance){
  const bars = data.filter(trace=>trace.type==='bar');
  if(!bars.length)return;
  Object.assign(layout,{barcornerradius:appearance?.barCornerRadius??0});
  if(appearance?.labelPosition==='inside'){
    for(const trace of bars)Object.assign(trace,{insidetextanchor:'end'});
  }
  if(appearance?.labelPosition==='center'){
    for(const trace of bars){
      Object.assign(trace,{insidetextanchor:'middle',constraintext:'inside'});
    }
  }
  if(appearance?.labelPosition!=='callout')return;
  const horizontal=bars[0].orientation==='h';
  const stacked=layout.barmode==='stack'||layout.barmode==='relative';
  const annotations:NonNullable<Layout['annotations']>=[];
  const positive:number[]=[],negative:number[]=[];
  const categoryAxis=horizontal?layout.yaxis:layout.xaxis;
  const categoryCount=Math.max(1,(horizontal?bars[0].y:bars[0].x)?.length??0);
  const axisLength=horizontal?(layout.height??440)-(layout.margin?.t??0)-(layout.margin?.b??0):
    (layout.width??640)-(layout.margin?.l??0)-(layout.margin?.r??0);
  const domain=categoryAxis?.domain??[0,1];
  const band=axisLength*(domain[1]-domain[0])/categoryCount;
  const minimumSpacing=horizontal?27:70;
  const stride=Math.max(1,Math.ceil(minimumSpacing/Math.max(1,band)));
  const limit=24;
  for(const [series,trace] of bars.entries()){
    const values=(horizontal?trace.x:trace.y) as number[];
    const labels=Array.isArray(trace.text)?trace.text:[];
    for(const [index,value] of values.entries()){
      if(!Number.isFinite(value)||!value)continue;
      const totals=value>0?positive:negative;
      totals[index]=(totals[index]??0)+value;
      if(!labels[index]||annotations.length>=limit||index%stride)continue;
      if(!stacked&&series>0&&band/bars.length<minimumSpacing&&bars.slice(0,series).some(earlier=>
        Number((horizontal?earlier.x:earlier.y)?.[index])!==0))continue;
      if(stacked&&bars.slice(series+1).some(next=>{
        const item=Number((horizontal?next.x:next.y)?.[index]);
        return item*value>0;
      }))continue;
      const {offset,width}=trace as {offset?:number|number[];width?:number|number[]};
      const groupWidth=1-(layout.bargap??.2);
      const defaultOffset=stacked?0:(series-(bars.length-1)/2)*groupWidth/bars.length;
      const barOffset=Array.isArray(offset)?offset[index]:offset;
      const barWidth=Array.isArray(width)?width[index]:width;
      const mark=barOffset!==undefined&&barWidth!==undefined?barOffset+barWidth/2:defaultOffset;
      const categoryValue=(horizontal?trace.y:trace.x)?.[index];
      const category=categoryAxis?.type==='category'||typeof categoryValue!=='number'?index+mark:categoryValue;
      const end=stacked?totals[index]:value;
      annotations.push({
        x:horizontal?end:category,y:horizontal?category:end,
        text:String(labels[index]),showarrow:true,arrowhead:0,arrowwidth:1,arrowcolor:'#64748b',
        bgcolor:'#f8fafc',bordercolor:'#94a3b8',borderwidth:1,borderpad:3,
        font:{color:'#172334',size:11},ax:horizontal?Math.sign(value)*22:0,ay:horizontal?0:-Math.sign(value)*20,
      });
    }
    trace.textposition='none';
  }
  if(annotations.length){
    layout.annotations=[...(layout.annotations??[]),...annotations];
    const valueAxis=horizontal?layout.xaxis:layout.yaxis;
    if(valueAxis?.range){
      const [min,max]=valueAxis.range as [number,number];
      const padding=(max-min)*.12;
      valueAxis.range=[min<0?min-padding:min,max+padding];
    }
  }
}
