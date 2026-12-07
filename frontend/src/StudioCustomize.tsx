import {undoChartStyle,type StyleChange} from './chartStyleUndo';
import {columnTableLayout,hasColumnTable,tableLegend} from './chartTableAlignment';
import {useColumnTableAxis} from './useColumnTableAxis';
import ChartDataTable from './ChartDataTable';
import {ChartEnhancements,ChartStyleGallery,ChartStyleUndoButton,styleForChart,type StyleFormat} from './ChartEnhancements';
import {useEffect, useId, useMemo, useRef, useState} from 'react';
import {BarChart3, ChartBarDecreasing, ChartColumn, ChartColumnStacked, ChartLine, ChartPie, Copy, Grid2X2, Palette, RotateCcw, SlidersHorizontal, X} from 'lucide-react';
import Plot from './LazyPlot';
import {plotConfig} from './ChartPrimitives';
import {AppSelect} from './SelectionControls';
import KoboSettingsSelect from './KoboSettingsSelect';
import KoboColorControl from './KoboColorControl';
import KoboColorPickerDialog from './KoboColorPickerDialog';
import {rememberChartColor} from './koboRecentColors';
import {koboPalettes, normalizeHex} from './koboCustomizeOptions';
import {koboThemePalette} from './koboThemeColors';
import KoboTitleFormatting from './KoboTitleFormatting';
import {ChartDimensionSlider, gridlineChoice} from './KoboAppearanceControls';
import {barSpacingRange, barWidthRange, chartHeights, chartWidthPresets, chartWidths, koboChartFonts, resolveAppearance, type KoboAppearance} from './koboAppearance';
import {
  buildBuilderChart, builderChartTypes, builderPalettes, chartUnavailable, defaultBuilderChart,
  isBuilderBar, isCircular, selectBuilderType, type BuilderChartSettings, type BuilderChartSpec, type BuilderChartType,
} from './builderChart';
import type {StudioChartOptions, StudioResult, Theme} from './types';
import './koboCustomize.css';
import './koboDialogActions.css';
import './studioCustomize.css';

const sections = [
  {label:'Chart & values', Icon:BarChart3}, {label:'Appearance', Icon:SlidersHorizontal}, {label:'Colors', Icon:Palette}, {label:'Styles', Icon:Copy},
] as const;
const chartIcons: Record<BuilderChartType, typeof BarChart3> = {
  bar:ChartBarDecreasing, column:ChartColumn, stacked:ChartColumnStacked, 'percent-stacked':ChartColumnStacked,
  line:ChartLine, pie:ChartPie, donut:ChartPie, heatmap:Grid2X2,
};
const panes = ['settings', 'preview'] as const;
function SettingsSelect({choices, ...props}: {
  label: string;
  value: string;
  choices: string[][];
  onChange: (value: string) => void;
}) {
  return <KoboSettingsSelect {...props} options={choices.map(([value, label])=>[value,label])}/>;
}
const sorts = [['value-desc','Value: high to low'],['value-asc','Value: low to high'],['label-asc','Label: A to Z'],['label-desc','Label: Z to A'],['source','Source order']];
const topChoices = [['all','All categories'],...[5,10,15,20].map(n => [String(n), 'Top ' + n + ' + Other'])];
const values = [['count','Count'],['percent-total','% of filtered total'],['percent-series','% within series'],['percent-row','% within row']];
const visibility = [['show','Show'],['hide','Hide']];
const options = (...labels: string[]) => labels.map(label => [label.toLowerCase(), label]);

export function BuilderPlot({spec, settings, onColor, onGraph}: {
  spec: BuilderChartSpec;
  settings: BuilderChartSettings;
  onColor?: (key:string, value:string) => void;
  onGraph?: (element: HTMLElement | null) => void;
}) {
  const [edit,setEdit] = useState<{key:string; hex:string; x:number; y:number} | null>(null);
  const plot = useRef<HTMLDivElement>(null);
  const [availableWidth,setAvailableWidth] = useState(0);
  const fitColumnSpacing = spec.fitColumnSpacing;
  const columnTable=hasColumnTable(spec.table,spec.data,spec.layout);
  const alignment=useColumnTableAxis(columnTable);
  const observeWidth = Boolean(fitColumnSpacing);
  useEffect(()=>{
    const element = plot.current;
    if (!element || !observeWidth) return;
    const observer = new ResizeObserver(([entry])=>setAvailableWidth(Math.round(entry.contentRect.width)));
    observer.observe(element);
    return ()=>observer.disconnect();
  },[observeWidth]);
  const layout = useMemo(()=>columnTableLayout(fitColumnSpacing&&availableWidth?fitColumnSpacing(availableWidth):spec.layout,
    columnTable,spec.table?.shown===spec.table?.total,spec.data),[fitColumnSpacing,availableWidth,spec.layout,columnTable,spec.table,spec.data]);
  const original = edit ? settings.marks[edit.key] ?? spec.defaults[edit.key] : undefined;
  const color = edit ? normalizeHex(edit.hex) : null;
  const palette = koboPalettes.find(preset=>preset.name===settings.palette)?.name;
  const barChart = isBuilderBar(settings.type);
  return <>
    <div className="builder-plot-scroll"><div ref={plot} className="builder-plot" style={{width:spec.width||'100%',minWidth:columnTable&&!spec.width?(spec.table!.total*64+120):undefined}}>
      <Plot useResizeHandler data={spec.data} layout={layout} config={plotConfig} style={{width:'100%', height:spec.height}}
        onAfterPlot={alignment.measure} onUpdate={(_,element)=>alignment.setGraph(element)}
        onInitialized={(_, element) => {alignment.setGraph(element);onGraph?.(element)}} onPurge={() => onGraph?.(null)}
        onClick={barChart&&onColor ? event=>{
          const key = event.points[0]?.customdata;
          if(typeof key!=='string'||!Object.hasOwn(spec.defaults,key))return;
          setEdit({key,hex:settings.marks[key] ?? spec.defaults[key],x:event.event.clientX,y:event.event.clientY});
        }:undefined}/>
      {columnTable&&<ChartDataTable model={spec.table} axis={alignment.axis} legend={tableLegend(layout)} hiddenTraces={alignment.hiddenTraces} onLegendClick={tableLegend(layout)?.items.length===1?undefined:alignment.toggleTrace}/>}
    </div></div>
    {!columnTable&&<ChartDataTable model={spec.table}/>}
    {edit&&original!==undefined&&<KoboColorPickerDialog label={edit.key} anchor={edit} hex={edit.hex}
      hexLabel={'HEX color for '+edit.key} colorLabel={'Choose color for '+edit.key} palette={palette}
      canApply={Boolean(color&&color!==normalizeHex(original))} note={onGraph?'Apply to update this chart.':'Apply to update the customization preview.'}
      resetLabel="Reset preview"
      onColor={hex=>setEdit({...edit,hex})} onReset={()=>setEdit({...edit,hex:original})}
      onClose={()=>setEdit(null)} onApply={()=>{
        if(!color)return;
        rememberChartColor(color);
        onColor?.(edit.key,color);
        setEdit(null);
      }}/>}
  </>;
}

export default function StudioCustomize({settings, result, theme, title, hasBreakdown, onApply, onClose}: {
  settings: BuilderChartSettings;
  result: StudioResult | null;
  theme: Theme;
  title: string;
  hasBreakdown: boolean;
  onApply: (settings: BuilderChartSettings) => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const previewPane = useRef<HTMLElement>(null);
  const id = useId();
  const [section, setSection] = useState<typeof sections[number]['label']>(sections[0].label);
  const [draft, setDraft] = useState(settings);
  const [styleChange,setStyleChange]=useState<StyleChange<BuilderChartSettings>|null>(null);
  const undoStyle=()=>{
    if(!styleChange)return;
    setDraft(current=>undoChartStyle(styleChange,current));
    setStyleChange(null);
  };
  const [mobilePane, setMobilePane] = useState<typeof panes[number]>('settings');
  const dirty = JSON.stringify(draft) !== JSON.stringify(settings);
  const update = (patch: Partial<BuilderChartSettings>) => setDraft(current => ({...current, ...patch}));
  const updateOptions = (patch: Partial<StudioChartOptions>) => setDraft(current => ({...current, options: {...current.options, ...patch}}));
  const setAppearance = (appearance: KoboAppearance) => update({appearance});
  const appearance = resolveAppearance(draft.appearance);
  const showTitle = draft.showTitle !== false;
  const pickerPalette = koboPalettes.find(palette=>palette.name===draft.palette)?.name;
  const bars = isBuilderBar(draft.type), circular = isCircular(draft.type), heatmap = draft.type === 'heatmap';
  const customHeight = draft.appearance.customHeight || 0;
  const [stylePreview,setStylePreview]=useState<StyleFormat|null>(null);
  const previewingStyle=section==='Styles'&&!!stylePreview;
  const previewSettings=useMemo(()=>{
    if(!previewingStyle||!stylePreview)return draft;
    const format=styleForChart(stylePreview,draft.appearance);
    return {...draft,...format,palette:format.palette??defaultBuilderChart.palette};
  },[draft,previewingStyle,stylePreview]);
  const preview = useMemo(() => buildBuilderChart(result, previewSettings, theme, title), [result, previewSettings, theme, title]);
  const appearanceSelect = <K extends keyof KoboAppearance>(key: K, label: string, choices: string[][]) =>
    <SettingsSelect label={label} choices={choices} value={String(appearance[key])} onChange={value => setAppearance({...draft.appearance, [key]: value})}/>;
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  useEffect(() => {
    if (mobilePane !== 'preview') return;
    const frame = requestAnimationFrame(() => {
      previewPane.current?.scrollTo({top:0});
      window.dispatchEvent(new Event('resize'));
    });
    return () => cancelAnimationFrame(frame);
  }, [mobilePane]);
  const updateColor = (property: 'marks' | 'labels', key: string, value: string) => {
    setDraft(current => ({...current, [property]: {...current[property], [key]: value}}));
  };
  return <div className="kobo-shell builder-customize-scope"><dialog ref={dialog} className="kobo-dialog glass kobo-customize builder-chart-dialog" aria-label="Customize chart" onCancel={event => {event.preventDefault(); onClose();}}>
    <header>
      <div><span className="eyebrow">CUSTOMIZE CHART</span><h2 dir="auto">{title}</h2><p>Changes stay in preview until applied.</p></div>
      <button type="button" className="soft" aria-label="Close chart settings" onClick={onClose}><X size={18}/></button>
    </header>
    <div className="kobo-customize-mobile-tabs" role="tablist" aria-label="Customization view">
      {panes.map(pane=><button type="button" role="tab" key={pane} id={id+'-'+pane+'-tab'} aria-controls={id+'-'+pane}
        aria-selected={mobilePane===pane} tabIndex={mobilePane===pane?0:-1} onClick={()=>setMobilePane(pane)} onKeyDown={event=>{
          if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
          event.preventDefault();
          const next=event.key==='Home'?'settings':event.key==='End'?'preview':pane==='settings'?'preview':'settings';
          setMobilePane(next);
          document.getElementById(id+'-'+next+'-tab')?.focus();
        }}>{pane==='settings'?'Settings':'Preview'}</button>)}
    </div>
    <div className={'kobo-customize-body pane-'+mobilePane}>
      <section id={id+'-settings'} className="kobo-customize-settings" aria-label="Chart settings">
        <nav aria-label="Chart settings sections" className="kobo-customize-tabs">
          {sections.map(({label,Icon}) => <button type="button" key={label} aria-pressed={label === section} onClick={() => setSection(label)}><Icon aria-hidden="true"/>{label}</button>)}
        </nav>
        {section === 'Chart & values' && <div className="kobo-customize-section">
          <section className="kobo-setting-group">
            <h3>Chart type</h3>
            <div className="kobo-chart-types" role="group" aria-label="Chart type">
              {builderChartTypes.map(([type, label]) => {
                const reason = chartUnavailable(type, hasBreakdown);
                const Icon = chartIcons[type];
                return <button type="button" key={type} disabled={!!reason} aria-pressed={draft.type === type} onClick={() => setDraft(current => selectBuilderType(current, type))}>
                  <Icon aria-hidden="true"/><span>{label}</span>{reason && <small>{reason}</small>}
                </button>;
              })}
            </div>
          </section>
          <section className="kobo-setting-group">
            <h3>Categories & values</h3>
            <SettingsSelect label="Sort categories" value={draft.options.sort} choices={sorts} onChange={value => updateOptions({sort: value as StudioChartOptions['sort']})}/>
            <SettingsSelect label="Categories" value={String(draft.options.topN)} choices={topChoices} onChange={value => updateOptions({topN: (value === 'all' ? value : Number(value)) as StudioChartOptions['topN']})}/>
            {!circular && draft.type !== 'percent-stacked' && <SettingsSelect label="Values" value={draft.options.valueMode} choices={hasBreakdown ? values : values.slice(0,2)} onChange={value => updateOptions({valueMode: value as StudioChartOptions['valueMode']})}/>}
            {bars && draft.type !== 'column' && <SettingsSelect label="Orientation" value={draft.options.orientation} choices={options('Horizontal','Vertical')} onChange={value => updateOptions({orientation: value as StudioChartOptions['orientation']})}/>}
            <SettingsSelect label="Percentage precision" value={String(draft.decimals)} choices={[0,1,2,3].map(n => [String(n), n + (n === 1 ? ' decimal' : ' decimals')])} onChange={value => update({decimals: Number(value)})}/>
          </section>
        </div>}
        {section === 'Appearance' && <div className="kobo-customize-section">
          <section className="kobo-setting-group">
            <h3>Typography</h3>
            <SettingsSelect label="Show chart title" value={showTitle?'show':'hide'} choices={visibility} onChange={value=>update({showTitle:value==='show'?undefined:false})}/>
            {showTitle&&<><div className="kobo-appearance-control"><label>Chart title<input type="text" value={draft.appearance.title ?? ''} placeholder={title} onChange={event => setAppearance({...draft.appearance, title: event.target.value})}/></label></div>
            <KoboTitleFormatting value={{...draft.appearance, title: draft.appearance.title || title}} onChange={next => setAppearance({...next, title: draft.appearance.title})}/></>}
              <SettingsSelect label="Chart font" choices={[['','Default'],...koboChartFonts.map(font => [font,font])]} value={draft.appearance.fontFamily ?? ''} onChange={fontFamily => setAppearance({...draft.appearance, fontFamily: (fontFamily || undefined) as KoboAppearance['fontFamily']})}/>
              <SettingsSelect label="Chart font size" choices={[['0','Automatic'],...[10,12,14,16,18,20,24].map(n => [String(n), n + ' px'])]} value={String(appearance.fontSize)} onChange={value => setAppearance({...draft.appearance, fontSize:Number(value)})}/>
          </section>
          {!heatmap && <section className="kobo-setting-group">
              <h3>Data labels</h3>
              {appearanceSelect('labels', 'Data labels', [['auto','Automatic'],['hidden','Hide'],['count','Count'],['percent','Percent'],['both','Count and percent']])}
              {(bars || circular) && appearance.labels !== 'hidden' && <SettingsSelect label="Label placement" choices={bars?[[ 'inside','Inside end'],['center','Center'],['outside','Outside end'],['callout','Callout']]:options('Inside','Outside')} value={draft.appearance.labelPosition ?? (circular || draft.type === 'percent-stacked' ? 'inside' : 'outside')}
                onChange={value => setAppearance({...draft.appearance,labelPosition:value as KoboAppearance['labelPosition']})}/>}
              {['percent','both','auto'].includes(appearance.labels) && appearanceSelect('zeroPercentLabels', 'Zero percent labels', visibility)}
          </section>}
          <section className="kobo-setting-group">
            <h3>Chart layout</h3>
            {!circular && <>
              <SettingsSelect label="Category labels" choices={options('Truncate','Wrap',...(bars && draft.type !== 'column' && draft.options.orientation === 'horizontal' ? [] : ['Rotate']))} value={bars && draft.type !== 'column' && draft.options.orientation === 'horizontal' && draft.appearance.categoryLabels === 'rotate' ? 'truncate' : draft.appearance.categoryLabels ?? 'truncate'} onChange={value => setAppearance({...draft.appearance, categoryLabels:value as KoboAppearance['categoryLabels']})}/>
              {draft.appearance.categoryLabels === 'wrap' && <SettingsSelect label="Category label lines" choices={[1,2,3,4,5].map(n => [String(n),String(n)])} value={String(appearance.categoryLabelLines || 2)} onChange={value => setAppearance({...draft.appearance, categoryLabelLines:Number(value) as KoboAppearance['categoryLabelLines']})}/>}
              <SettingsSelect label="Category label size" choices={[['0','Automatic'],...[10,12,14,16,18,20,24].map(n => [String(n),n + ' px'])]} value={String(appearance.categoryLabelSize)} onChange={value => setAppearance({...draft.appearance, categoryLabelSize:Number(value) as KoboAppearance['categoryLabelSize']})}/>
              {appearanceSelect('valueAxis', heatmap ? 'Color scale' : 'Value axis', visibility)}
              {appearanceSelect('horizontalAxisLine', 'Horizontal axis line', visibility)}
              {appearanceSelect('verticalAxisLine', 'Vertical axis line', visibility)}
              <SettingsSelect label="Gridlines" value={gridlineChoice(appearance.grid,draft.type)} choices={visibility} onChange={grid=>setAppearance({...draft.appearance,grid:grid as 'show'|'hide'})}/>
            </>}
            {!heatmap && <>
              {appearanceSelect('legend', 'Legend', [['auto','Automatic'],['hidden','Hide'],...options('Top','Bottom','Left','Right')])}
              {(appearance.legend === 'top' || appearance.legend === 'bottom') && appearanceSelect('legendAlign','Legend alignment', options('Left','Center','Right'))}
              {(appearance.legend === 'left' || appearance.legend === 'right') && appearanceSelect('legendVerticalAlign','Legend alignment', options('Top','Middle','Bottom'))}
            </>}
            {bars && <>
              {appearanceSelect('barWidth','Bar width', options('Narrow','Medium','Standard','Custom'))}
              {appearance.barWidth === 'custom' && <ChartDimensionSlider dimension="Bar width" id={id+'-bar-width'} mixed={false}
                min={barWidthRange.min} max={barWidthRange.max} value={appearance.customBarWidth} onChange={customBarWidth=>setAppearance({...draft.appearance,customBarWidth})}/>}
              <AppSelect label="Bar spacing" preserveOrder value={appearance.barSpacing} options={[[ 'auto','Automatic'],['custom','Custom']]}
                onChange={barSpacing=>setAppearance({...draft.appearance,barSpacing:barSpacing as 'auto'|'custom'})}/>
              {appearance.barSpacing === 'custom' && <ChartDimensionSlider dimension="Bar spacing" label="Bar spacing adjustment" id={id+'-bar-spacing'} mixed={false}
                min={barSpacingRange.min} max={barSpacingRange.max} value={appearance.customBarSpacing} onChange={customBarSpacing=>setAppearance({...draft.appearance,customBarSpacing})}/>}
            </>}
            {appearanceSelect('chartWidthMode','Chart width', [['auto','Automatic'],...Object.entries(chartWidthPresets).map(([key, item]) => [key,item.label]),['custom','Custom']])}
            <SettingsSelect label="Chart height" value={customHeight ? 'custom' : String(appearance.height)} choices={[['0','Automatic'],...[320,420,560,720].map(n => [String(n),n + ' px']),['custom','Custom']]} onChange={value => setAppearance({...draft.appearance, customHeight: value === 'custom' ? appearance.height || 560 : 0, height: (value === 'custom' ? 0 : Number(value)) as KoboAppearance['height']})}/>
            {appearance.chartWidthMode === 'custom' && <ChartDimensionSlider id={id+'-width'} dimension="Width" mixed={false} value={appearance.chartWidth} min={chartWidths.min} max={chartWidths.max} onChange={chartWidth => setAppearance({...draft.appearance, chartWidth})}/>}
            {!!customHeight && <ChartDimensionSlider id={id+'-height'} dimension="Height" mixed={false} value={customHeight} min={chartHeights.min} max={chartHeights.max} onChange={customHeight => setAppearance({...draft.appearance, customHeight})}/>}
          </section>
          <ChartEnhancements value={draft.appearance} onChange={setAppearance} bars={bars} canSwitch={hasBreakdown&&!circular&&draft.type!=='percent-stacked'} hasBreakdown={hasBreakdown}/>
        </div>}
        <div hidden={section!=='Styles'} className="kobo-customize-section">
          <ChartStyleGallery value={{appearance:draft.appearance,palette:draft.palette}} defaultColors={builderPalettes[0].colors} onPreview={setStylePreview} onApply={(format,isDefault)=>{
            const next={...draft,...format,palette:format.palette??defaultBuilderChart.palette,
              ...(isDefault?{marks:{},labels:{}}:{})};
            setStyleChange({before:draft,after:next});
            setDraft(next);
          }}/>
        </div>
        {section === 'Colors' && <div className="kobo-customize-section">
          <h3>Suggested palettes</h3>
          <div className="kobo-palette-cards" role="group" aria-label="Chart palette">
            {builderPalettes.map(preset => {
              const {name,description} = preset;
              const label = 'label' in preset ? preset.label || name : name;
              const colors = name==='Blue'?koboThemePalette(theme):preset.colors;
              return <button type="button" key={name} aria-label={label+' palette'} aria-pressed={draft.palette === name} onClick={() => update({palette:name})}>
              <span>{label}</span><small>{description}</small>
              <span className="kobo-palette-swatches" aria-hidden="true">{colors.slice(0,6).map(color => <i key={color} style={{backgroundColor: color}}/>)}</span>
            </button>})}
          </div>
          {!!preview?.colorKeys.length && <>
            <div className="kobo-color-section-heading">
              <h4>Individual colors</h4><button type="button" className="soft" onClick={() => update({palette:'Default', marks:{}, labels:{}})}><RotateCcw aria-hidden="true"/> Reset colors</button>
            </div>
            <div className="kobo-customize-colors">
              {preview.colorKeys.map(key => {
                const caption = draft.type === 'line' && !hasBreakdown ? 'Line series' : key;
                return <div className="builder-color-pair" key={key}>
                  <KoboColorControl entry={{id:key,label:caption+' chart'}} value={draft.marks[key] ?? preview.defaults[key]} palette={pickerPalette} disabled={false} onChange={value => updateColor('marks',key,value)}/>
                  {!heatmap&&<KoboColorControl entry={{id:key,label:caption+' label'}} value={preview.textColor(key)} palette={pickerPalette} disabled={false} onChange={value => updateColor('labels',key,value)}/>}
                </div>;
              })}
            </div>
          </>}
        </div>}
      </section>
      <section ref={previewPane} id={id+'-preview'} className="kobo-customize-preview" aria-label="Live chart preview">
        <div className="kobo-preview-heading">
          <span className="eyebrow builder-preview-label">LIVE PREVIEW</span>
          <span>Preview only</span>
        </div>
        <div className="kobo-customize-preview-chart">
          {preview ? <BuilderPlot spec={preview} settings={previewSettings} onColor={previewingStyle?undefined:(key,value)=>updateColor('marks',key,value)}/> : <p className="kobo-empty">No data for the current selection.</p>}
        </div>
      </section>
    </div>
    <footer className="kobo-dialog-actions">
      <div className="chart-style-preview-status"><p role="status">{previewingStyle?'Style preview. Save or cancel the style to return to chart settings.':dirty?'Changes have not been applied.':'Your current chart settings.'}</p>
        {styleChange&&<ChartStyleUndoButton onUndo={undoStyle}/>}</div>
      <div className="kobo-dialog-action-buttons">
        <button type="button" className="soft" onClick={() => {setStyleChange(null);setDraft(defaultBuilderChart)}}><RotateCcw aria-hidden="true"/> Reset to defaults</button>
        <button type="button" className="soft" onClick={onClose}>Cancel</button>
        <button type="button" className="primary" disabled={!dirty||previewingStyle} onClick={() => onApply(draft)}>Apply changes</button>
      </div>
    </footer>
  </dialog></div>;
}
