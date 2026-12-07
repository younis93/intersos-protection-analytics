import {describe,expect,it} from 'vitest';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {ChartStyleGallery} from './ChartEnhancements';
import {buildBuilderChart,defaultBuilderChart} from './builderChart';
import {canSwitchKoboChart,projectKoboChartAxes} from './chartAxisSwitch';
import {koboChartTable} from './chartTableModel';
import {markColorKey} from './koboMarkColors';
import {chartSpec} from './koboChartSpec';
import type {KoboResult} from './koboTypes';
import type {StudioResult} from './types';

const question:KoboResult={
  id:'needs',name:'needs',label:'Protection needs',group:'',repeat:'',kind:'category',chart:'bar',
  statistics:{},denominator:10,total:10,missing:0,percentageBasis:'Percent within the source series',
  breakdowns:[{id:'open',label:'Open',denominator:6,totalCount:6},{id:'closed',label:'Closed',denominator:4,totalCount:4}],
  rows:[
    {id:'north',label:'North',count:6,percent:60,series:[{id:'open',count:4,percent:66.67,displayPercent:65},{id:'closed',count:2,percent:50}]},
    {id:'south',label:'South',count:4,percent:40,series:[{id:'open',count:2,percent:33.33},{id:'closed',count:2,percent:50}]},
  ],colors:{},percentageDecimals:2,appearance:{switchAxes:true,barCornerRadius:8,chartTable:{visible:true,values:'both',totals:true}},
};

describe('Shared chart enhancements',()=>{
  it('transposes Kobo values and percentage bases without changing the source pivot',()=>{
    expect(canSwitchKoboChart(question)).toBe(true);
    const view=projectKoboChartAxes(question);
    expect(view.rows.map(row=>row.label)).toEqual(['Open','Closed']);
    expect(view.rows[0].series?.[0]).toEqual({id:'north',count:4,percent:66.67,displayPercent:65});
    expect(markColorKey(view,{answer:'open',breakdown:'north'})).toBe(markColorKey(question,{answer:'north',breakdown:'open'}));
    expect(view.percentageBasis).toBe(question.percentageBasis);
    expect(projectKoboChartAxes(view)).toEqual(view);
    expect(question.rows.map(row=>row.label)).toEqual(['North','South']);
    const table=koboChartTable(view,'en');
    expect(table?.headers).toEqual(['Category','North','South']);
    expect(table?.rows[0]).toEqual(['Open','4 / 65%','2 / 33.33%']);
    expect(table?.totals).toEqual(['Total','6 / 60%','4 / 40%']);
    expect(canSwitchKoboChart({...question,chart:'pie'})).toBe(false);
  });

  it('shares bar rounding and center placement with the Kobo renderer',()=>{
    const spec=chartSpec({...question,appearance:{...question.appearance,labelPosition:'center'}},'en');
    expect(spec.layout).toMatchObject({barcornerradius:8});
    expect(spec.data[0]).toMatchObject({insidetextanchor:'middle'});
  });

  it('offers square Default and Rounded as separate style choices',()=>{
    const html=renderToStaticMarkup(createElement(ChartStyleGallery,{
      value:{appearance:{}},onApply:()=>{},onPreview:()=>{},
    }));
    expect(html).toMatch(/aria-label="Apply Default style"[^]*?border-radius:0px/);
    expect(html).toMatch(/aria-label="Apply Rounded style"[^]*?border-radius:6px/);
  });

  it('keeps bar and column charts clear of background tracks',()=>{
    const bar=chartSpec({...question,appearance:undefined},'en',false,'glass-dark');
    expect(bar.layout).toMatchObject({barcornerradius:0});
    expect(bar.data).toHaveLength(2);
    expect(bar.layout.shapes).toBeUndefined();
    expect(bar.layout.yaxis?.tickfont?.weight).toBe(600);
    const column=chartSpec({...question,chart:'column'},'en',true,'forest');
    expect(column.layout.shapes).toBeUndefined();
    expect(column.layout.xaxis?.tickfont?.weight).toBe(600);
  });

  it('preserves the Legal Pivot Excel view and original denominators when switching the chart',()=>{
    const result:StudioResult={
      page:'assessments',rowDimension:'Project',columnDimension:'Status',measure:'records',total:20,
      cells:[{row:'North',column:'Open',count:2,percent:.1},{row:'North',column:'Closed',count:8,percent:.4},
        {row:'South',column:'Open',count:7,percent:.35},{row:'South',column:'Closed',count:3,percent:.15}],
    };
    const spec=buildBuilderChart(result,{...defaultBuilderChart,
      options:{...defaultBuilderChart.options,valueMode:'percent-row'},
      appearance:{switchAxes:true,barCornerRadius:6,labelPosition:'callout',labels:'percent',chartTable:{visible:true,values:'percent'}},
    },'glass-light','Chart')!;
    expect(spec.layout).toMatchObject({barcornerradius:6});
    expect(spec.layout.annotations?.some(annotation=>annotation.showarrow)).toBe(true);
    expect(spec.view.rows).toEqual(['North','South']);
    expect(spec.table?.rows[0]).toEqual(['Open','20%','70%']);
    expect(spec.table?.headers).toEqual(['Status','North','South']);
  });

  it('applies table limits and makes truncation explicit',()=>{
    const rows=Array.from({length:22},(_,id)=>({...question.rows[0],id:String(id),label:'Category '+id}));
    const result={...question,rows,appearance:{chartTable:{visible:true,limit:10 as const,density:'compact' as const}}};
    expect(koboChartTable(result,'en')).toMatchObject({shown:10,total:22,compact:true});
    expect(koboChartTable({...result,appearance:{chartTable:{visible:false}}},'en')).toBeNull();
  });
});
