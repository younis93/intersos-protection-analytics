import {formatPercent} from './koboPercentages';
export const koboChartFonts=['Helvetica Neue','Aptos','Arial','Arial Narrow','Calibri','Cambria','Century Gothic','Consolas','Courier New',
 'Garamond','Georgia','Palatino Linotype','Segoe UI','Tahoma','Times New Roman','Trebuchet MS','Verdana'] as const;
type KoboChartFont=typeof koboChartFonts[number];
export const koboAnswerSizes=[8,9,10,11,12,13,14,15,16,18,20,22,24,26,28] as const;
export const answerSizeRange={min:8,max:36,initial:14};
export const koboAnswerSizeOptions=(automatic:string):[string,string][]=>[['0',automatic],...koboAnswerSizes.map(size=>[String(size),`${size} px`] as [string,string])];
export const koboChartFontFamily=(font:KoboChartFont,language:string)=>
 [font,...(language==='ar'?['Noto Naskh Arabic']:[]),'Arial','sans-serif'].join(', ');
const legacyTitleSpacing={compact:4.5,standard:9,roomy:18} as const;
export const maxTitleSpacing=36;
export type KoboLabelPosition='auto'|'inside'|'outside'|'center'|'callout';
type ChartAlignment='left'|'center'|'right';
type LegendVerticalAlignment='top'|'middle'|'bottom';
type BarWidthPreset='narrow'|'medium'|'standard';
type BarWidth=BarWidthPreset|'custom';
export const barWidthRange={min:10,max:100,initial:80};
export const barHeightRange={min:25,max:100,initial:100};
export const barSpacingRange={min:0,max:100,initial:50};
type AnswerSpacing='compact'|'standard'|'spacious';
export const chartHeights={min:240,initial:480,max:1600};
export const chartWidthPresets={
 compact:{label:'Compact',width:480},
 narrow:{label:'Narrow',width:640},
 medium:{label:'Medium',width:800},
 wide:{label:'Wide',width:1000},
 'extra-wide':{label:'Extra wide',width:1280},
} as const;
export const chartWidths={min:360,narrow:chartWidthPresets.narrow.width,max:1600};
export type ChartTableOptions={visible?:boolean;valueLabel?:string;hideValueLabel?:boolean;values?:'count'|'percent'|'both';totals?:boolean;density?:'compact'|'standard';limit?:0|10|20|50};
export type KoboAppearance={barCornerRadius?:number;switchAxes?:boolean;chartTable?:ChartTableOptions;title?:string;titleBold?:boolean;titleItalic?:boolean;titleUnderline?:boolean;titleAlign?:ChartAlignment;titleFont?:'inherit'|KoboChartFont;titleSize?:number;titleSpacing?:number|keyof typeof legacyTitleSpacing;titleColor?:string;valueAxis?:'show'|'hide';horizontalAxisLine?:'show'|'hide';verticalAxisLine?:'show'|'hide';categoryLabels?:'wrap'|'truncate'|'rotate';categoryLabelSize?:0|typeof koboAnswerSizes[number];categoryLabelLines?:0|1|2|3|4|5;metric?:'auto'|'count'|'percent';labels?:'auto'|'hidden'|'count'|'percent'|'both';labelPosition?:KoboLabelPosition;zeroPercentLabels?:'show'|'hide';legend?:'auto'|'hidden'|'top'|'bottom'|'left'|'right';legendAlign?:ChartAlignment;legendVerticalAlign?:LegendVerticalAlignment;barWidth?:BarWidth;customBarWidth?:number;barSpacing?:'auto'|'custom';customBarSpacing?:number;barHeightMode?:'auto'|'custom'|null;barHeight?:number;chartWidthMode?:'auto'|keyof typeof chartWidthPresets|'custom';chartWidth?:number;answerSpacing?:AnswerSpacing;fontFamily?:KoboChartFont;fontSize?:number;height?:0|320|420|560|720;customHeight?:number;grid?:'auto'|'show'|'hide';bars?:'group'|'stack'};
export const appearanceDefaults={barCornerRadius:0,switchAxes:false,chartTable:{visible:false,values:'count',totals:false,density:'standard',limit:20} as const,title:'',titleBold:false,titleItalic:false,titleUnderline:false,titleAlign:'center',titleFont:'inherit',titleSize:32,titleSpacing:9,titleColor:'',valueAxis:'show',horizontalAxisLine:'show',verticalAxisLine:'show',categoryLabels:'wrap',categoryLabelSize:0,categoryLabelLines:0,metric:'auto',labels:'auto',labelPosition:'inside',zeroPercentLabels:'show',legend:'auto',legendAlign:'left',legendVerticalAlign:'top',barWidth:'standard',customBarWidth:barWidthRange.initial,barSpacing:'auto',customBarSpacing:barSpacingRange.initial,barHeightMode:'auto',barHeight:barHeightRange.initial,chartWidthMode:'auto',chartWidth:chartWidths.narrow,answerSpacing:'standard',fontFamily:'Helvetica Neue',fontSize:0,height:0,customHeight:0,grid:'auto',bars:'group'} as const;
export function resolveAppearance(value?:(KoboAppearance&{valueAxisLine?:'show'|'hide'})|null){
 const {valueAxisLine,...appearance}=value??{};
 const previousLine=valueAxisLine??appearance.valueAxis??'show';
 return {
  ...appearanceDefaults,...appearance,
  barHeightMode:appearance.barHeightMode??(appearance.barHeight!==undefined&&appearance.barHeight!==barHeightRange.initial?'custom':'auto'),
  horizontalAxisLine:appearance.horizontalAxisLine??previousLine,
  verticalAxisLine:appearance.verticalAxisLine??previousLine,
  labelPosition:appearance.labelPosition==='auto'?'outside' as const:appearance.labelPosition??appearanceDefaults.labelPosition,
 };
}
export function valueAxisVisibility(appearance:Pick<Required<KoboAppearance>,'valueAxis'>){
 return appearance.valueAxis==='hide'?{showticklabels:false,ticks:'' as const,title:{text:''}}:{};
}
export function chartAxisLines(appearance:Pick<Required<KoboAppearance>,'horizontalAxisLine'|'verticalAxisLine'>,axis:'x'|'y',numeric:boolean){
 const horizontal=appearance.horizontalAxisLine==='show',vertical=appearance.verticalAxisLine==='show';
 return {showline:axis==='x'?horizontal:vertical,zeroline:numeric&&(axis==='x'?vertical:horizontal)};
}
export function requestedChartHeight(appearance:Pick<KoboAppearance,'height'|'customHeight'>){
 return appearance.customHeight||appearance.height||0;
}
export function chartLegendPlacement(position:KoboAppearance['legend'],alignment:ChartAlignment,leftX=-.02,vertical:LegendVerticalAlignment='top'){
 const sideY=vertical==='top'?1:vertical==='middle'?.5:0;
 if(position==='left')return {orientation:'v',x:leftX,xanchor:'right',y:sideY,yanchor:vertical,yref:'paper'} as const;
 if(position==='right')return {orientation:'v',x:1.03,xanchor:'left',y:sideY,yanchor:vertical,yref:'paper'} as const;
 const top=position==='top';
 return {orientation:'h',x:alignment==='center'?.5:alignment==='right'?1:0,xanchor:alignment,
  y:top?.99:.01,yanchor:top?'top':'bottom',yref:'container'} as const;
}
// The narrower category bands also reduce the visible gap between answer rows.
const barGaps:Record<BarWidthPreset,number>={narrow:.24,medium:.23,standard:.2};
const columnGaps:Record<BarWidthPreset,number>={narrow:.28,medium:.23,standard:.2};
const columnBand:Record<BarWidthPreset,number>={narrow:.62,medium:.79,standard:1};
const barPitch:Record<BarWidthPreset,number>={narrow:.70,medium:.84,standard:1};
export function barWidthLayout({barWidth,customBarWidth,barSpacing,customBarSpacing=barSpacingRange.initial}:Pick<Required<KoboAppearance>,'barWidth'|'customBarWidth'>&Pick<KoboAppearance,'barSpacing'|'customBarSpacing'>,horizontal:boolean){
 const automaticSpacing=barSpacing!=='custom';
 const widthRatio=(customBarWidth-barWidthRange.min)/(barWidthRange.max-barWidthRange.min);
 const layout=barWidth==='custom'?{gap:(100-customBarWidth)/100,
  pitch:automaticSpacing?.70+.30*widthRatio:1,columnShare:automaticSpacing?.62+.38*widthRatio:1}:
  {gap:(horizontal?barGaps:columnGaps)[barWidth],pitch:barPitch[barWidth],columnShare:columnBand[barWidth]};
 if(barSpacing!=='custom')return {...layout,rowShare:1,captionShare:layout.columnShare};
 // Reserve room for the spacing slider and keep the occupied fraction of the full axis fixed.
 const occupied=(1-layout.gap)*(horizontal?1:layout.columnShare)*.8;
 const progress=Math.min(100,Math.max(0,customBarSpacing))/100;
 const share=occupied+(1-occupied)*progress;
 return {...layout,gap:1-occupied/share,columnShare:horizontal?1:share,rowShare:horizontal?share:1,captionShare:Math.max(.55,occupied)};
}
export function columnHeightShare({barHeight,barHeightMode}:Pick<ReturnType<typeof resolveAppearance>,'barHeight'|'barHeightMode'>){
 return barHeightMode==='custom'?Math.min(barHeightRange.max,Math.max(barHeightRange.min,barHeight))/100:1;
}
export function columnDomain(columnShare:number):[number,number]{
 const inset=(1-columnShare)/2;
 return [inset,1-inset];
}
export function fixedChartWidth(appearance?:KoboAppearance){
 const mode=appearance?.chartWidthMode;
 if(!mode||mode==='auto')return undefined;
 if(mode==='custom')return appearance.chartWidth??chartWidths.narrow;
 return chartWidthPresets[mode]?.width;
}
export const answerRowPadding:Record<AnswerSpacing,number>={compact:6,standard:14,spacious:28};
export function titleSpacingPoints(value:KoboAppearance['titleSpacing']){
 if(typeof value==='number')return value;
 return value===undefined?appearanceDefaults.titleSpacing:legacyTitleSpacing[value];
}
export const hideZeroPercentLabel=(percent:number|null|undefined,decimals:number,setting:KoboAppearance['zeroPercentLabels'])=>
 setting==='hide'&&percent!=null&&Math.abs(percent)<0.5*10**-decimals;
export function chartLabel(count:number,percent:number|null|undefined,mode:KoboAppearance['labels'],language:string,decimals=0,zeroPercentLabels?:KoboAppearance['zeroPercentLabels']){
 const number=(n:number)=>new Intl.NumberFormat(language,{maximumFractionDigits:2}).format(n);
 if((mode==='percent'||mode==='both')&&hideZeroPercentLabel(percent,decimals,zeroPercentLabels))return mode==='both'?number(count):'';
 const p=formatPercent(percent,decimals,language);
 return mode==='count'?number(count):mode==='percent'?p:mode==='both'?`${number(count)} / ${p}`:'';
}
