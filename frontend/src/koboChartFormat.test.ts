import {expect,it} from 'vitest';
import {copyChartFormat,pasteChartFormat} from './koboChartFormat';
import {markColorKey} from './koboMarkColors';
import {questionDefaults,type KoboResult} from './koboTypes';

const chart=(ids:string[]):KoboResult=>({
 id:'question',name:'question',label:'Question',kind:'category',group:'',repeat:'',denominator:5,total:5,missing:0,
 chart:'column',statistics:{},percentageBasis:'Respondents',colors:{},breakdowns:[],
 rows:ids.map(id=>({id,label:id,count:1,percent:20})),
});

it('copies chart styling and maps answer colors while retaining the destination title',()=>{
 const original={...questionDefaults,palette:'Ocean' as const,appearance:{title:'Source title',titleBold:true,customBarSpacing:30},
  colors:{shared:'#112233',old:'#445566'},allBarsColor:'#778899'};
 const format=copyChartFormat(original,chart(['shared','old']));
 expect(format.appearance).not.toHaveProperty('title');
 original.colors.old='#000000';
 const changes=pasteChartFormat(format,{...questionDefaults,appearance:{title:'Destination title'}},chart(['shared','new']));
 expect(changes).toMatchObject({appearance:{title:'Destination title',titleBold:true,customBarSpacing:30},
  palette:'Ocean',allBarsColor:'#778899',colors:{shared:'#112233',new:'#445566'}});
 expect(pasteChartFormat(format,questionDefaults,chart(['new'])).appearance).not.toHaveProperty('title');
});

it('pastes formatting without replacing any destination colors',()=>{
 const source={...questionDefaults,appearance:{title:'Source',titleColor:'#000000',titleBold:true},palette:'Ocean' as const,allBarsColor:'#001122',colors:{a:'#334455'}};
 const destination={...questionDefaults,appearance:{title:'Destination',titleColor:'#998877'},palette:'Jewel' as const,allBarsColor:'#aabbcc',colors:{a:'#ddeeff'},pointColors:{a:'#123456'}};
 const paste=pasteChartFormat(copyChartFormat(source,chart(['a'])),destination,chart(['a']),false);
 expect(paste).toEqual({appearance:{title:'Destination',titleColor:'#998877',titleBold:true}});
});

it('keeps point colors for matching breakdowns and destination marks',()=>{
 const source={...chart(['a','b']),breakdownFields:[{id:'sex',label:'Sex'}],breakdowns:[{id:'x',label:'X',denominator:5}]};
 const a=markColorKey(source,{answer:'a',breakdown:'x'}),b=markColorKey(source,{answer:'b',breakdown:'x'});
 const format=copyChartFormat({...questionDefaults,pointColors:{[a]:'#112233',[b]:'#445566'}},source);
 expect(pasteChartFormat(format,questionDefaults,{...source,rows:source.rows.slice(0,1)}).pointColors).toEqual({[a]:'#112233'});
 expect(pasteChartFormat(format,questionDefaults,{...source,breakdownFields:[{id:'other',label:'Other'}]}).pointColors).toEqual({});
});
