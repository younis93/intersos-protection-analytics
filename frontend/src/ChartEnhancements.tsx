import {useEffect,useId,useState} from 'react';
import {ChevronDown,Copy,Pencil,Plus,RotateCcw,Table2,Trash2} from 'lucide-react';
import {AppSelect} from './SelectionControls';
import KoboSettingsSelect from './KoboSettingsSelect';
import KoboAppearanceControls from './KoboAppearanceControls';
import {koboPalettes} from './koboCustomizeOptions';
import type {ChartTableOptions,KoboAppearance} from './koboAppearance';
import './chartEnhancements.css';

type Change = (appearance:KoboAppearance)=>void;
const showHide:[string,string][]=[['show','Show'],['hide','Hide']];
const roundedBarRadius=6;
export function ChartEnhancements({value={},onChange,bars,canSwitch,hasBreakdown,canTable=true}:{
  value?:KoboAppearance;onChange:Change;bars:boolean;canSwitch:boolean;hasBreakdown:boolean;canTable?:boolean;
}){
  const [customRadius,setCustomRadius]=useState(false);
  const radius=value.barCornerRadius??0;
  const mode=customRadius||radius!==0&&radius!==roundedBarRadius?'custom':radius===roundedBarRadius?'rounded':'square';
  return <>
    {bars&&<section className="kobo-setting-group"><h3>Bar corners</h3>
      <AppSelect label="Corner shape" preserveOrder value={mode} options={[[ 'square','Square'],['rounded','Rounded'],['custom','Custom']]} onChange={next=>{
        setCustomRadius(next==='custom');
        onChange({...value,barCornerRadius:next==='square'?0:next==='rounded'?roundedBarRadius:radius||roundedBarRadius});
      }}/>
      {mode==='custom'&&<label className="chart-corner-radius">Corner radius <output>{radius} px</output>
        <input type="range" min={0} max={24} value={radius} aria-valuetext={radius+' pixels'} onChange={event=>onChange({...value,barCornerRadius:event.target.valueAsNumber})}/>
      </label>}
    </section>}
    {hasBreakdown&&<section className="kobo-setting-group"><h3>Chart layout</h3>
      <label className="chart-setting-toggle"><input type="checkbox" checked={canSwitch&&!!value.switchAxes} disabled={!canSwitch}
        onChange={event=>onChange({...value,switchAxes:event.target.checked})}/>Switch rows and columns</label>
      {!canSwitch&&<small>Switching is available for charts with a compatible category and series breakdown.</small>}
    </section>}
    {canTable&&<ChartTableControls value={value.chartTable} onChange={chartTable=>onChange({...value,chartTable})}/>}
  </>;
}

export function ChartTableControls({value={},onChange}:{value?:ChartTableOptions;onChange:(value:ChartTableOptions)=>void}){
  return <section className="kobo-setting-group chart-table-panel"><h3><Table2 size={16} aria-hidden="true"/> Data table</h3>
    <KoboSettingsSelect label="Data table below chart" value={value.visible?'show':'hide'} options={showHide} onChange={mode=>onChange({...value,visible:mode==='show'})}/>
    {value.visible&&<details className="chart-table-settings"><summary>Advanced table options <ChevronDown size={15} aria-hidden="true"/></summary>
      <div className="chart-table-option-group"><h4>Values</h4>
        <AppSelect label="Table values" preserveOrder value={value.values??'count'} options={[[ 'count','Counts'],['percent','Percentages'],['both','Both']]} onChange={values=>onChange({...value,values:values as ChartTableOptions['values']})}/>
        <label className="chart-setting-toggle chart-table-total-toggle"><input type="checkbox" checked={!!value.totals} onChange={event=>onChange({...value,totals:event.target.checked})}/>Show totals</label>
      </div>
      <div className="chart-table-option-group"><h4>Labels</h4>
        <KoboSettingsSelect label="Single value label" value={value.hideValueLabel?'hide':'show'} options={showHide}
          onChange={mode=>onChange({...value,hideValueLabel:mode==='hide'})}/>
        {!value.hideValueLabel&&<div className="chart-table-label-field"><label>Value label text
          <input type="text" dir="auto" maxLength={80} value={value.valueLabel??''} placeholder="Automatic"
            onChange={event=>onChange({...value,valueLabel:event.target.value})}/>
        </label></div>}
      </div>
      <div className="chart-table-option-group"><h4>Layout</h4>
        <KoboSettingsSelect label="Table density" value={value.density??'standard'} options={[[ 'compact','Compact'],['standard','Standard']]} onChange={density=>onChange({...value,density:density as ChartTableOptions['density']})}/>
        <AppSelect label="Category limit" preserveOrder value={String(value.limit??20)} options={[[ '10','10 categories'],['20','20 categories'],['50','50 categories'],['0','All categories']]} onChange={limit=>onChange({...value,limit:Number(limit) as ChartTableOptions['limit']})}/>
      </div>
    </details>}
  </section>;
}

export type StyleFormat={appearance:KoboAppearance;palette?:string};
type ChartStyle=StyleFormat&{id:string;name:string;description?:string};
const styleKey='analysis-chart-styles-v1';
const presets:ChartStyle[]=[
  {id:'default',name:'Default',description:'Restore the workspace’s standard chart format.',appearance:{}},
  {id:'rounded',name:'Rounded',description:'Rounded bar corners in the workspace colors.',appearance:{barCornerRadius:roundedBarRadius}},
  {id:'clean',name:'Clean',description:'Lightweight charts for everyday analysis.',palette:'Balanced',appearance:{barCornerRadius:4,grid:'hide',labels:'auto'}},
  {id:'report',name:'Report',description:'A balanced layout for written reports.',palette:'Ocean',appearance:{barCornerRadius:3,grid:'show',fontSize:12,legend:'bottom'}},
  {id:'presentation',name:'Presentation',description:'Larger text and centered labels for slides.',palette:'Jewel',appearance:{barCornerRadius:8,fontSize:18,titleSize:32,labelPosition:'center',grid:'hide'}},
  {id:'compact',name:'Compact',description:'Fit more categories into a smaller space.',palette:'Coastal',appearance:{barWidth:'narrow',answerSpacing:'compact',height:320,fontSize:10,grid:'hide',chartTable:{density:'compact'}}},
  {id:'contrast',name:'High Contrast',description:'Distinct colors and clear reference lines.',palette:'Contrast',appearance:{fontSize:14,labels:'count',grid:'show',legend:'top'}},
  {id:'chart-table',name:'Chart + Data Table',description:'Show the chart with its exact counts below.',palette:'Ocean',
    appearance:{barCornerRadius:4,grid:'hide',chartTable:{visible:true,values:'count',density:'compact',limit:20}}},
  {id:'minimal',name:'Minimal',description:'A quiet view for comparing shapes and trends.',palette:'Solid blue',appearance:{labels:'hidden',legend:'hidden',grid:'hide',verticalAxisLine:'hide',horizontalAxisLine:'hide',valueAxis:'hide'}},
];

function styleAppearance(appearance:KoboAppearance){
  const {title,switchAxes,metric,bars,...format}=appearance;
  return format;
}
function readStyles():ChartStyle[]{
  try{
    const parsed:unknown=JSON.parse(localStorage.getItem(styleKey)??'[]');
    return Array.isArray(parsed)?parsed.filter(style=>style&&typeof style.id==='string'&&typeof style.name==='string'&&style.appearance&&typeof style.appearance==='object'):[];
  }catch{return []}
}

export function styleForChart(format:StyleFormat,current:KoboAppearance,isDefault=false):StyleFormat{
  const {title,switchAxes,metric,bars}=current;
  const appearance=styleAppearance(format.appearance);
  if(isDefault&&current.chartTable!==undefined)appearance.chartTable=current.chartTable;
  return {palette:format.palette,appearance:{...appearance,
    ...(title!==undefined?{title}:{}),...(switchAxes!==undefined?{switchAxes}:{}),
    ...(metric!==undefined?{metric}:{}),...(bars!==undefined?{bars}:{}),
  }};
}

export function ChartStyleUndoButton({onUndo}:{onUndo:()=>void}){
  return <button type="button" className="soft chart-style-undo" onClick={onUndo}><RotateCcw size={14} aria-hidden="true"/> Undo style</button>;
}

export function ChartStyleGallery({value,onApply,onPreview,defaultColors}:{value:StyleFormat;onPreview:(format:StyleFormat|null)=>void;onApply:(format:StyleFormat,isDefault:boolean)=>void;defaultColors?:string[]}){
  const [styles,setStyles]=useState(readStyles);
  const [editing,setEditing]=useState<ChartStyle|null>(null);
  const editingAppearance=editing?.appearance,editingPalette=editing?.palette;
  useEffect(()=>{
    onPreview(editingAppearance?{appearance:editingAppearance,palette:editingPalette}:null);
    return ()=>onPreview(null);
  },[editingAppearance,editingPalette,onPreview]);
  const [deleting,setDeleting]=useState<string|null>(null);
  const [notice,setNotice]=useState('');
  const nameId=useId();
  const save=(next:ChartStyle[],message:string)=>{
    try{localStorage.setItem(styleKey,JSON.stringify(next));setStyles(next);setNotice(message);return true}
    catch{setNotice('Chart styles could not be saved on this device.');return false}
  };
  const start=(format:StyleFormat,name='')=>setEditing({id:globalThis.crypto.randomUUID(),name,palette:format.palette,appearance:styleAppearance(format.appearance)});
  const apply=(style:ChartStyle)=>{
    const isDefault=style.id==='default';
    setEditing(null);
    onApply(styleForChart(style,value.appearance,isDefault),isDefault);
    setNotice('');
  };
  const card=(style:ChartStyle,builtIn:boolean)=>{
    const colors=koboPalettes.find(palette=>palette.name===style.palette)?.colors??defaultColors??koboPalettes[0].colors;
    return <article className="chart-style-card" key={style.id}>
      <button className="chart-style-preview" type="button" onClick={()=>apply(style)} aria-label={'Apply '+style.name+' style'}>
        <span className="chart-style-thumbnail" aria-hidden="true">
          <span className={'chart-style-sample'+(style.appearance.grid==='show'?' has-grid':'')}>
            {[45,80,62,94].map((height,index)=><i key={index} style={{height:height+'%',background:colors[index%colors.length],borderRadius:(style.appearance.barCornerRadius??0)+'px'}}/>)}
          </span>
          {style.appearance.chartTable?.visible&&<span className="chart-style-sample-table">{[45,80,62,94].map(count=><span key={count}>{count}</span>)}</span>}
        </span>
        <span className="chart-style-caption"><strong>{style.name}</strong>
          {style.description&&<small>{style.description}</small>}
        </span>
      </button>
      <div className="chart-style-actions">
        <button type="button" className="soft" aria-label={'Duplicate '+style.name} title="Duplicate" onClick={()=>start(style,style.name+' copy')}><Copy size={15}/></button>
        {!builtIn&&<>
          <button type="button" className="soft" aria-label={'Edit '+style.name} title="Edit" onClick={()=>setEditing({...style})}><Pencil size={15}/></button>
          <button type="button" className="soft" aria-label={'Delete '+style.name} title="Delete" onClick={()=>setDeleting(style.id)}><Trash2 size={15}/></button>
        </>}
      </div>
      {deleting===style.id&&<div className="chart-style-delete"><small>Delete this saved style?</small>
        <button type="button" className="soft" onClick={()=>setDeleting(null)}>Cancel</button>
        <button type="button" className="soft" onClick={()=>{if(save(styles.filter(item=>item.id!==style.id),'Style deleted.'))setDeleting(null)}}>Delete</button>
      </div>}
    </article>;
  };
  return <div className="chart-style-gallery">
    <h3>Built-in styles</h3><div className="chart-style-grid">{presets.map(style=>card(style,true))}</div>
    <div className="kobo-color-section-heading"><h3>Saved styles</h3><button type="button" className="soft" onClick={()=>start(value)}><Plus size={15}/> Save current style</button></div>
    {!!styles.length&&<div className="chart-style-grid">{styles.map(style=>card(style,false))}</div>}
    {editing&&<section className="kobo-setting-group chart-style-editor">
      <h3>{styles.some(style=>style.id===editing.id)?'Edit saved style':'New chart style'}</h3>
      <div className="kobo-appearance-control"><label htmlFor={nameId}>Style name<input id={nameId} value={editing.name} maxLength={60} onChange={event=>setEditing({...editing,name:event.target.value})}/></label></div>
      <details className="chart-table-settings"><summary>Advanced style settings</summary>
        <AppSelect label="Palette" preserveOrder value={editing.palette??''} options={[[ '','Default'],...koboPalettes.map(({name,label})=>[name,label??name] as [string,string])]} onChange={palette=>setEditing({...editing,palette:palette||undefined})}/>
        <KoboAppearanceControls value={editing.appearance} showTitle={false} chart="column" breakdowns onChange={appearance=>setEditing({...editing,appearance:styleAppearance(appearance)})}/>
        <ChartEnhancements value={editing.appearance} bars canSwitch={false} hasBreakdown={false} onChange={appearance=>setEditing({...editing,appearance})}/>
      </details>
      <div className="chart-style-actions"><button type="button" className="soft" onClick={()=>setEditing(null)}>Cancel</button>
        <button type="button" className="primary" disabled={!editing.name.trim()} onClick={()=>{
          const entry={...editing,name:editing.name.trim()};
          const next=styles.some(style=>style.id===entry.id)?styles.map(style=>style.id===entry.id?entry:style):[...styles,entry];
          if(save(next,'Style saved.'))setEditing(null);
        }}>Save style</button></div>
    </section>}
    {notice&&<p role="status">{notice}</p>}
  </div>;
}
