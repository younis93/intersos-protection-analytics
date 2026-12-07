import {describe, expect, it} from 'vitest';
import {buildBuilderChart, chartUnavailable, defaultBuilderChart, selectBuilderType} from './builderChart';
import type {StudioResult} from './types';

const result: StudioResult = {
  page:'assessments', rowDimension:'Project', columnDimension:'Status', measure:'records', total:20,
  cells:[
    {row:'North',column:'Open',count:2,percent:.1},
    {row:'North',column:'Closed',count:8,percent:.4},
    {row:'South',column:'Open',count:7,percent:.35},
    {row:'South',column:'Closed',count:3,percent:.15},
  ],
};

describe('Legal builder chart settings', () => {
  it('requires compatible dimensions for slices, heatmaps and 100% stacks', () => {
    for (const type of ['pie','donut'] as const) {
      expect(chartUnavailable(type, false)).toBe('');
      expect(chartUnavailable(type, true)).toContain('Remove');
    }
    for (const type of ['heatmap','stacked','percent-stacked'] as const) {
      expect(chartUnavailable(type, true)).toBe('');
      expect(chartUnavailable(type, false)).toContain('Add');
    }
  });

  it('uses the row denominator for 100% stacks independently of the selected value mode', () => {
    const settings = selectBuilderType(defaultBuilderChart, 'percent-stacked');
    const spec = buildBuilderChart(result, settings, 'glass-light', 'Status by project')!;
    expect(spec.layout.barmode).toBe('stack');
    expect(spec.layout.yaxis?.range).toEqual([0,100]);
    expect(spec.data.map(trace=>trace.y)).toEqual([[20,70],[80,30]]);
    expect(spec.data[0].text).toEqual(['20.0%','70.0%']);
  });

  it('preserves scoped percentage denominators and independently formats count labels', () => {
    const spec = buildBuilderChart(result, {
      ...defaultBuilderChart, options:{...defaultBuilderChart.options,valueMode:'percent-series'},
      appearance:{labels:'count',title:'Filtered <cases>',titleBold:true},
    }, 'glass-light', 'Default')!;
    expect(spec.layout.title?.text).toBe('<b>Filtered &lt;cases&gt;</b>');
    expect(spec.data[0].x?.[0]).toBeCloseTo(2/9*100);
    expect(spec.data[0].text).toEqual(['2','7']);
  });

  it('uses the applied dimensions, palette and label overrides for slices', () => {
    const spec = buildBuilderChart({
      ...result,columnDimension:'',cells:[{row:'North',column:'Total',count:8,percent:.4},{row:'South',column:'Total',count:12,percent:.6}],
    }, {
      ...defaultBuilderChart,type:'donut',palette:'Ocean',marks:{North:'#000000'},labels:{South:'#223344'},
      appearance:{chartWidthMode:'medium',customHeight:480,labels:'both',title:'Breakdown'},
    }, 'glass-light', 'Default')!;
    expect([spec.title,spec.width,spec.height]).toEqual(['Breakdown',800,480]);
    expect(spec.data[0].marker).toMatchObject({colors:['#1E3A5F','#000000']});
    expect(spec.data[0].values).toEqual([12,8]);
    expect(spec.data[0].text).toEqual(['12 / 60.0%','8 / 40.0%']);
    expect(spec.textColor('South')).toBe('#223344');
  });

  it('groups columns and stacks a breakdown in the stacked chart', () => {
    const column = buildBuilderChart(result,selectBuilderType(defaultBuilderChart,'column'),'glass-light','Chart')!;
    const stacked = buildBuilderChart(result,selectBuilderType(defaultBuilderChart,'stacked'),'glass-light','Chart')!;
    expect(column.layout.barmode).toBe('group');
    expect(stacked.layout.barmode).toBe('stack');
    expect(column.data).toHaveLength(2);
  });

  it('hides the plotted title and retains the chart name for exports', () => {
    const settings = {...defaultBuilderChart,appearance:{title:'Applied title',grid:'hide' as const}};
    const shown = buildBuilderChart(result,settings,'glass-light','Chart')!;
    const hidden = buildBuilderChart(result,{...settings,showTitle:false},'glass-light','Chart')!;
    expect(hidden.layout.title?.text).toBe('');
    expect(hidden.title).toBe('Applied title');
    expect(hidden.layout.margin!.t!).toBeLessThan(shown.layout.margin!.t!);
    expect(hidden.layout.xaxis?.showgrid).toBe(false);
  });

  it.each(['bar','column'] as const)('changes %s spacing without changing the occupied bar width', type => {
    const settings = selectBuilderType(defaultBuilderChart,type);
    const chart = (spacing:number) => buildBuilderChart(result, {
      ...settings,appearance:{barWidth:'custom',customBarWidth:60,barSpacing:'custom',customBarSpacing:spacing},
    },'glass-light','Chart')!.layout;
    const compact = chart(0), spaced = chart(100);
    const share = (layout:typeof compact) => {
      const axis = type==='bar' ? layout.yaxis : layout.xaxis;
      return axis!.domain![1]-axis!.domain![0];
    };
    expect(share(spaced)).toBeGreaterThan(share(compact));
    expect(spaced.bargap).toBeGreaterThan(compact.bargap!);
    expect(share(spaced)*(1-spaced.bargap!)).toBeCloseTo(share(compact)*(1-compact.bargap!));
  });

  it('uses a compact band for sparse bars and fits columns to the available width', () => {
    const bars = buildBuilderChart(result,defaultBuilderChart,'glass-light','Chart')!;
    expect(bars.layout.yaxis!.domain![1]-bars.layout.yaxis!.domain![0]).toBeLessThan(.7);
    const dense = {...result,cells:Array.from({length:24},(_,i)=>({...result.cells[0],row:'Category '+i}))};
    const columns = buildBuilderChart(dense,selectBuilderType(defaultBuilderChart,'column'),'glass-light','Chart')!;
    const narrow = columns.fitColumnSpacing!(300), wide = columns.fitColumnSpacing!(1200);
    expect(narrow.xaxis!.tickvals!.length).toBeLessThan(wide.xaxis!.tickvals!.length);
    expect(columns.data[0].y).toHaveLength(24);
  });

  it('uses the Kobo theme shades by value and retains individual overrides', () => {
    const single = {...result,columnDimension:'',cells:[
      {row:'Larger',column:'Total',count:12,percent:.6},
      {row:'Smaller',column:'Total',count:8,percent:.4},
    ]};
    const settings = {...defaultBuilderChart,palette:'Blue',options:{...defaultBuilderChart.options,sort:'value-asc' as const}};
    const spec = buildBuilderChart(single,settings,'forest','Chart')!;
    expect(spec.data[0].marker).toMatchObject({color:['#DDF1E3','#235C41']});
    expect(buildBuilderChart(single,{...settings,marks:{Larger:'#000000'}},'forest','Chart')!.data[0].marker)
      .toMatchObject({color:['#DDF1E3','#000000']});
  });

  it('skips chart rendering when the result has no cells', () => {
    expect(buildBuilderChart({...result,cells:[]},defaultBuilderChart,'glass-light','Default')).toBeNull();
  });
});
