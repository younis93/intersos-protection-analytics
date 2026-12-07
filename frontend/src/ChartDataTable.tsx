import {columnTableRows,type ChartTableAxis,type TableLegend} from './chartTableAlignment';
import type {ChartTableModel} from './chartTableModel';
import './chartEnhancements.css';

export default function ChartDataTable({model,language='en',axis,legend,onLegendClick,hiddenTraces=[]}:{model:ChartTableModel|null;language?:string;axis?:ChartTableAxis|null;legend?:TableLegend;onLegendClick?:(index:number)=>void;hiddenTraces?:number[]}){
  if(!model)return null;
  if(axis&&axis.count===model.total){
    const {headers,series}=columnTableRows(model);
    const gutter=model.hiddenValueLabel?0:Math.min(120,Math.max(0,axis.left)),left=Math.max(0,axis.left-gutter);
    return <section className="chart-column-table" style={{marginTop:model.shown===model.total?-Math.max(0,axis.bottomGap-2):0}} aria-label={language==='ar'?'جدول بيانات الرسم البياني':'Chart data table'}>
      <div role="region" aria-label={language==='ar'?'القيم':'Data values'}>
        <table className={model.compact?'compact':undefined} dir="ltr"
          style={{marginLeft:left,width:gutter+axis.band*headers.length}}>
          <colgroup>{!model.hiddenValueLabel&&<col style={{width:gutter}}/>}{headers.map((_,index)=><col key={index} style={{width:axis.band}}/>)}</colgroup>
          <thead><tr>{!model.hiddenValueLabel&&<td className="chart-column-table-stub"/>}{headers.map((name,index)=><th key={index} scope="col" title={name} dir="auto"><span>{name}</span></th>)}</tr></thead>
          <tbody>{series.map(({label,values},index)=><tr key={index}>
            {!model.hiddenValueLabel&&<th scope="row" title={label} dir="auto"><span>{label}</span></th>}
            {values.map((value,column)=><td key={column} title={value}>{value}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
      {model.totals&&<div className="chart-column-totals" style={{marginLeft:Math.max(0,axis.left),width:axis.band*headers.length}}>
        <strong>{model.totals[0]}</strong>
        {series.length===1?<b className="chart-column-total-value">{series[0].total}</b>:
          <dl>{series.map(({label,total},index)=><div key={index}>
            <dt title={label} dir="auto">{label}</dt><dd>{total}</dd>
          </div>)}</dl>}
      </div>}
      {model.shown<model.total&&<div className="chart-column-table-notes" style={{marginLeft:Math.max(0,axis.left)}}>
        <small>{language==='ar'?'عرض '+model.shown+' من '+model.total+' فئة':'Showing '+model.shown+' of '+model.total+' categories'}</small>
      </div>}
      {legend&&<div className={'chart-table-legend align-'+legend.align} aria-label={language==='ar'?'مفتاح الرسم البياني':'Chart legend'}
        style={{marginLeft:Math.max(0,axis.left),width:axis.band*axis.count}}>
        {legend.items.map(item=>onLegendClick?<button type="button" key={item.index} aria-pressed={!hiddenTraces.includes(item.index)} onClick={()=>onLegendClick(item.index)}
          ><i aria-hidden="true" style={{backgroundColor:item.color}}/>{item.label}</button>:
          <span key={item.index}><i aria-hidden="true" style={{backgroundColor:item.color}}/>{item.label}</span>)}
      </div>}
    </section>;
  }
  const row=(values:string[])=>values.map((value,index)=>index===0?<th scope="row" key={index} dir="auto">{value}</th>:<td key={index}>{value}</td>);
  return <section className="chart-attached-table" aria-label={language==='ar'?'جدول بيانات الرسم البياني':'Chart data table'}>
    <h4>{language==='ar'?'جدول البيانات':'Data table'}</h4>
    <div className="chart-attached-table-scroll" tabIndex={0} role="region" aria-label={language==='ar'?'القيم':'Data values'}>
      <table className={model.compact?'compact':undefined}>
        <thead><tr>{model.headers.map((header,index)=><th scope="col" key={index} dir="auto">{model.hiddenValueLabel&&index===1?<span className="sr-only">{header}</span>:header}</th>)}</tr></thead>
        <tbody>{model.rows.map((values,index)=><tr key={index}>{row(values)}</tr>)}</tbody>
        {model.totals&&<tfoot><tr>{row(model.totals)}</tr></tfoot>}
      </table>
    </div>
    {model.shown<model.total&&<small>{language==='ar'?'عرض '+model.shown+' من '+model.total+' صفًا':'Showing '+model.shown+' of '+model.total+' rows'}</small>}
  </section>;
}
