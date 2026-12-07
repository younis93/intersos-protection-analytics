const assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH||'playwright');
const base=process.env.APP_TEST_URL||'http://127.0.0.1:5188';
(async()=>{let browser;try{
  browser=await chromium.launch({executablePath:process.env.EDGE_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true});
  const page=await browser.newPage(),errors=[],requests=[];page.on('pageerror',error=>errors.push(String(error)));
  const alert=page.getByRole('dialog',{name:'Application update'}).getByRole('alert');
  await page.route('**/api/update/check',async route=>{await new Promise(resolve=>requests.push({route,resolve}));});
  const finish=async(index,json,status=200)=>{const request=requests[index];await request.route.fulfill({status,json,headers:{'access-control-allow-origin':'*'}});request.resolve();};
  const available={enabled:true,available:true,currentVersion:'1.0.49',latestVersion:'1.0.50',notes:'1. Performance: Faster navigation.\n2. Email: Preview and edit emails.',sizeBytes:84183192};
  await page.goto(base+'/?homeWeatherTest=1',{waitUntil:'commit'});
  await page.getByRole('button',{name:'Check for updates',exact:true}).waitFor();
  const elapsed=await page.evaluate(async()=>{const start=performance.now();document.querySelector('[aria-label="Check for updates"]').click();while(!document.querySelector('[aria-label="Application update"]'))await new Promise(requestAnimationFrame);return performance.now()-start;});
  assert(elapsed<250,`Dialog took ${elapsed}ms to open`);
  await page.getByRole('heading',{name:'Checking for updates…',exact:true}).waitFor();assert.equal(requests.length,1);
  assert.equal(await page.locator('.update-icon svg').evaluate(node=>getComputedStyle(node).animationName),'update-icon-turn');
  await page.getByRole('button',{name:'Close',exact:true}).click();await page.getByRole('button',{name:'Check for updates',exact:true}).click();
  assert.equal(requests.length,1,'Repeated clicks duplicated the pending check');
  await page.getByRole('button',{name:'Close',exact:true}).click();await finish(0,available);
  await page.waitForFunction(()=>document.querySelector('[aria-label="Check for updates"]')?.getAttribute('title')==='Version 1.0.50 is available');
  assert.equal(await page.getByRole('dialog',{name:'Application update'}).count(),0,'Late startup response reopened a dismissed dialog');
  await page.getByRole('button',{name:'Check for updates',exact:true}).click();await page.locator('.update-release-notes').waitFor();
  assert.equal(await page.locator('.update-release-notes li').count(),2,'Cached release notes should appear during refresh');
  await page.waitForFunction(()=>document.querySelector('.update-check-status'));
  assert.equal(requests.length,2);await finish(1,{detail:'Synthetic connection failure'},500);
  await alert.waitFor();assert.equal(await page.locator('.update-release-notes li').count(),2);
  assert.match(await alert.textContent(),/Try again in a moment/);
  await page.getByRole('button',{name:'Check again',exact:true}).click();
  await page.waitForFunction(()=>!document.querySelector('.update-check-error'));
  assert.equal(requests.length,3);await finish(2,{enabled:true,available:false,currentVersion:'1.0.50',latestVersion:'1.0.50'});
  await page.getByRole('heading',{name:'You’re up to date',exact:true}).waitFor();
  await page.getByRole('button',{name:'Close',exact:true}).click();await page.getByRole('button',{name:'Check for updates',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.update-check-status'));
  await finish(3,{enabled:true,available:false,currentVersion:'1.0.50',message:'Unable to check for updates: network unavailable'});
  await page.getByRole('button',{name:'Check again',exact:true}).waitFor();
  assert.match(await alert.textContent(),/Check your internet connection/);

  await page.reload({waitUntil:'commit'});
  await page.getByRole('button',{name:'Check for updates',exact:true}).click();
  await page.getByRole('heading',{name:'Checking for updates…',exact:true}).waitFor();
  await finish(4,{enabled:true,available:false,currentVersion:'1.0.50',checkFailed:true,message:'The app couldn’t reach GitHub. Check your internet connection and try again.'});
  await page.getByRole('heading',{name:'Unable to check for updates',exact:true}).waitFor();
  assert.match(await alert.textContent(),/Check your internet connection/);
  assert.equal(await page.locator('.update-check-status').count(),0);
  assert.equal(await page.locator('.update-icon').getAttribute('data-updating'),'false');
  await page.getByRole('button',{name:'Check again',exact:true}).click();
  await page.getByRole('heading',{name:'Checking for updates…',exact:true}).waitFor();
  assert.equal(await alert.count(),0);
  await finish(5,{enabled:true,available:false,currentVersion:'1.0.50',latestVersion:'1.0.50'});
  await page.getByRole('heading',{name:'You’re up to date',exact:true}).waitFor();
  for(const [workspace,hash] of [['legal','#/legal/overview'],['kobo','#/kobo'],['custom','#/custom']]){
    const direct=await browser.newPage();
    try{
      let checks=0;
      await direct.route('**/api/update/check',async route=>{
        checks++;
        await route.fulfill({json:available,headers:{'access-control-allow-origin':'*'}});
      });
      await direct.goto(`${base}/?startupEpoch=${Date.now()}&startupPage=${workspace}`,{waitUntil:'commit'});
      const dialog=direct.getByRole('dialog',{name:'Application update'});
      await dialog.getByRole('heading',{name:'Version 1.0.50 is available',exact:true}).waitFor();
      assert.equal(new URL(direct.url()).hash,hash);
      assert.equal(checks,1);
      await dialog.getByRole('button',{name:'Later',exact:true}).click();
      await direct.evaluate(()=>{window.location.hash='#/'});
      const homeUpdate=direct.getByRole('button',{name:'Check for updates',exact:true});
      await homeUpdate.waitFor();
      assert.equal(await homeUpdate.getAttribute('title'),'Version 1.0.50 is available');
      assert.equal(await dialog.count(),0,'Returning Home reopened a dismissed update');
      assert.equal(checks,1,'Returning Home repeated the startup check');
    }finally{await direct.close();}
  }
  assert.deepEqual(errors,[]);console.log(JSON.stringify({openMs:Math.round(elapsed),pendingRequestsShared:true,cachedNotesImmediate:true,closeRemainsClosed:true,errorRetry:true,directStartupWorkspaces:true,pageErrors:errors}));
}finally{await browser?.close();}})().catch(error=>{console.error(error);process.exit(1)});
