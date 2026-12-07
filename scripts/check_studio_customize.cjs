const assert = require('node:assert/strict');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
let base = process.env.APP_TEST_URL;
const fs = require('node:fs');
const path = require('node:path');
const frontend = path.resolve(__dirname,'../frontend');
const html = path.join(frontend,'builder-chart-check.html');
const entry = path.join(frontend,'src/studioCustomizeCheck.tsx');
const fixture = `import React from 'react';
import {createRoot} from 'react-dom/client';
import {LegalAnalyticsStudio} from './LegalStudioPage';
import KoboCustomize from './KoboCustomize';
import './kobo.css';
import './koboOrganization.css';
import './styles.css';
import './workspace.css';
const metadata: any = {source:'Synthetic chart fixture',features:{detention:true},availability:{assessments:true,legalservices:true,beneficiaries:true,awareness:false},sheets:[{id:'assessments',name:'Assessments',rows:21,columns:['Project','Status','Month']}]};
const theme: any = new URL(location.href).searchParams.get('theme');
document.documentElement.dataset.theme = theme;
const root=createRoot(document.getElementById('root')!);
const workspace = new URL(location.href).searchParams.get('workspace');
const question:any={id:'needs',name:'needs',label:'Protection needs',group:'',repeat:'',kind:'category',chart:'column',statistics:{},denominator:10,total:10,missing:0,
  percentageBasis:'Share of filtered total',breakdowns:[{id:'open',label:'Open',denominator:6,totalCount:6},{id:'closed',label:'Closed',denominator:4,totalCount:4}],
  rows:[{id:'north',label:'North',count:6,percent:60,series:[{id:'open',count:4,percent:40},{id:'closed',count:2,percent:20}]},
    {id:'south',label:'South',count:4,percent:40,series:[{id:'open',count:2,percent:20},{id:'closed',count:2,percent:20}]}],colors:{}};
const project:any={id:'fixture',form:{questions:[]}};
const settings:any={language:'en',filters:[],questions:{needs:{breakdowns:['status'],chart:'column',colors:{}}}};
if(workspace)root.render(<main className="kobo-shell"><KoboCustomize result={question} project={project} settings={settings}
  onApply={draft=>{document.body.dataset.applied=JSON.stringify(draft)}} onClose={()=>{}} onExcel={async()=>{}}/></main>);
else root.render(<LegalAnalyticsStudio metadata={metadata} theme={theme} onOpenCase={()=>{}}/>);`;

async function check(browser, width, theme) {
  const page = await browser.newPage({viewport:{width,height:900},acceptDownloads:true});
  page.setDefaultTimeout(12000);
  const errors = [], queries = [];
  page.on('pageerror',error=>errors.push(error.stack || String(error)));
  try {
    await page.route('**/api/legal/analytics-dashboard',route=>route.fulfill({json:{dataset:'assessments',total:0,matchedRows:0,page:1,pageSize:100,kpis:[],trend:[],statusTrends:[],charts:[],filterOptions:{},columns:[],rows:[],warnings:[]}}));
    await page.route('**/api/legal/explorer-filters/**',route=>route.fulfill({json:{columns:[{name:'Project',values:['North','South']}]}}));
    await page.route('**/api/legal/studio',route=>{
      const query = route.request().postDataJSON();
      queries.push(query);
      const rows = query.filters.Project ? ['South'] : ['North - Legal protection and documentation outreach','South'];
      const data = rows.flatMap((row,i)=>query.columnDimension
        ? [{row,column:'Open',count:i+2},{row,column:'Closed',count:(i+1)*3}]
        : [{row,column:'Total',count:(i+1)*6}]);
      return route.fulfill({json:{page:query.dataset,rowDimension:query.rowDimension,columnDimension:query.columnDimension,measure:query.measure,cells:data,total:data.reduce((sum,item)=>sum+item.count,0)}});
    });
    const workbooks = [];
    await page.route('**/api/table-workbook',route=>{
      workbooks.push(route.request().postDataJSON());
      return route.fulfill({contentType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',body:'Workbook fixture'});
    });
    await page.addInitScript(()=>{
      Object.defineProperty(navigator.clipboard,'write',{value:async items=>{
        const png = await items[0].getType('image/png');
        const header=await png.slice(0,24).arrayBuffer();
        window.copiedChartPng = Array.from(new Uint8Array(header,0,8));
        window.copiedChartHeight = new DataView(header).getUint32(20);
      }});
    });
    await page.goto(base+'/builder-chart-check.html?theme='+theme,{waitUntil:'domcontentloaded'});
    await page.getByRole('button',{name:'Custom Builder',exact:true}).click();
    const output = page.getByRole('button',{name:'Output',exact:true});
    const selectOutput = async name => {
      await output.click();
      await page.getByRole('option',{name,exact:true}).click();
    };
    const customize = page.getByRole('button',{name:'Customize chart',exact:true});
    if (width > 800) {
      await customize.hover();
      await page.waitForFunction(()=>getComputedStyle(document.querySelector('.builder-customize-button')).color==='rgb(255, 255, 255)');
      assert.equal(await customize.locator('svg').evaluate(icon=>getComputedStyle(icon).stroke),'rgb(255, 255, 255)');
    }
    const appliedPlot = page.locator('.studio-canvas .js-plotly-plot');
    await appliedPlot.locator('.barlayer .point path').first().click({force:true});
    const barColor = page.getByRole('dialog',{name:'Edit chart color'});
    await barColor.getByRole('textbox',{name:'HEX color for South',exact:true}).fill('#CC2255');
    await barColor.getByRole('button',{name:'Apply',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('.studio-canvas .js-plotly-plot')?.data?.[0]?.marker?.color?.[0]==='#CC2255');
    await customize.click();
    const dialog = page.getByRole('dialog',{name:'Customize chart'});
    const preview = dialog.locator('.builder-plot .js-plotly-plot');
    const showPane = async name => {
      if (width <= 800) await dialog.getByRole('tab',{name,exact:true}).click();
    };
    await showPane('Preview');
    await preview.waitFor();
    await preview.locator('.barlayer .point path').first().click({force:true});
    await barColor.getByRole('textbox',{name:'HEX color for South',exact:true}).fill('#337799');
    await barColor.getByRole('button',{name:'Apply',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('.builder-chart-dialog .js-plotly-plot')?.data?.[0]?.marker?.color?.[0]==='#337799');
    assert.equal(await appliedPlot.evaluate(node=>node.data[0].marker.color[0]),'#CC2255');
    await page.keyboard.press('Tab');
    assert(await dialog.evaluate(node=>node.contains(document.activeElement)));
    await showPane('Settings');
    assert(await dialog.getByRole('button',{name:/100% stacked bar/}).isDisabled());
    const originalRequests = queries.length;
    await dialog.getByRole('button',{name:'Pie',exact:true}).click();
    await showPane('Preview');
    await preview.locator('.pielayer .slice').first().waitFor();
    await showPane('Settings');
    await dialog.getByRole('button',{name:'Appearance',exact:true}).click();
    await dialog.getByLabel('Chart title',{exact:true}).fill('Legal services by project');
    await dialog.getByRole('button',{name:'Bold title',exact:true}).click();
    await dialog.getByRole('button',{name:'Colors',exact:true}).click();
    for (const name of ['Balanced','Solid blue','Theme gradient','Glacier Blue','Warm']) {
      assert.equal(await dialog.getByRole('button',{name:name+' palette',exact:true}).count(),1);
    }
    await dialog.getByRole('button',{name:'Reset colors',exact:true}).click();
    await dialog.getByRole('button',{name:'Ocean palette',exact:true}).click();
    await dialog.getByRole('button',{name:'Color for South chart',exact:true}).click();
    const colorPicker = page.getByRole('dialog',{name:'Edit chart color'});
    await colorPicker.waitFor();
    await page.keyboard.press('Escape');
    await colorPicker.waitFor({state:'hidden'});
    await showPane('Preview');
    await page.waitForFunction(()=>document.querySelector('dialog .js-plotly-plot')?.layout?.title?.text==='<b>Legal services by project</b>');
    assert.equal(queries.length,originalRequests);
    assert(await dialog.evaluate(node=>node.scrollWidth<=node.clientWidth+1));
    assert(await preview.evaluate(node=>node.clientWidth>200 && node.clientWidth<=node.closest('.kobo-customize-preview-chart').clientWidth));
    if (process.env.STUDIO_TEST_SCREENSHOTS) await dialog.screenshot({path:path.join(process.env.STUDIO_TEST_SCREENSHOTS,'studio-customize-'+width+'.png')});
    await dialog.getByRole('button',{name:'Apply changes',exact:true}).click();
    const plot = page.locator('.studio-canvas .js-plotly-plot');
    await plot.locator('.pielayer .slice').first().waitFor();
    await page.waitForFunction(()=>document.querySelector('.studio-canvas .js-plotly-plot')?.layout?.title?.text==='<b>Legal services by project</b>');
    assert.equal(await plot.evaluate(node=>node.data[0].marker.colors[0]),'#1E3A5F');
    const openExport = () => page.getByRole('button',{name:'Export',exact:true}).click();
    await openExport();
    const exportPopup = page.locator('.studio-export-menu .kobo-action-popup');
    const bounds = await exportPopup.boundingBox();
    assert(bounds && bounds.x>=0 && bounds.x+bounds.width<=width+1);
    await page.getByRole('button',{name:'Copy chart image',exact:true}).click();
    await page.getByRole('status').filter({hasText:'Chart image copied'}).waitFor();
    assert.deepEqual(await page.evaluate(()=>window.copiedChartPng),[137,80,78,71,13,10,26,10]);
    if (width>900) {
      for (const format of ['PNG','PDF']) {
        await openExport();
        const download = page.waitForEvent('download',{timeout:15000});
        await page.getByRole('button',{name:'Chart '+format,exact:true}).click();
        assert.equal((await download).suggestedFilename(),'legal-services-by-project.'+format.toLowerCase());
      }
      await openExport();
      const [download] = await Promise.all([
        page.waitForEvent('download'),
        page.getByRole('button',{name:'Pivot Excel',exact:true}).click(),
      ]);
      assert.match(download.suggestedFilename(),/pivot\.xlsx$/);
      assert.equal(workbooks[0].rows[0].Count,12);
    }
    await customize.click();
    await dialog.getByRole('button',{name:'Reset to defaults',exact:true}).click();
    await showPane('Preview');
    await preview.locator('.barlayer .point').first().waitFor();
    await dialog.getByRole('button',{name:'Cancel',exact:true}).click();
    assert.equal((await output.innerText()).trim(),'Pie');
    await customize.click();
    await dialog.getByRole('button',{name:'Reset to defaults',exact:true}).click();
    await page.keyboard.press('Escape');
    await dialog.waitFor({state:'hidden'});
    assert.equal((await output.innerText()).trim(),'Pie');
    await page.getByRole('button',{name:'Columns / Series',exact:true}).click();
    await page.getByRole('option',{name:'Status',exact:true}).click();
    await page.getByText(/Switched to Ranked bar/).waitFor();
    await selectOutput('100% stacked bar');
    await page.waitForFunction(()=>document.querySelector('.studio-canvas .js-plotly-plot')?.layout?.yaxis?.range?.[1]===100);
    const totals = await plot.evaluate(node=>node.data[0].y.map((value,i)=>value+node.data[1].y[i]));
    assert(totals.every(value=>Math.abs(value-100)<1e-6));
    await plot.locator('.barlayer .trace').first().locator('.point path').first().click({force:true});
    await barColor.getByRole('textbox',{name:'HEX color for Open',exact:true}).fill('#116644');
    await barColor.getByRole('button',{name:'Apply',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('.studio-canvas .js-plotly-plot')?.data?.[0]?.marker?.color==='#116644');
    await selectOutput('Heatmap');
    await plot.locator('.heatmaplayer').waitFor();
    await selectOutput('Pivot table');
    await page.locator('.studio-table tbody tr').first().waitFor();
    await openExport();
    assert(await page.getByRole('button',{name:'Chart PNG',exact:true}).isDisabled());
    await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('button',{name:'Pivot Excel',exact:true}).click(),
    ]);
    assert(workbooks.at(-1).columns.includes('Open (% of filtered total)'));

    await page.getByRole('button',{name:'Measure',exact:true}).click();
    await Promise.all([
      page.waitForResponse(response=>response.url().endsWith('/api/legal/studio')),
      page.getByRole('option',{name:'Unique beneficiaries',exact:true}).click(),
    ]);
    assert.equal(queries.at(-1).measure,'beneficiaries');
    await page.getByRole('button',{name:'Filters',exact:true}).click();
    await page.locator('.shared-filter-drawer summary').filter({hasText:'Project'}).click();
    await Promise.all([
      page.waitForResponse(response=>response.url().endsWith('/api/legal/studio')),
      page.getByRole('checkbox',{name:'South',exact:true}).check(),
    ]);
    assert.deepEqual(queries.at(-1).filters,{Project:['South']});
    await page.getByRole('button',{name:'Done',exact:true}).click();
    await selectOutput('Ranked bar');
    await customize.click();
    await dialog.getByRole('button',{name:'Reset to defaults',exact:true}).click();
    await dialog.getByRole('button',{name:'Apply changes',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('.studio-canvas .js-plotly-plot')?.layout?.title?.text==='Project by Status');
    await customize.click();
    await dialog.getByRole('button',{name:'Appearance',exact:true}).click();
    await dialog.getByRole('group',{name:'Show chart title',exact:true}).getByText('Hide',{exact:true}).click();
    await dialog.getByRole('group',{name:'Gridlines',exact:true}).getByText('Hide',{exact:true}).click();
    await dialog.getByRole('button',{name:'Bar width',exact:true}).click();
    await dialog.getByRole('option',{name:'Custom',exact:true}).click();
    await dialog.getByRole('slider',{name:'Bar width in percent'}).press('Home');
    await dialog.getByRole('button',{name:'Bar spacing',exact:true}).click();
    await dialog.getByRole('option',{name:'Custom',exact:true}).click();
    await dialog.getByRole('slider',{name:'Bar spacing adjustment'}).press('End');
    await showPane('Preview');
    await dialog.getByRole('button',{name:'Apply changes',exact:true}).click();
    await page.waitForFunction(()=>{
      const layout = document.querySelector('.studio-canvas .js-plotly-plot')?.layout;
      return layout?.title?.text==='' && layout?.xaxis?.showgrid===false && layout?.bargap>.9;
    });
    await customize.click();
    await dialog.getByRole('button',{name:'Styles',exact:true}).click();
    assert.equal(await dialog.getByRole('button',{name:/^Apply .+ style$/}).count(),8);
    await dialog.getByRole('button',{name:'Apply Chart + Data Table style',exact:true}).click();
    await showPane('Preview');
    await dialog.getByRole('region',{name:'Data values'}).waitFor();
    await showPane('Settings');
    await dialog.getByRole('button',{name:'Undo style',exact:true}).click();
    await dialog.getByRole('button',{name:'Apply Presentation style',exact:true}).click();
    await dialog.getByRole('button',{name:'Chart & values',exact:true}).click();
    await dialog.getByRole('button',{name:'Column',exact:true}).click();
    await dialog.getByRole('button',{name:'Styles',exact:true}).click();
    await dialog.getByRole('button',{name:'Save current style',exact:true}).click();
    await dialog.getByLabel('Style name',{exact:true}).fill('Quarterly chart');
    await dialog.getByRole('button',{name:'Save style',exact:true}).click();
    await dialog.getByRole('button',{name:'Edit Quarterly chart',exact:true}).click();
    await dialog.getByText('Advanced style settings',{exact:true}).click();
    await dialog.getByRole('button',{name:'Corner shape',exact:true}).click();
    await dialog.getByRole('option',{name:'Square',exact:true}).click();
    await showPane('Preview');
    await page.waitForFunction(()=>document.querySelector('.builder-chart-dialog .js-plotly-plot')?.layout?.barcornerradius===0);
    await showPane('Settings');
    await dialog.locator('.chart-style-editor').getByRole('button',{name:'Cancel',exact:true}).click();
    await showPane('Preview');
    await page.waitForFunction(()=>document.querySelector('.builder-chart-dialog .js-plotly-plot')?.layout?.barcornerradius===8);
    await showPane('Settings');
    await dialog.getByRole('button',{name:'Edit Quarterly chart',exact:true}).click();

    await dialog.getByLabel('Style name',{exact:true}).fill('Quarterly report');
    await dialog.getByRole('button',{name:'Save style',exact:true}).click();
    await dialog.getByRole('button',{name:'Appearance',exact:true}).click();
    await dialog.getByRole('button',{name:'Label placement',exact:true}).click();
    await dialog.getByRole('option',{name:'Callout',exact:true}).click();
    await dialog.getByRole('checkbox',{name:'Switch rows and columns'}).check();
    await dialog.getByRole('button',{name:'Legend',exact:true}).click();
    await dialog.getByRole('option',{name:'Bottom',exact:true}).click();
    await dialog.getByRole('group',{name:'Data table below chart'}).getByText('Show',{exact:true}).click();
    await dialog.getByText('Advanced table options',{exact:true}).click();
    const tableValues=dialog.getByRole('button',{name:'Table values',exact:true});
    assert.equal(await tableValues.evaluate(node=>getComputedStyle(node).display),'grid');
    await tableValues.press('ArrowDown');
    const valuesMenu=dialog.getByRole('listbox',{name:'Table values options'});
    await valuesMenu.getByRole('option',{name:'Counts',exact:true}).waitFor();
    assert.equal(await valuesMenu.getByRole('option',{name:'Counts',exact:true}).getAttribute('aria-selected'),'true');
    await page.keyboard.press('Escape');
    await valuesMenu.waitFor({state:'hidden'});

    await dialog.getByRole('checkbox',{name:'Show totals',exact:true}).check();
    await dialog.getByRole('textbox',{name:'Value label text',exact:true}).fill('Recorded cases');
    await showPane('Preview');
    await dialog.getByRole('region',{name:'Data values'}).getByRole('rowheader',{name:'Recorded cases',exact:true}).waitFor();
    await showPane('Settings');
    await dialog.getByRole('group',{name:'Single value label'}).getByText('Hide',{exact:true}).click();
    await showPane('Preview');
    await dialog.getByRole('region',{name:'Data values'}).getByRole('columnheader',{name:'Open',exact:true}).waitFor();
    assert.equal(await dialog.getByRole('region',{name:'Data values'}).getByRole('rowheader').count(),0);
    assert.equal(await dialog.getByRole('region',{name:'Data values'}).getByRole('cell',{name:'2',exact:true}).count(),1);
    await showPane('Settings');
    await dialog.getByRole('group',{name:'Single value label'}).getByText('Show',{exact:true}).click();
    await showPane('Preview');
    await dialog.getByRole('region',{name:'Data values'}).getByRole('columnheader',{name:'Open',exact:true}).waitFor();
    await showPane('Settings');
    await dialog.getByRole('button',{name:'Styles',exact:true}).click();
    await dialog.getByRole('button',{name:'Apply Default style',exact:true}).click();
    await showPane('Preview');
    await dialog.getByRole('region',{name:'Data values'}).getByRole('columnheader',{name:'Open',exact:true}).waitFor();
    await page.waitForFunction(()=>document.querySelector('.builder-chart-dialog .js-plotly-plot')?.layout?.barcornerradius===0);
    await dialog.getByRole('button',{name:'Undo style',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('.builder-chart-dialog .js-plotly-plot')?.layout?.barcornerradius===8);
    assert.equal(await dialog.getByRole('button',{name:'Undo style',exact:true}).count(),0);

    await dialog.getByRole('button',{name:'Apply changes',exact:true}).click();
    await page.locator('.studio-canvas .chart-column-table').waitFor();
    const totalRow=page.locator('.studio-canvas .chart-column-totals');
    assert.equal((await totalRow.locator('strong').innerText()).trim(),'Total');
    assert.equal((await totalRow.locator('.chart-column-total-value').innerText()).trim(),'5');

    const geometry=await page.locator('.studio-canvas').evaluate(node=>{
      const bounds=selector=>node.querySelector(selector).getBoundingClientRect();
      return {baseline:bounds('.draglayer .nsewdrag').bottom,tableTop:bounds('.chart-column-table table').top,
        tableBottom:bounds('.chart-column-table table').bottom,legendTop:bounds('.chart-table-legend').top};
    });
    assert(geometry.tableTop>=geometry.baseline&&geometry.tableTop-geometry.baseline<6,JSON.stringify(geometry));
    assert(geometry.legendTop>=geometry.tableBottom);
    const columnPositions=await page.locator('.studio-canvas').evaluate(node=>{
      const centers=selector=>[...node.querySelectorAll(selector)].map(element=>{
        const rect=element.getBoundingClientRect();
        return rect.left+rect.width/2;
      });
      return {bars:centers('.barlayer .point path'),headers:centers('.chart-column-table thead th')};
    });
    assert.equal(columnPositions.headers.length,2);
    assert(columnPositions.headers.every((x,index)=>Math.abs(x-columnPositions.bars[index])<2));
    await page.waitForFunction(()=>{
      const layout=document.querySelector('.studio-canvas .js-plotly-plot')?.layout;
      return layout?.barcornerradius===8 && layout?.annotations?.some(item=>item.showarrow);
    });
    const chartHeight=await appliedPlot.evaluate(node=>node.clientHeight*2);
    await openExport();
    await page.getByRole('button',{name:'Copy chart image',exact:true}).click();
    await page.waitForFunction(height=>window.copiedChartHeight>height,chartHeight);
    if(width>900){
      await openExport();
      const [pdf]=await Promise.all([page.waitForEvent('download'),page.getByRole('button',{name:'Chart PDF',exact:true}).click()]);
      const contents=fs.readFileSync(await pdf.path(),'latin1');
      assert((contents.match(/\/Type \/Page\b/g)||[]).length>=2);
    }
    for(const workspace of ['kobo','custom']){
      await page.goto(base+'/builder-chart-check.html?theme='+theme+'&workspace='+workspace,{waitUntil:'domcontentloaded'});
      const kobo=page.getByRole('dialog',{name:'Customize needs'});
      await kobo.getByRole('button',{name:'Styles',exact:true}).click();
      await kobo.getByRole('button',{name:'Apply Quarterly report style',exact:true}).click();
      await kobo.getByRole('button',{name:'Apply Default style',exact:true}).click();
      await kobo.getByRole('button',{name:'Undo style',exact:true}).click();
      await kobo.getByRole('button',{name:'Edit Quarterly report',exact:true}).click();
      await kobo.getByText('Advanced style settings',{exact:true}).click();
      await kobo.getByRole('button',{name:'Corner shape',exact:true}).click();
      await kobo.getByRole('option',{name:'Square',exact:true}).click();
      if(width<=800)await kobo.getByRole('tab',{name:'Preview',exact:true}).click();
      await page.waitForFunction(()=>document.querySelector('.kobo-customize .js-plotly-plot')?.layout?.barcornerradius===0);
      if(width<=800)await kobo.getByRole('tab',{name:'Settings',exact:true}).click();
      await kobo.locator('.chart-style-editor').getByRole('button',{name:'Cancel',exact:true}).click();

      await kobo.getByRole('button',{name:'Appearance',exact:true}).click();
      await kobo.getByRole('checkbox',{name:'Switch rows and columns'}).check();
      await kobo.getByRole('group',{name:'Data table below chart'}).getByText('Show',{exact:true}).click();
      if(width<=800)await kobo.getByRole('tab',{name:'Preview',exact:true}).click();
      await kobo.getByRole('region',{name:'Data values'}).getByRole('columnheader',{name:'Open',exact:true}).waitFor();
      if(workspace==='kobo'){
        const height=await kobo.locator('.js-plotly-plot').evaluate(node=>node.clientHeight);
        await page.evaluate(()=>{window.copiedChartHeight=0});
        await kobo.getByRole('button',{name:'Export',exact:true}).click();
        await kobo.getByRole('button',{name:'Copy chart image',exact:true}).click();
        await page.waitForFunction(chartHeight=>window.copiedChartHeight>chartHeight,height);
      }
      await kobo.getByRole('button',{name:'Apply changes',exact:true}).click();
      const draft=JSON.parse(await page.locator('body').getAttribute('data-applied'));
      assert.equal(draft.appearance.barCornerRadius,8);
      assert.equal(draft.appearance.switchAxes,true);
      if(workspace==='custom'){
        if(width<=800)await kobo.getByRole('tab',{name:'Settings',exact:true}).click();
        await kobo.getByRole('button',{name:'Styles',exact:true}).click();
        await kobo.getByRole('button',{name:'Delete Quarterly report',exact:true}).click();
        await kobo.getByRole('button',{name:'Delete',exact:true}).click();
        assert.equal(await kobo.getByRole('button',{name:'Apply Quarterly report style',exact:true}).count(),0);
      }
    }
    assert.deepEqual(errors,[]);
    console.log('Custom Builder checked at '+width+' px ('+theme+')');
  } catch (error) {
    console.error({errors, url:page.url(), body:(await page.locator('body').innerText().catch(()=>'' )).slice(0,500)});
    throw error;
  } finally {
    await page.close();
  }
}

(async()=>{
  let browser, server;
  const created = [];
  try {
    fs.writeFileSync(html,'<div id="root"></div><script type="module" src="/src/studioCustomizeCheck.tsx"></script>',{flag:'wx'});
    created.push(html);
    fs.writeFileSync(entry,fixture,{flag:'wx'});
    created.push(entry);
    if (!base) {
      const {pathToFileURL} = require('node:url');
      const {build} = await import(pathToFileURL(require.resolve('vite',{paths:[frontend]})).href);
      const {createServer} = require('node:http');
      const output = await build({root:frontend,logLevel:'error',build:{write:false,rollupOptions:{input:html}}});
      const files = new Map(output.output.map(file=>['/'+file.fileName,file]));
      server = createServer((request,response)=>{
        const file = files.get(new URL(request.url,'http://localhost').pathname);
        if (!file) { response.writeHead(404).end(); return; }
        const ext = path.extname(file.fileName);
        const types = {'.html':'text/html','.js':'application/javascript','.css':'text/css'};
        response.writeHead(200,{'Content-Type':types[ext] || 'application/octet-stream'}).end(file.type==='chunk'?file.code:file.source);
      });
      await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
      base = 'http://127.0.0.1:'+server.address().port;
    }
    browser = await chromium.launch({executablePath:process.env.EDGE_PATH || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true});
    await check(browser,1280,'glass-light');
    await check(browser,390,'glass-dark');
  } finally {
    await browser?.close();
    if (server) await new Promise(resolve=>server.close(resolve));
    for (const file of created) fs.rmSync(file,{force:true});
  }
})().catch(error=>{console.error(error);process.exitCode=1});
