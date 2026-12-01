import {AnimatedActionIcon} from './AnimatedActionIcon';
import {AnimatedSectionIcon} from './AnimatedNavigationIcon';
import {SharedFilterDrawer} from './SharedFilterDrawer';
import {ChartFrame,plotConfig,chartAccent,chartInk as ink,chartGrid as grid} from './ChartPrimitives';
import {ValueTable} from "./ValueTable";
import {useEffect,useMemo,useState} from 'react';
import Plot from './LazyPlot';
import {ChevronDown,LayoutDashboard,Search,SlidersHorizontal,Table2,X} from 'lucide-react';
import {getStudio,getLegalExplorerFilters} from './api';
import {AppSelect} from './SelectionControls';
import {ExportButtons} from './ChartComponents';
import {formatNumber, formatPercent} from './formatting';
import {transformStudioResult,type StudioView} from './studioChart';
import {formatYearMonthFilterValue} from './dateFormat';
import StudioExport from './StudioExport';
import StudioCustomize,{BuilderPlot} from './StudioCustomize';
import {buildBuilderChart,builderChartTypes,chartUnavailable,defaultBuilderChart,selectBuilderType} from './builderChart';
import type {Filters,Measure,Metadata,StudioChartOptions,StudioLabelMode,StudioOrientation,StudioResult,StudioSort,StudioTopN,StudioValueMode,Theme} from './types';

type ChartType='bar'|'stacked'|'line'|'donut'|'heatmap'|'table';
const label=(value:string)=>value.replaceAll('_',' ').replace(/\b\w/g,letter=>letter.toUpperCase());
const palette=['#315ea8','#2f8f68','#d4852f','#7759b8','#c94f68','#16858d','#9b6b35','#526d8d'];
const defaultText=['#ffffff','#ffffff','#172334','#ffffff','#ffffff','#ffffff','#ffffff','#ffffff'];
const defaultOptions:StudioChartOptions={sort:'value-desc',topN:'all',valueMode:'count',labelMode:'auto',orientation:'horizontal'};
const filterValueLabel=formatYearMonthFilterValue;

export default function Studio({metadata,theme,sourceOptions,studioLoader,excludeFields,customizeCharts=false}:{metadata:Metadata;theme:Theme;sourceOptions?:[string,string][];studioLoader?:typeof getStudio;excludeFields?:(field:string)=>boolean;customizeCharts?:boolean}){
  const sources=sourceOptions||[['assessment','Assessments'],['services','Legal Services'],['deportation','Deportation']];
  const initialSource=sources[0]?.[0]||'',initialRow=metadata.pages[initialSource]?.dimensions?.[0]||'';
  const [source,setSource]=useState(initialSource),[row,setRow]=useState(initialRow),[column,setColumn]=useState(''),[secondColumn,setSecondColumn]=useState(''),[measure,setMeasure]=useState<Measure>('records'),[chartType,setChartType]=useState<ChartType>('bar'),[filters,setFilters]=useState<Filters>({}),[drawer,setDrawer]=useState(false),[filterSearch,setFilterSearch]=useState(''),[availableFilters,setAvailableFilters]=useState<Record<string,string[]>>({}),[result,setResult]=useState<StudioResult|null>(null),[busy,setBusy]=useState(true),[error,setError]=useState(''),[graph,setGraph]=useState<any>(null);
  const [options,setOptions]=useState<StudioChartOptions>(defaultOptions);
  const [customColors,setCustomColors]=useState(false),[markColors,setMarkColors]=useState<Record<string,string>>({}),[textColors,setTextColors]=useState<Record<string,string>>({});
  const [builderChart,setBuilderChart]=useState(defaultBuilderChart);
  const [customizing,setCustomizing]=useState(false);
  const [chartNotice,setChartNotice]=useState('');
  const sourceMeta=metadata.pages[source];
  const dimensions=useMemo(()=>(sourceMeta?.dimensions||Object.keys(sourceMeta?.filters||{})).filter(field=>!excludeFields?.(field)),[sourceMeta,excludeFields]);
  const activeCount=Object.values(filters).reduce((total,values)=>total+values.length,0);
  const hasSeries=Boolean(column);

  useEffect(()=>{if(!sources.some(([id])=>id===source))setSource(sources[0]?.[0]||'')},[sources,source]);
  useEffect(()=>{setFilters({});setColumn('');setSecondColumn('');setMeasure('records');setResult(null);setRow(metadata.pages[source]?.dimensions?.[0]||'')},[source,metadata]);
  useEffect(()=>{const controller=new AbortController();getLegalExplorerFilters(source,controller.signal,filters).then(result=>{if(!controller.signal.aborted)setAvailableFilters(Object.fromEntries(result.columns.filter(column=>!excludeFields?.(column.name)).map(column=>[column.name,column.values])))}).catch(reason=>{if(!controller.signal.aborted)setError(reason.message||"Unable to load filter options")});return()=>controller.abort()},[source,filters,sourceMeta,excludeFields]);
  const pivotSecond=chartType==='table'?secondColumn:'';
  useEffect(()=>{if(!source||!row||!dimensions.includes(row)||(column&&!dimensions.includes(column))||(pivotSecond&&!dimensions.includes(pivotSecond))){setBusy(false);return}const controller=new AbortController();setBusy(true);setError('');(studioLoader||getStudio)(source,row,column,filters,measure,controller.signal,pivotSecond).then(next=>{if(!controller.signal.aborted)setResult(next)}).catch(reason=>{if(!controller.signal.aborted&&reason.name!=='AbortError'){setError(reason.message);if(customizeCharts)setResult(null)}}).finally(()=>{if(!controller.signal.aborted)setBusy(false)});return()=>controller.abort()},[source,row,column,pivotSecond,filters,measure,studioLoader,dimensions,customizeCharts]);
  useEffect(()=>{setOptions(current=>({...current,orientation:chartType==='bar'?'horizontal':chartType==='stacked'?'vertical':current.orientation,valueMode:!column&&['percent-row','percent-series'].includes(current.valueMode)?'percent-total':current.valueMode}))},[chartType,column]);

  useEffect(()=>{
    if(!customizeCharts)return;
    const reason=chartUnavailable(builderChart.type,hasSeries);
    const needsTotal=!hasSeries&&['percent-row','percent-series'].includes(builderChart.options.valueMode);
    if(reason)setChartNotice(reason+' Switched to Ranked bar.');
    if(reason||needsTotal)setBuilderChart(current=>{
      const next=reason?selectBuilderType(current,'bar'):current;
      return needsTotal?{...next,options:{...next.options,valueMode:'percent-total'}}:next;
    });
  },[customizeCharts,hasSeries,builderChart.type,builderChart.options.valueMode]);

  const chartTitle=label(row)+(column?' by '+label(column):'');
  const builderSpec=useMemo(()=>customizeCharts&&chartType!=='table'&&!busy&&!chartUnavailable(builderChart.type,hasSeries)
    ?buildBuilderChart(result,builderChart,theme,chartTitle):null,[customizeCharts,chartType,busy,hasSeries,result,builderChart,theme,chartTitle]);
  const view=useMemo(()=>result&&(!customizeCharts||chartType==='table')?transformStudioResult(result,options):null,[result,options,customizeCharts,chartType]);
  const colorKeys=useMemo(()=>view?(view.columns.length>1?view.columns:view.rows):[],[view]);
  const chart=useMemo(()=>buildChart(view,chartType,theme,options,customColors?markColors:{},customColors?textColors:{}),[view,chartType,theme,options,customColors,markColors,textColors]);
  const setOption=<K extends keyof StudioChartOptions>(key:K,value:StudioChartOptions[K])=>setOptions(current=>({...current,[key]:value}));
  const valueOptions:[string,string][]=hasSeries
    ?[['count','Count'],['percent-total','% of filtered total'],['percent-series','% within series'],['percent-row','% within row']]
    :[['count','Count'],['percent-total','% of filtered total']];
  const showOrientation=chartType==='bar'||chartType==='stacked';
  const showLabels=!['table','heatmap'].includes(chartType);

  if(!sources.length||!sourceMeta)return <div className="legal-empty glass"><LayoutDashboard/><h3>Custom Builder is unavailable</h3><p>No loaded source sheet is available for analysis.</p></div>;
  return <>
    <div className="studio-toolbar glass">
      <div className="studio-heading"><AnimatedSectionIcon Icon={LayoutDashboard} iconStyle="layout-dashboard" size={25}/><div><strong>Analysis builder</strong><span>Choose a source, one or two dimensions, and a visual.</span></div></div>
      <div className="studio-controls">
        <Select label="Source sheet" value={source} onChange={setSource} options={sources}/>
        <Select label="Rows / X-axis" value={row} onChange={setRow} options={dimensions.map(dimension=>[dimension,label(dimension)])} searchable/>
        <Select label="Columns / Series" value={column} onChange={setColumn} options={[['','None'],...dimensions.filter(dimension=>dimension!==row).map(dimension=>[dimension,label(dimension)] as [string,string])]} searchable/>
        {chartType==='table'&&<Select label="Second columns" value={secondColumn} onChange={setSecondColumn} options={[['','None'],...dimensions.filter(dimension=>dimension!==row&&dimension!==column).map(dimension=>[dimension,label(dimension)] as [string,string])]} searchable/>}
        <Select label="Measure" value={measure} onChange={value=>setMeasure(value as Measure)} options={source==='deportationrecords'?[['records','PN IDs']]:[['records',source==='legalservices'?'Service IDs':source==='beneficiaries'?'Case IDs':'Assessment IDs'],['beneficiaries','Unique beneficiaries']]}/>
        {customizeCharts?<AppSelect label="Output" preserveOrder value={chartType==='table'?'table':builderChart.type}
          options={[...builderChartTypes.filter(([type])=>!chartUnavailable(type,hasSeries)),['table','Pivot table']]}
          onChange={value=>{
            setChartNotice('');
            if(value==='table'){setChartType('table');return}
            const choice=builderChartTypes.find(([type])=>type===value);
            if(choice){setChartType('bar');setBuilderChart(current=>selectBuilderType(current,choice[0]))}
          }}/>:<Select label="Output" value={chartType} onChange={value=>setChartType(value as ChartType)} options={[['bar','Ranked bar'],['stacked','Stacked bar'],['line','Line'],['donut','Donut'],['heatmap','Heatmap'],['table','Pivot table']]}/>}
      </div>
      {chartNotice&&chartType!=='table'&&<p className="builder-chart-notice" role="status">{chartNotice}</p>}
      {(!customizeCharts||chartType==='table')&&<section className="studio-options" aria-label="Chart options">
        <SlidersHorizontal className="studio-options-icon" aria-hidden="true"/>
        <div className="studio-option-grid">
          <Select label="Sort categories" value={options.sort} onChange={value=>setOption('sort',value as StudioSort)} options={[['value-desc','Value: high to low'],['value-asc','Value: low to high'],['label-asc','Label: A to Z'],['label-desc','Label: Z to A'],['source','Source order']]}/>
          <Select label="Categories" value={String(options.topN)} onChange={value=>setOption('topN',value==='all'?'all':Number(value) as StudioTopN)} options={[['all','All categories'],['5','Top 5 + Other'],['10','Top 10 + Other'],['15','Top 15 + Other'],['20','Top 20 + Other']]}/>
          <Select label="Values" value={options.valueMode} onChange={value=>setOption('valueMode',value as StudioValueMode)} options={valueOptions}/>
          {showLabels&&<Select label="Data labels" value={options.labelMode} onChange={value=>setOption('labelMode',value as StudioLabelMode)} options={[['auto','Automatic'],['show','Always show'],['hide','Hide']]}/>}
          {showOrientation&&<Select label="Orientation" value={options.orientation} onChange={value=>setOption('orientation',value as StudioOrientation)} options={[['horizontal','Horizontal'],['vertical','Vertical']]}/>}
        </div>
      </section>}
      <div className="studio-actions studio-shared-filter-actions"><button className="primary" onClick={()=>setDrawer(true)}><AnimatedActionIcon type="filters"/>Filters {activeCount>0&&<b>{activeCount}</b>}</button><button className="soft" disabled={!activeCount} onClick={()=>setFilters({})}><AnimatedActionIcon type="reset"/>Reset</button></div>
      {!customizeCharts&&theme==='multicolor'&&chartType!=='table'&&<section className="studio-color-panel"><div className="studio-color-head"><div><strong>Answer colors</strong><span>Use the curated palette or customize chart and label colors independently.</span></div><label className="color-toggle"><input type="checkbox" checked={customColors} onChange={event=>setCustomColors(event.target.checked)}/><i/><span>Custom colors</span></label></div>{customColors&&<div className="studio-color-grid">{colorKeys.map((key,index)=><div className="answer-color" key={key}><span title={key}>{key}</span><label>Chart<input type="color" value={markColors[key]||palette[index%palette.length]} onChange={event=>setMarkColors(colors=>({...colors,[key]:event.target.value}))}/></label><label>Text<input type="color" value={textColors[key]||defaultText[index%defaultText.length]} onChange={event=>setTextColors(colors=>({...colors,[key]:event.target.value}))}/></label></div>)}</div>}</section>}
    </div>
    {error&&<div className="error glass">{error}</div>}
    <article className="studio-canvas glass">
      <div className="card-title">
        <div>
          <h3 className={customizeCharts&&chartType!=='table'&&builderSpec?'sr-only':undefined}>{builderSpec?.title||chartTitle}</h3>
          <p>{result?formatNumber(result.total)+' filtered '+(measure==='beneficiaries'?'beneficiaries':'records')+(customizeCharts?'':' · 2026 YTD'):''}</p>
        </div>
        <div className="chart-actions">
          {chartType!=='table'&&<>
            {customizeCharts&&<button type="button" className="primary builder-customize-button" disabled={busy} onClick={()=>setCustomizing(true)}><SlidersHorizontal size={18} aria-hidden="true"/> Customize chart</button>}
            {!customizeCharts&&<ExportButtons graph={graph} title={chartTitle}/>}
          </>}
          {customizeCharts&&<StudioExport graph={builderSpec&&graph?.isConnected?graph:null} title={builderSpec?.title||chartTitle}
            chartTable={builderSpec?.table} view={builderSpec?.view??view} rowLabel={label(row)} table={chartType==='table'} busy={busy}/>}
          {(!customizeCharts||chartType==='table')&&<span className="studio-badge"><Table2/>{chartType==='table'?'Pivot':'Interactive chart'}</span>}
        </div>
      </div>
      {busy&&(customizeCharts||!result)?<div className="loading"><div/><span>Building analysis…</span></div>
        :chartType==='table'?<StudioTable view={view}/>
        :customizeCharts?(builderSpec?<BuilderPlot spec={builderSpec} settings={builderChart} onGraph={setGraph}
          onColor={(key,value)=>setBuilderChart(current=>({...current,marks:{...current.marks,[key]:value}}))}/>:<p className="builder-chart-notice">No data for the current selection.</p>)
        :chart&&<ChartFrame className="studio-plot"><Plot key={source+'-'+row+'-'+column+'-'+chartType+'-'+theme} useResizeHandler onInitialized={(_,graphDiv)=>setGraph(graphDiv)} data={chart.data as any} layout={chart.layout as any} config={plotConfig} style={{width:'100%',height:'100%'}}/></ChartFrame>}
    </article>
    {customizing&&<StudioCustomize settings={builderChart} result={result} theme={theme} title={chartTitle} hasBreakdown={hasSeries}
      onClose={()=>setCustomizing(false)} onApply={next=>{setBuilderChart(next);setChartNotice('');setCustomizing(false)}}/>}
    {drawer&&<SharedFilterDrawer title="Filter Custom Builder" eyebrow="ANALYTICS STUDIO FILTERS" onClose={()=>setDrawer(false)} onReset={()=>setFilters({})} resetDisabled={!activeCount} search={filterSearch} onSearchChange={setFilterSearch}
      fields={Object.entries(availableFilters).map(([field,values])=>({key:field,label:label(field),values,selected:filters[field]||[],formatCaption:(value:string)=>filterValueLabel(field,value),onChange:(items:string[])=>setFilters(current=>({...current,[field]:items}))}))}/>}
  </>;
}

function Select({label:caption,value,onChange,options,searchable=false}:{label:string;value:string;onChange:(value:string)=>void;options:string[][];searchable?:boolean}){return <AppSelect label={caption} value={value} onChange={onChange} options={options as [string,string][]} searchable={searchable}/>}
const valueTitle=(mode:StudioValueMode)=>mode==='count'?'Count':mode==='percent-total'?'Percent of filtered total':mode==='percent-series'?'Percent within series':'Percent within row';
const valueText=(value:number,mode:StudioValueMode)=>mode==='count'?formatNumber(value):`${value.toFixed(1)}%`;
const shortChartLabel=(value:string,limit=42)=>value.length<=limit?value:`${value.slice(0,limit-1).trimEnd()}…`;

function buildChart(view:StudioView|null,type:ChartType,theme:Theme,options:StudioChartOptions,marks:Record<string,string>,texts:Record<string,string>){
  if(!view||!view.cells.length)return null;
  const {rows,columns}=view;
  const cell=(row:string,column:string)=>view.cells.find(item=>item.row===row&&item.column===column)!;
  const percentageAxis=options.valueMode!=='count';
  const axis={gridcolor:grid(theme),fixedrange:true,automargin:true,ticksuffix:percentageAxis?'%':undefined};
  const common={autosize:true,height:560,margin:{l:90,r:35,t:35,b:90},paper_bgcolor:'rgba(0,0,0,0)',plot_bgcolor:'rgba(0,0,0,0)',font:{family:'DM Sans,Segoe UI,sans-serif',color:ink(theme)},dragmode:false,uirevision:'studio',xaxis:{...axis},yaxis:{...axis},legend:{orientation:'h',y:1.08,font:{size:10}},showlegend:columns.length>1};
  const custom=(item:ReturnType<typeof cell>)=>[item.count,item.displayPercent*100,item.totalShare*100,item.value];
  const selectedHover=options.valueMode==='count'?'':`<br>${valueTitle(options.valueMode)}: %{customdata[3]:.1f}%`;
  const hover=(series:string,categoryToken:string)=>`${categoryToken}${columns.length>1?`<br>Series: ${series}`:''}<br>Count: %{customdata[0]:,.0f}${selectedHover}<br>Share of filtered total: %{customdata[2]:.1f}%<extra></extra>`;
  if(type==='heatmap'&&columns.length>1)return{data:[{type:'heatmap',x:columns,y:rows,z:rows.map(row=>columns.map(column=>cell(row,column).value)),customdata:rows.map(row=>columns.map(column=>custom(cell(row,column)))),colorscale:[[0,theme==='forest'?'#edf5ef':'#edf2fb'],[1,marks[columns[0]]||(theme==='forest'?chartAccent(theme):'#315ea8')]],colorbar:{title:percentageAxis?'%':'Count'},hovertemplate:`%{y}<br>Series: %{x}<br>Count: %{customdata[0]:,.0f}${selectedHover}<br>Share of filtered total: %{customdata[2]:.1f}%<extra></extra>`}],layout:common};
  if(type==='donut'&&columns.length===1)return{data:[{type:'pie',labels:rows,values:rows.map(row=>cell(row,columns[0]).count),hole:.58,textinfo:options.labelMode==='hide'?'none':options.labelMode==='show'?'label+percent':'percent',marker:{colors:rows.map((row,index)=>marks[row]||palette[index%palette.length])},textfont:{color:rows.map((row,index)=>texts[row]||defaultText[index%defaultText.length])},customdata:rows.map(row=>custom(cell(row,columns[0]))),hovertemplate:`%{label}<br>Count: %{customdata[0]:,.0f}<br>Percent of filtered total: %{customdata[2]:.1f}%<extra></extra>`}],layout:{...common,margin:{l:30,r:30,t:30,b:30},showlegend:false}};
  const horizontal=(type==='bar'||type==='stacked')&&options.orientation==='horizontal';
  const traces=columns.map((column,index)=>{
    const single=columns.length===1;
    const items=rows.map(row=>cell(row,column));
    const values=items.map(item=>item.value);
    const labels=options.labelMode==='hide'?undefined:options.labelMode==='show'||rows.length<=12?values.map(value=>valueText(value,options.valueMode)):undefined;
    return {type:type==='line'?'scatter':'bar',orientation:horizontal?'h':undefined,mode:type==='line'?'lines+markers+text':undefined,name:shortChartLabel(column,30),x:horizontal?values:rows,y:horizontal?rows:values,text:labels,textposition:type==='line'?'top center':horizontal?'outside':'auto',cliponaxis:false,marker:{color:single?rows.map((row,rowIndex)=>marks[row]||palette[rowIndex%palette.length]):marks[column]||palette[index%palette.length]},line:{width:3,color:marks[column]||palette[index%palette.length]},textfont:{color:single?rows.map((row,rowIndex)=>texts[row]||defaultText[rowIndex%defaultText.length]):texts[column]||defaultText[index%defaultText.length]},customdata:items.map(custom),hovertemplate:hover(column,horizontal?'%{y}':'%{x}')};
  });
  const categoryTicks={tickmode:'array',tickvals:rows,ticktext:rows.map(row=>shortChartLabel(row))};
  const layout=horizontal?{...common,margin:{...common.margin,l:210},xaxis:{...axis,title:valueTitle(options.valueMode)},yaxis:{gridcolor:grid(theme),fixedrange:true,automargin:false,autorange:'reversed',...categoryTicks},barmode:type==='stacked'?'stack':'group'}:{...common,xaxis:{...axis,...categoryTicks,tickangle:rows.some(row=>row.length>18)?-35:0},yaxis:{...axis,title:valueTitle(options.valueMode)},barmode:type==='stacked'?'stack':'group'};
  return {data:traces,layout};
}

function StudioTable({view}:{view:StudioView|null}){
  if(!view)return null;
  return <div className="table-wrap studio-table"><ValueTable><thead><tr><th>Category</th>{view.columns.map(column=><th key={column}>{column}</th>)}<th>Total</th></tr></thead><tbody>{view.rows.map(row=>{const cells=view.columns.map(column=>view.cells.find(cell=>cell.row===row&&cell.column===column)!);const total=cells.reduce((sum,cell)=>sum+cell.count,0);return <tr key={row}><td>{row}</td>{cells.map(cell=><td key={cell.column}>{formatNumber(cell.count)} · {formatPercent(cell.totalShare)}</td>)}<td><strong>{formatNumber(total)}</strong></td></tr>})}</tbody></ValueTable></div>;
}
import './studio.css';
