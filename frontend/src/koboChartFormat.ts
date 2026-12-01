import {colorEntries} from './koboCustomizeOptions';
import {markColorKey,supportsAllBarsColor,usesPointColor} from './koboMarkColors';
import type {KoboQuestionSettings,KoboResult} from './koboTypes';

export function copyChartFormat(draft:KoboQuestionSettings,result:KoboResult){
 const {title:_,...appearance}=draft.appearance??{};
 return {
  appearance,
  palette:draft.palette??null,
  allBarsColor:draft.allBarsColor??null,
  colors:{...draft.colors},
  colorIds:colorEntries(result).map(entry=>entry.id),
  pointColors:{...draft.pointColors},
 };
}

export function pasteChartFormat(format:ReturnType<typeof copyChartFormat>,draft:KoboQuestionSettings,result:KoboResult,includeColors=true){
 const title=draft.appearance?.title;
 const appearance={...format.appearance,...(title===undefined?{}:{title})};
 if(!includeColors){
  delete appearance.titleColor;
  if(draft.appearance?.titleColor!==undefined)appearance.titleColor=draft.appearance.titleColor;
  return {appearance};
 }
 const colors:Record<string,string>={};
 for(const [index,{id}] of colorEntries(result).entries()){
  const color=format.colors[id]??format.colors[format.colorIds[index]];
  if(color)colors[id]=color;
 }
 if(format.colors.series)colors.series=format.colors.series;
 const pointColors:Record<string,string>={};
 if(usesPointColor(result)){
  const rows=new Set(result.rows.map(row=>row.id));
  const columns=new Set(result.breakdowns.map(column=>column.id));
  const fieldIds=JSON.stringify((result.breakdownFields??[]).map(field=>field.id));
  for(const [key,color] of Object.entries(format.pointColors)){
   try{
    const [fields,breakdown,answer]=JSON.parse(key);
    if(JSON.stringify(fields)===fieldIds&&rows.has(answer)&&(breakdown===null||columns.has(breakdown))){
     pointColors[markColorKey(result,{answer,breakdown:breakdown??undefined})]=color;
    }
   }catch{
    // Ignore legacy keys that cannot be matched to destination marks.
   }
  }
 }
 return {
  appearance,
  palette:format.palette,
  colors,
  pointColors,
  allBarsColor:supportsAllBarsColor(result.chart)&&!result.answerStack?format.allBarsColor:null,
 };
}
