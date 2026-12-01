import {koboThemeColor,currentKoboTheme} from './koboThemeColors';
import {koboPalettes,resolveKoboColors} from './koboCustomizeOptions';
import type {Theme} from './types';
import type {KoboQuestionSettings,KoboResult} from './koboTypes';
import type {KoboChartPanel} from './koboChartDensity';

export type KoboMarkTarget={answer:string;breakdown?:string};
export function markTargetFromPoint(result:KoboResult,customdata:unknown):KoboMarkTarget|null{
 // Plotly pie events wrap the selected customdata row in a single-element array.
 const data=Array.isArray(customdata)&&customdata.length===1&&Array.isArray(customdata[0])?customdata[0]:customdata;
 if(!Array.isArray(data)||typeof data[3]!=='string'||!result.rows.some(row=>row.id===data[3]))return null;
 if(typeof data[4]==='string'&&!result.breakdowns.some(column=>column.id===data[4]))return null;
 return {answer:data[3],...(typeof data[4]==='string'?{breakdown:data[4]}:{})};
}
export function sourceMarkTarget(result:KoboResult,target:KoboMarkTarget):KoboMarkTarget{
 return result.chartAxesSwitched&&target.breakdown!==undefined?{answer:target.breakdown,breakdown:target.answer}:target;
}
export const markColorKey=(result:KoboResult,target:KoboMarkTarget)=>{
 const source=sourceMarkTarget(result,target);
 return JSON.stringify([(result.breakdownFields||[]).map(field=>field.id),source.breakdown??null,source.answer]);
};
export const usesPointColor=(result:KoboResult)=>result.breakdowns.length>0||result.chart==='line';
export const supportsAllBarsColor=(chart:KoboResult['chart'])=>chart==='bar'||chart==='column'||chart==='histogram';
export const activeAllBarsColor=(result:KoboChartPanel)=>!result.answerStack&&!result.stackedAnswers&&supportsAllBarsColor(result.sourceChart??result.chart)?result.allBarsColor:null;
export function markColor(result:KoboChartPanel,target:KoboMarkTarget,theme:Theme=currentKoboTheme()){
 const allBarsColor=activeAllBarsColor(result);
 if(allBarsColor)return allBarsColor;
 const override=result.pointColors?.[markColorKey(result,target)];
 if(!result.stackedAnswers&&usesPointColor(result)&&override)return override;
 if(target.breakdown!==undefined)return result.colors[target.breakdown]||koboThemeColor(target.breakdown,theme);
 if(result.chart==='line')return result.colors.series||koboThemeColor('series',theme);
 return result.colors[target.answer]||koboThemeColor(target.answer,theme);
}
export function editMarkColor(result:KoboResult,cfg:KoboQuestionSettings,target:KoboMarkTarget,color:string|null):KoboQuestionSettings{
 const next={...cfg,colors:{...cfg.colors},pointColors:{...cfg.pointColors}};
 const map=usesPointColor(result)?next.pointColors:next.colors,key=usesPointColor(result)?markColorKey(result,target):target.answer;
 if(color===null)delete map[key];else map[key]=color;
 return next;
}
export function resultWithColors(result:KoboChartPanel,cfg:KoboQuestionSettings,theme:Theme=currentKoboTheme()):KoboChartPanel{
 const ramp=result.chart==='heatmap'&&cfg.palette!=='Blue'
  ?koboPalettes.find(option=>option.name===cfg.palette&&option.byValue)?.colors
  :undefined;
 return {...result,colors:resolveKoboColors(result,cfg.palette,cfg.colors,theme),heatmapRamp:ramp,pointColors:cfg.pointColors||{},allBarsColor:cfg.allBarsColor};
}
