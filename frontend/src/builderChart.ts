import {transposeStudioChart} from './chartAxisSwitch';
import {builderChartTable} from './chartTableModel';
import {decorateBars} from './chartMarkAppearance';
import type {Layout, PlotData} from 'plotly.js';
import {chartAccent, chartGrid, chartInk} from './ChartPrimitives';
import {formatNumber} from './formatting';
import {categoryCaption as fitCategoryCaption, chartTickIndices} from './koboChartLabels';
import {koboPalettes} from './koboCustomizeOptions';
import {koboThemePalette} from './koboThemeColors';
import {labelInk} from './koboDataLabels';
import {
  barWidthLayout, chartAxisLines, chartLabel, chartLegendPlacement, columnDomain, fixedChartWidth,
  koboChartFontFamily, requestedChartHeight, resolveAppearance, titleSpacingPoints,
  valueAxisVisibility, type KoboAppearance,
} from './koboAppearance';
import {transformStudioResult} from './studioChart';
import type {StudioChartOptions, StudioResult, Theme} from './types';

export type BuilderChartType = 'bar' | 'column' | 'stacked' | 'percent-stacked' | 'line' | 'pie' | 'donut' | 'heatmap';
export const builderChartTypes: [BuilderChartType, string][] = [
  ['bar', 'Ranked bar'], ['column', 'Column'], ['stacked', 'Stacked bar'],
  ['percent-stacked', '100% stacked bar'], ['line', 'Line'], ['pie', 'Pie'],
  ['donut', 'Donut'], ['heatmap', 'Heatmap'],
];
export const builderPalettes = [
  {name:'Default', description:'The builder’s standard colors', colors:['#315ea8','#2f8f68','#d4852f','#7759b8','#c94f68','#16858d','#9b6b35','#526d8d']},
  ...koboPalettes,
];
export interface BuilderChartSettings {
  type: BuilderChartType;
  options: StudioChartOptions;
  appearance: KoboAppearance;
  showTitle?: false;
  decimals: number;
  palette: string;
  marks: Record<string, string>;
  labels: Record<string, string>;
}
export const defaultBuilderChart: BuilderChartSettings = {
  type: 'bar', options: {sort:'value-desc', topN:'all', valueMode:'count', labelMode:'auto', orientation:'horizontal'},
  appearance: {}, decimals: 1, palette: 'Default', marks: {}, labels: {},
};
export const isCircular = (type: BuilderChartType) => type === 'pie' || type === 'donut';
export const isBuilderBar = (type: BuilderChartType) => ['bar', 'column', 'stacked', 'percent-stacked'].includes(type);
export const chartUnavailable = (type: BuilderChartType, hasBreakdown: boolean) => {
  if (isCircular(type) && hasBreakdown) return 'Remove the series breakdown to use this chart.';
  if ((type === 'heatmap' || type === 'stacked' || type === 'percent-stacked') && !hasBreakdown) return 'Add a series breakdown to use this chart.';
  return '';
};
export function selectBuilderType(settings: BuilderChartSettings, type: BuilderChartType): BuilderChartSettings {
  const orientation = type === 'bar' ? 'horizontal' : type === 'column' || type === 'stacked' || type === 'percent-stacked' ? 'vertical' : settings.options.orientation;
  return {...settings, type, options: {...settings.options, orientation}};
}

export const heatmapColorKey = 'Heatmap high value';
const escapePlotText = (text: string) => text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
function categoryCaption(text: string, treatment: KoboAppearance['categoryLabels'], lines: number) {
  const limit = 28;
  if (treatment === 'rotate') return escapePlotText(text);
  if (treatment === 'truncate') return escapePlotText(text.length > limit ? text.slice(0, limit - 1) + '…' : text);
  const chunks = text.match(/.{1,28}(?:\s|$)|.{1,28}/gu) ?? [text];
  return chunks.slice(0, lines).map((chunk, index) => escapePlotText(chunk.trim()) + (index === lines - 1 && chunks.length > lines ? '…' : '')).join('<br>');
}

function automaticBarSpacing(extent:number, categories:number, series:number, font:number, widthRatio:number, labelBand:number) {
  const availableBand = extent / Math.max(1, categories);
  const groupGap = Math.min(font * 1.25, Math.max(font * .4, availableBand * .18));
  const maximumMark = Math.max(40, font * 3.5) * widthRatio;
  const groupWidth = Math.min(series * maximumMark, Math.max(1, availableBand - groupGap) * widthRatio);
  const band = Math.min(availableBand, Math.max(labelBand, groupWidth + groupGap));
  return {share: Math.min(1, band / availableBand), gap: 1 - Math.min(groupWidth, band) / band};
}

export function buildBuilderChart(result: StudioResult | null, settings: BuilderChartSettings, theme: Theme, fallbackTitle: string) {
  if (!result?.cells.length || chartUnavailable(settings.type, Boolean(result.columnDimension))) return null;
  const {type, options, decimals} = settings;
  const circular = isCircular(type), bars = isBuilderBar(type), heatmap = type === 'heatmap';
  const horizontal = bars && type !== 'column' && options.orientation === 'horizontal';
  const valueMode = type === 'percent-stacked' ? 'percent-row'
    : circular ? 'count'
    : !result.columnDimension && ['percent-row', 'percent-series'].includes(options.valueMode) ? 'percent-total'
    : options.valueMode;
  const baseView = transformStudioResult(result, {...options, valueMode});
  const switched = Boolean(settings.appearance.switchAxes&&result.columnDimension&&!circular&&type!=='percent-stacked');
  const view = switched ? transposeStudioChart(baseView) : baseView;
  const sliceTotal = circular ? view.cells.reduce((sum,cell)=>sum+cell.count,0) : 0;
  const tableView = sliceTotal ? {...view,cells:view.cells.map(cell=>({...cell,totalShare:cell.count/sliceTotal}))} : view;
  const table = builderChartTable(tableView,settings.appearance.chartTable,switched ? result.columnDimension! : result.rowDimension);
  const {rows, columns, cells} = view;
  const series = Boolean(result.columnDimension);
  const colorKeys = heatmap ? [heatmapColorKey] : series || type === 'line' ? columns : rows;
  const appearance = resolveAppearance(settings.appearance);
  const preset = koboPalettes.find(option=>option.name===settings.palette);
  const palette = preset?.name==='Blue' ? koboThemePalette(theme) : preset?.colors ?? builderPalettes[0].colors;
  const ink = chartInk(theme);
  const labelPosition = settings.appearance.labelPosition ?? (circular || type === 'percent-stacked' ? 'inside' : 'outside');
  const rankedValues = preset?.byValue && !series && !heatmap && type!=='line'
    ? [...new Set(cells.map(cell=>cell.value))].sort((a,b)=>b-a) : [];
  const shades = new Map(rankedValues.map((value,index)=>[value,palette[Math.round(index*(palette.length-1)/Math.max(1,rankedValues.length-1))]]));
  const categoryShades = new Map(shades.size ? cells.map(cell=>[cell.row,shades.get(cell.value)]) : []);
  const defaults = Object.fromEntries(colorKeys.map((key,index)=>[key,
    heatmap && settings.palette==='Default' ? chartAccent(theme) : categoryShades.get(key) ?? palette[index%palette.length],
  ]));
  const mark = (key: string) => settings.marks[key] ?? defaults[key];
  const textColor = (key: string) => settings.labels[key] ?? ((circular || bars) && (labelPosition === 'inside'||labelPosition==='center') ? labelInk(mark(key)) : ink);
  const title = settings.appearance.title?.trim() || fallbackTitle;
  const showTitle = settings.showTitle !== false;
  const font = settings.appearance.fontFamily ? koboChartFontFamily(appearance.fontFamily, 'en') : 'DM Sans, Segoe UI, sans-serif';
  const escapedTitle = escapePlotText(title);
  const titleText = [
    [appearance.titleBold, 'b'], [appearance.titleItalic, 'i'], [appearance.titleUnderline, 'u'],
  ].reduce((text, [enabled, tag]) => enabled ? '<' + tag + '>' + text + '</' + tag + '>' : text, escapedTitle);
  const align = appearance.titleAlign;
  const percent = valueMode !== 'count';
  const axisTitle = valueMode === 'percent-row' ? (switched?'Percent within original row':'Percent within row') : valueMode === 'percent-series' ? (switched?'Percent within original series':'Percent within series') : percent ? 'Percent of filtered total' : 'Count';
  const legendPosition = appearance.legend === 'auto' ? 'top' : appearance.legend;
  const showlegend = appearance.legend === 'auto' ? series && !heatmap : appearance.legend !== 'hidden' && !heatmap;
  const width = fixedChartWidth(settings.appearance);
  const barLayout = barWidthLayout(appearance, horizontal);
  const top = (showTitle ? Math.max(55, (settings.appearance.titleSize || 20) + titleSpacingPoints(appearance.titleSpacing) + 22) : 25)
    + (showlegend && legendPosition === 'top' ? 26 : 0);
  const bottom = showlegend && legendPosition === 'bottom' ? 105 : 74;
  const chartFont = appearance.fontSize || 12;
  const groupSize = type === 'stacked' || type === 'percent-stacked' ? 1 : columns.length;
  const categoryTreatment = settings.appearance.categoryLabels === 'rotate' && horizontal
    ? 'truncate' : settings.appearance.categoryLabels ?? 'truncate';
  const categoryFont = appearance.categoryLabelSize || chartFont;
  const rowTicks = rows.map(row => categoryCaption(row, categoryTreatment, appearance.categoryLabelLines || 2));
  const labelLines = rowTicks.reduce((max, caption) => Math.max(max, caption.split('<br>').length), 1);
  const minimumLabelBand = categoryFont * 1.35 * labelLines + 8;
  const rowBand = Math.max(minimumLabelBand, 40 * barLayout.pitch, groupSize * (chartFont * 1.5 + 8) * barLayout.pitch / .8);
  const minimumBarHeight = rows.length * rowBand / (appearance.barSpacing === 'custom' ? barLayout.captionShare : 1) + top + bottom;
  const automaticHeight = horizontal ? Math.max(top + bottom + (560 - top - bottom) * barLayout.pitch, minimumBarHeight) : 560;
  const configuredHeight = requestedChartHeight(appearance);
  const height = configuredHeight ? horizontal ? Math.max(configuredHeight, minimumBarHeight) : configuredHeight : automaticHeight;
  const legend = showlegend ? chartLegendPlacement(legendPosition, appearance.legendAlign, -.02, appearance.legendVerticalAlign) : {};
  const axis = (direction: 'x' | 'y', numeric: boolean) => ({
    fixedrange: true, automargin: true, gridcolor: chartGrid(theme),
    showgrid: appearance.grid === 'show' || appearance.grid === 'auto' && numeric && !heatmap,
    ...chartAxisLines(appearance, direction, numeric),
  });
  const numericAxis = (direction: 'x' | 'y') => ({
    ...axis(direction, true), title: {text: axisTitle}, ticksuffix: percent ? '%' : '',
    ...(type === 'percent-stacked' ? {range: [0, 100]} : {}), ...valueAxisVisibility(appearance),
  });
  const categoryAxis = (direction: 'x' | 'y') => ({
    ...axis(direction, false), type: 'category' as const, tickmode: 'array' as const,
    tickvals: rows, ticktext: rowTicks, tickfont: {size: appearance.categoryLabelSize || undefined},
    tickangle: appearance.categoryLabels === 'rotate' && direction === 'x' ? -40 : 0,
    ...(direction === 'y' ? {autorange: 'reversed' as const} : {}),
  });
  const automatic = bars && appearance.barSpacing !== 'custom';
  const widthRatio = (1 - barLayout.gap) * (horizontal ? barLayout.pitch : barLayout.columnShare);
  const rowFit = automatic && horizontal
    ? automaticBarSpacing(Math.max(1, height - top - bottom), rows.length, groupSize, chartFont, widthRatio, minimumLabelBand)
    : undefined;
  const layout: Partial<Layout> = {
    autosize: true, height, paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
    dragmode: false, font: {family: font, size: appearance.fontSize || 12, color: ink},
    title: showTitle ? {
      text: titleText, x: align === 'left' ? .03 : align === 'right' ? .97 : .5, xanchor: align,
      y: .98, yanchor: 'top',
      font: {family: appearance.titleFont === 'inherit' ? font : koboChartFontFamily(appearance.titleFont, 'en'), size: settings.appearance.titleSize || 20, color: appearance.titleColor || ink},
    } : {text:''},
    margin: {l: horizontal ? 110 : 62, r: 35, t: top, b: bottom},
    showlegend, legend: {...legend, ...(legendPosition === 'top' ? {yref: 'paper', y: 1.06, yanchor: 'bottom'} : {})},
    ...(bars ? {barmode: type === 'stacked' || type === 'percent-stacked' ? 'stack' : 'group', bargap: rowFit?.gap ?? barLayout.gap, bargroupgap: .04} : {}),
    ...(circular ? {} : horizontal ? {xaxis: numericAxis('x'), yaxis: {...categoryAxis('y'), domain:columnDomain(rowFit?.share ?? barLayout.rowShare)}} : {
      xaxis: {...categoryAxis('x'), ...(bars?{domain:columnDomain(barLayout.columnShare)}:{})}, yaxis: numericAxis('y')}),
  };
  const cellAt = (row: number, column: number) => cells[row * columns.length + column];
  const share = (cell: typeof cells[number]) => circular && sliceTotal ? cell.count / sliceTotal : percent ? cell.displayPercent : cell.totalShare;
  const explicitLabels = appearance.labels !== 'auto';
  const labelMode = explicitLabels ? appearance.labels : circular ? 'percent' : rows.length <= 12 ? (percent ? 'percent' : 'count') : 'hidden';
  const label = (cell: typeof cells[number]) => chartLabel(cell.count, share(cell) * 100, labelMode, 'en', decimals, appearance.zeroPercentLabels);
  const hover = (cell: typeof cells[number], seriesName?: string) => [
    escapePlotText(cell.row), seriesName && escapePlotText(seriesName),
    'Count: ' + formatNumber(cell.count),
    (circular ? 'Share of plotted counts' : percent ? axisTitle : 'Share of filtered total') + ': ' + (share(cell) * 100).toFixed(decimals) + '%',
  ].filter(Boolean).join('<br>');
  const hovertemplate = '%{hovertext}<extra></extra>';
  const seriesLabel = (key: string) => key === 'Total' || !key ? axisTitle : escapePlotText(key);
  let data: Partial<PlotData>[];
  if (circular) {
    data = [{
      type: 'pie', hole: type === 'donut' ? .58 : 0, sort: false,
      labels: rows.map(escapePlotText), values: cells.map(cell => cell.count), text: cells.map(label),
      marker: {colors: rows.map(mark)}, textinfo: labelMode === 'hidden' ? 'none' : 'text',
      textposition: labelMode === 'hidden' ? 'none' : labelPosition==='center'||labelPosition==='callout'?'inside':labelPosition,
      insidetextfont: {color: rows.map(textColor)}, outsidetextfont: {color: rows.map(textColor)},
      hovertext: cells.map(cell => hover(cell)), hovertemplate, showlegend,
    } as Partial<PlotData>];
  } else if (heatmap) {
    layout.xaxis = {...axis('x', false), type:'category', tickmode:'array', tickvals:columns, ticktext:columns.map(key => categoryCaption(key, appearance.categoryLabels, appearance.categoryLabelLines || 2)), tickangle: appearance.categoryLabels === 'rotate' ? -40 : 0, tickfont:{size:appearance.categoryLabelSize || undefined}};
    layout.yaxis = categoryAxis('y');
    data = [{
      type: 'heatmap', x: columns, y: rows, z: rows.map((_, row) => columns.map((__, column) => cellAt(row, column).value)),
      colorscale: [[0, '#edf2fb'], [1, mark(heatmapColorKey)]], showscale: appearance.valueAxis !== 'hide',
      colorbar: {title: {text: percent ? '%' : 'Count'}, ticksuffix: percent ? '%' : ''},
      customdata: rows.map((_, row) => columns.map((key, column) => hover(cellAt(row, column), key))),
      hovertemplate: '%{customdata}<extra></extra>',
    } as Partial<PlotData>];
  } else {
    data = columns.map((key, index) => {
      const items = rows.map((_, row) => cellAt(row, index));
      const values = items.map(item => item.value);
      const useSeriesColor = series || !bars;
      return {
        type: bars ? 'bar' : 'scatter', name: seriesLabel(key), orientation: horizontal ? 'h' : 'v',
        mode: bars ? undefined : labelMode !== 'hidden' ? 'lines+markers+text' : 'lines+markers',
        x: horizontal ? values : rows, y: horizontal ? rows : values,
        marker: {color: useSeriesColor ? mark(key) : rows.map(mark)},
        line: bars ? undefined : {width: 3, color: mark(key)},
        text: labelMode === 'hidden' ? undefined : items.map(label),
        textposition: bars ? labelPosition==='center'?'inside':labelPosition==='callout'?'none':labelPosition : 'top center',
        textfont: {color: useSeriesColor ? textColor(key) : rows.map(textColor)},
        cliponaxis: false,
        customdata: bars ? items.map(item=>series ? key : item.row) : undefined,
        hovertext: items.map(item => hover(item, series ? key : undefined)),
        hovertemplate: bars ? '%{hovertext}<br>Click to edit color<extra></extra>' : hovertemplate,
      } as Partial<PlotData>;
    });
  }
  decorateBars(data,layout,settings.appearance);
  const fitColumnSpacing = automatic && !horizontal
    ? (plotWidth: number): Partial<Layout> => {
      const usable = Math.max(1, plotWidth - (layout.margin?.l ?? 0) - (layout.margin?.r ?? 0));
      const labelBand = categoryFont * (categoryTreatment === 'rotate' ? 2.5 : 4);
      const fitted = automaticBarSpacing(usable, rows.length, groupSize, chartFont, widthRatio, labelBand);
      const axisWidth = usable * fitted.share;
      const tickIndices = chartTickIndices(rows.length, axisWidth, categoryFont);
      const captionWidth = axisWidth / tickIndices.length;
      const tickvals = tickIndices.map(index => rows[index]);
      const ticktext = tickvals.map(row => fitCategoryCaption(row, (captionWidth - 8) / (categoryFont * .6), appearance.categoryLabelLines || 2, categoryTreatment));
      return {...layout, bargap:fitted.gap, xaxis:{...layout.xaxis, domain:columnDomain(fitted.share), tickvals, ticktext}};
    }
    : undefined;
  return {data, layout, fitColumnSpacing, title, width, height, colorKeys, defaults, textColor, view:baseView, table};
}

export type BuilderChartSpec = NonNullable<ReturnType<typeof buildBuilderChart>>;
