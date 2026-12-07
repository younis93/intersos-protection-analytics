import {expect,it} from 'vitest';
import {undoChartStyle} from './chartStyleUndo';

it('undoes the last style while preserving later chart edits',()=>{
  const before={appearance:{title:'Original',barCornerRadius:8,chartTable:{visible:true}},palette:'Jewel',marks:{North:'#123456'},type:'column'};
  const after={...before,appearance:{title:'Original',chartTable:{visible:true}},palette:'Default',marks:{}};
  const current={...after,appearance:{...after.appearance,title:'New name',chartTable:{visible:true,density:'compact'}},marks:{South:'#112233'},type:'bar'};
  expect(undoChartStyle({before,after},current)).toEqual({
    ...before,appearance:{...before.appearance,title:'New name',chartTable:{visible:true,density:'compact'}},
    marks:{North:'#123456',South:'#112233'},type:'bar',
  });
});

it('leaves a color edited after the style click intact',()=>{
  const before={marks:{North:'#123456'}},after={marks:{}},current={marks:{North:'#112233'}};
  expect(undoChartStyle({before,after},current)).toEqual(current);
});
