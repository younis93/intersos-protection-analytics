import {columnTableRows,type ChartTableAxis,type TableLegend} from './chartTableAlignment';
import type {ChartTableModel} from './chartTableModel';

const maxSide=16000,maxArea=30_000_000;

function wrap(context:CanvasRenderingContext2D,value:string,width:number){
  const lines:string[]=[];
  let line='';
  for(const word of value.split(/\s+/u)){
    if(line&&context.measureText(line+' '+word).width>width){lines.push(line);line=''}
    if(context.measureText(word).width>width){
      for(const letter of word){
        if(line&&context.measureText(line+letter).width>width){lines.push(line);line=''}
        line+=letter;
      }
    }else line+=(line?' ':'')+word;
  }
  return [...lines,line];
}

function drawLegend(context:CanvasRenderingContext2D,legend:TableLegend|undefined,width:number,top?:number){
  if(!legend?.items.length)return 0;
  context.font='11px Segoe UI, Arial, sans-serif';
  const rows:{item:TableLegend['items'][number];width:number}[][]=[[]];
  const limit=width-20;
  let used=0;
  for(const item of legend.items){
    const itemWidth=Math.min(limit,Math.ceil(context.measureText(item.label).width)+30);
    if(used&&used+itemWidth>limit){rows.push([]);used=0}
    rows.at(-1)!.push({item,width:itemWidth});used+=itemWidth;
  }
  if(top!==undefined){
    context.textBaseline='top';context.textAlign='left';context.direction='ltr';
    rows.forEach((row,index)=>{
      const free=limit-row.reduce((sum,item)=>sum+item.width,0);
      let x=10+(legend.align==='right'?free:legend.align==='center'?free/2:0);
      const y=top+8+index*19;
      for(const {item,width:itemWidth} of row){
        context.fillStyle=item.color;context.fillRect(x,y+1,9,9);
        context.fillStyle='#243746';context.fillText(item.label,x+15,y,itemWidth-17);
        x+=itemWidth;
      }
    });
  }
  return rows.length*19+8;
}

export function chartTableCanvas(model:ChartTableModel,minimumWidth:number,rtl=false,legend?:TableLegend){
  const canvas=document.createElement('canvas'),context=canvas.getContext('2d');
  if(!context)throw new Error('Unable to render the chart data table.');
  const padding=model.compact?7:11,font=model.compact?12:13,leading=font+5;
  context.font=font+'px Segoe UI, Arial, sans-serif';
  const header=model.hiddenValueLabel?model.headers.map((label,index)=>index===1?'':label):model.headers;
  const all=[header,...model.rows,...(model.totals?[model.totals]:[])];
  const widths=model.headers.map((_,column)=>Math.max(column===0?145:76,...all.slice(0,200).map(row=>Math.min(column===0?310:175,Math.ceil(context.measureText(row[column]??'').width+padding*2)))));
  const needed=widths.reduce((sum,width)=>sum+width,0);
  const width=Math.ceil(Math.max(minimumWidth,needed+padding*2));
  if(width>maxSide)throw new Error('The data table is too wide to export as an image.');
  widths[0]+=width-needed-padding*2;
  const rows=all.map(row=>row.map((value,column)=>wrap(context,value,widths[column]-padding*2)));
  const heights=rows.map(cells=>Math.max(...cells.map(lines=>lines.length))*leading+padding*2);
  const footer=model.shown<model.total?((rtl?'عرض ':'Showing ')+model.shown+(rtl?' من ':' of ')+model.total+(rtl?' صفًا':' rows')):'';
  const titleHeight=36;
  const bodyHeight=heights.reduce((sum,h)=>sum+h,titleHeight+padding+(footer?leading+padding:0));
  const height=bodyHeight+drawLegend(context,legend,width);
  if(height>maxSide||width*height>maxArea)throw new Error('The data table is too large to export as an image. Choose a smaller table row limit.');
  canvas.width=width;canvas.height=height;
  context.fillStyle='#ffffff';context.fillRect(0,0,width,height);
  context.direction=rtl?'rtl':'ltr';
  context.textBaseline='top';
  context.textAlign=rtl?'right':'left';context.font='bold 15px Segoe UI, Arial, sans-serif';context.fillStyle='#172b3a';
  context.fillText(rtl?'جدول البيانات':'Data table',rtl?width-padding:padding,10);
  let y=titleHeight;
  for(const [index,cells] of rows.entries()){
    const header=index===0,total=Boolean(model.totals&&index===rows.length-1);
    context.fillStyle=header?'#17324d':total?'#e7eff6':index%2?'#ffffff':'#f4f7fa';
    context.fillRect(padding,y,width-padding*2,heights[index]);
    context.font=(header||total?'bold ':'')+font+'px Segoe UI, Arial, sans-serif';
    context.fillStyle=header?'#ffffff':'#243746';
    let x=rtl?width-padding:padding;
    cells.forEach((lines,column)=>{
      const left=rtl?x-widths[column]:x;
      const right=rtl||column>0;
      context.textAlign=right?'right':'left';
      lines.forEach((line,i)=>context.fillText(line,right?left+widths[column]-padding:left+padding,y+padding+i*leading,widths[column]-padding*2));
      x+=rtl?-widths[column]:widths[column];
    });
    y+=heights[index];
  }
  if(footer){
    context.font=font+'px Segoe UI, Arial, sans-serif';context.fillStyle='#475569';context.textAlign=rtl?'right':'left';
    context.fillText(footer,rtl?width-padding:padding,y+padding);
  }
  drawLegend(context,legend,width,bodyHeight);
  return canvas;
}

function alignedTableCanvas(model:ChartTableModel,width:number,axis:ChartTableAxis,legend?:TableLegend){
  const canvas=document.createElement('canvas'),context=canvas.getContext('2d');
  if(!context)throw new Error('Unable to render the chart data table.');
  const {headers,series}=columnTableRows(model);
  const {left,band}=axis,gutter=model.hiddenValueLabel?0:Math.min(120,Math.max(0,left));
  const font=model.compact?11:12,padding=model.compact?4:6,lineHeight=font+3;
  context.font='600 '+font+'px Segoe UI, Arial, sans-serif';
  const captions=headers.map(header=>wrap(context,header,Math.max(8,band-padding*2)).slice(0,4));
  const headingHeight=Math.max(...captions.map(lines=>lines.length))*lineHeight+2*padding;
  const seriesLabels=series.map(item=>model.hiddenValueLabel?[]:wrap(context,item.label,Math.max(8,gutter-padding*2)));
  const rowHeights=seriesLabels.map(lines=>Math.max(1,lines.length)*lineHeight+2*padding);
  const note=model.shown<model.total?'Showing '+model.shown+' of '+model.total+' categories':'';
  const valuesHeight=headingHeight+rowHeights.reduce((sum,height)=>sum+height,0);
  const totalsHeight=model.totals?(series.length===1?rowHeights[0]:lineHeight*2+2*padding):0;
  const bodyHeight=valuesHeight+totalsHeight+(note?lineHeight:0)+6;
  canvas.width=width;canvas.height=bodyHeight+drawLegend(context,legend,width);
  context.fillStyle='#fff';context.fillRect(0,0,width,canvas.height);
  context.textBaseline='top';context.textAlign='center';
  const cell=(x:number,y:number,w:number,h:number,fill:string,lines:string[],bold=false)=>{
    if(w<=0)return;
    context.fillStyle=fill;context.fillRect(x,y,w,h);
    context.strokeStyle='#d8e2ea';context.strokeRect(x,y,w,h);
    context.fillStyle='#243746';context.font=(bold?'600 ':'')+font+'px Segoe UI, Arial, sans-serif';
    lines.forEach((text,i)=>context.fillText(text,x+w/2,y+padding+i*lineHeight,Math.max(1,w-2*padding)));
  };
  captions.forEach((caption,index)=>cell(left+index*band,0,band,headingHeight,'#e8f1f9',caption,true));
  let rowY=headingHeight;
  series.forEach(({values},index)=>{
    const rowHeight=rowHeights[index],y=rowY;
    rowY+=rowHeight;
    cell(left-gutter,y,gutter,rowHeight,'#f4f7fa',seriesLabels[index],true);
    values.forEach((value,column)=>cell(left+column*band,y,band,rowHeight,index%2?'#f5f9fc':'#ffffff',[value]));
  });
  if(model.totals){
    const totalWidth=band*headers.length;
    const labelWidth=Math.min(totalWidth*.42,80);
    cell(left,valuesHeight,labelWidth,totalsHeight,'#e7eff6',[model.totals[0]],true);
    const width=(totalWidth-labelWidth)/series.length;
    series.forEach(({label,total},index)=>{
      const lines=series.length===1?[total??'']:[label,total??''];
      cell(left+labelWidth+index*width,valuesHeight,width,totalsHeight,'#e7eff6',lines,true);
    });
  }
  if(note){
    context.textAlign='left';context.fillStyle='#475569';
    context.fillText(note,left,valuesHeight+totalsHeight+3,width-left);
  }
  drawLegend(context,legend,width,bodyHeight);
  return canvas;
}

export async function appendChartTableImage(url:string,model:ChartTableModel,rtl=false,axis?:ChartTableAxis|null,legend?:TableLegend){
  const image=new Image();
  image.src=url;
  await image.decode();
  const scale=Math.min(2,Math.max(1,image.naturalWidth/900));
  const width=image.naturalWidth/scale;
  const ratio=axis?.width ? width/axis.width : 1;
  const chartHeight=axis?.count===model.total&&model.shown===model.total
    ?Math.max(1,image.naturalHeight-Math.round(Math.max(0,axis.bottomGap-2)*ratio*scale)):image.naturalHeight;
  const table=axis?.count===model.total
    ?alignedTableCanvas(model,width,{...axis,left:axis.left*ratio,band:axis.band*ratio},legend)
    :chartTableCanvas(model,width,rtl,legend);
  const canvas=document.createElement('canvas');
  canvas.width=Math.max(image.naturalWidth,Math.ceil(table.width*scale));
  canvas.height=chartHeight+Math.ceil(table.height*scale);
  if(canvas.width>maxSide||canvas.height>maxSide||canvas.width*canvas.height>maxArea)
    throw new Error('The chart and data table are too large for one image. Choose a smaller table row limit.');
  const context=canvas.getContext('2d');
  if(!context)throw new Error('Unable to render the chart and data table.');
  context.fillStyle='#ffffff';context.fillRect(0,0,canvas.width,canvas.height);
  context.drawImage(image,0,0,image.naturalWidth,chartHeight,(canvas.width-image.naturalWidth)/2,0,image.naturalWidth,chartHeight);
  context.drawImage(table,(canvas.width-table.width*scale)/2,chartHeight,table.width*scale,table.height*scale);
  return canvas.toDataURL('image/png');
}
