const assert = require('node:assert/strict');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');

const folder = 'C:\\Synthetic Downloads';
const recoveredFolder = 'C:\\Recovered Downloads';
const csv = 'Case ID,Name,URL\n0080888,Synthetic Person,https://files.example.test/.png\n,Skipped,bad\n';
const sourceRow = {row: 2, caseId: '0080888', name: 'Synthetic Person', url: 'https://files.example.test/.png'};
const laterRow = {row: 11, caseId: '0011', name: 'Later Person', url: 'https://files.example.test/later.pdf'};
const filename = '0080888 - Synthetic Person.png';
const completed = {id: 'synthetic', batchId: 'current', row: 2, caseId: '0080888', name: 'Synthetic Person', filename, folder,
  status: 'completed', received: 64, total: 64, message: ''};
const failed = {...completed, id: 'failed-example', filename: 'Missing attachment.pdf', status: 'failed', received: 0,
  url: 'https://files.example.test/missing.pdf?signature=synthetic%2Fvalue&expires=12345',
  message: 'The attachment could not be found (HTTP 404).', nextAction: 'Check that the attachment still exists and replace the link.'};

async function assertSelectLayout(control) {
  assert.ok(await control.evaluate(button => {
    const field = button.closest('.app-select');
    const label = field.querySelector('.app-select-label').getBoundingClientRect();
    const value = button.querySelector('span').getBoundingClientRect();
    const bounds = field.getBoundingClientRect();
    return label.height > 0 && label.bottom <= value.top &&
      label.left >= bounds.left && value.right <= bounds.right &&
      Math.abs(label.left - value.left) < 1;
  }), 'Dropdown label should align above the selected value');
}

async function assertFilenameSetupLayout(page) {
  const filenamePanel = page.getByRole('region', {name: 'Filename', exact: true});
  assert.ok(await filenamePanel.evaluate(panel => {
    const layout = panel.closest('.ld-configuration');
    const preview = layout.querySelector('.ld-filename-example');
    const source = panel.closest('.ld-source-panel');
    const sourceStyle = getComputedStyle(source);
    const contentWidth = source.clientWidth - parseFloat(sourceStyle.paddingLeft) - parseFloat(sourceStyle.paddingRight);
    const left = panel.getBoundingClientRect(), right = preview.getBoundingClientRect();
    const fits = [source, layout, panel, preview].every(element => element.scrollWidth <= element.clientWidth + 1);
    const aligned = contentWidth > 760 ? Math.abs(left.top - right.top) < 1 && right.left > left.right
      : Math.abs(left.left - right.left) < 1 && right.top > left.bottom;
    return fits && aligned;
  }), 'Setup controls and preview should fit side by side or stack at narrow widths');
}

async function checkPage(browser, theme, width) {
  const page = await browser.newPage({viewport: {width, height: 1000}});
  const compress = width > 500;
  const finished = compress ? {...completed, compression: {status: 'optimized', message: '', mode: 'smaller', savedBytes: 42, originalFilename: '0080888 - Synthetic Person (original).png'}} : completed;
  let submitted = false;
  let cleared = false;
  let allCleared = false;
  let resetAt = null;
  let totalsReads = 0;
  let relocated = false;
  let concurrency = 3;
  let optimizationConcurrency = 5;
  let inspections = 0;
  let directPreviews = 0;
  let smallerPreviews = 0;
  let releaseJpeg;
  const holdJpeg = new Promise(resolve => {releaseJpeg = resolve;});
  const saved = {id: 'saved-source', name: 'Previously imported.xlsx', importedAt: 1760000000000};
  const workspace = {id: 'workspace:current:legalservices', name: 'legalservices.csv', origin: 'workspace'};
  const imported = {id: 'uploaded-source', name: 'batch.csv', importedAt: 1760000010000};
  const sheets = [{name: 'batch', headers: ['Case ID', 'Name', 'URL', 'Alternate name / الاسم', 'Project', 'Project'].map((label, index) => ({index, label})),
    mapping: {caseId: 0, name: 1, url: 2}}];
  try {
    await page.addInitScript(({theme, folder, recoveredFolder}) => {
      localStorage.setItem('app-theme', theme);
      localStorage.setItem('legal-platform-theme', theme);
      window.openRequests = [];
      window.folderRequests = [];
      Object.defineProperty(navigator, 'clipboard', {value: {writeText: async value => {window.copiedAttachmentURL = value;}}});
      window.pywebview = {api: {
        choose_legal_download_folder: async current => {
          window.folderRequests.push(current);
          if (window.cancelNextFolder) {
            window.cancelNextFolder = false;
            return null;
          }
          return current ? recoveredFolder : folder;
        },
        open_legal_download: async (...args) => window.openRequests.push(args),
      }};
    }, {theme, folder, recoveredFolder});
    const queueResponse = (query = new URLSearchParams()) => {
      const currentFailure = relocated ? {...failed, folder: recoveredFolder} : failed;
      const olderFailure = {...failed, id: 'old-failure', batchId: 'previous', filename: 'An earlier attachment.pdf', caseId: '', message: '', nextAction: ''};
      const cancelled = {...completed, id: 'cancelled-example', filename: 'Cancelled attachment.pdf', status: 'cancelled', received: 0};
      const items = submitted && !allCleared ? [currentFailure, olderFailure, ...(cleared ? [] : [finished]), cancelled] : [];
      const counts = items.reduce((result, item) => ({...result, [item.status]: (result[item.status] ?? 0) + 1}), {all: items.length});
      const filter = query.get('status') || 'all';
      const sizes = {downloadedBytes: items.reduce((sum, item) => sum + item.received, 0),
        completedOriginalBytes: counts.completed ? 64 : 0, finalBytes: counts.completed ? finished.compression?.savedBytes ?? 64 : 0};
      return {revision: `${cleared ? '4' : relocated ? '3' : submitted ? '2' : '1'}:${concurrency}:${optimizationConcurrency}:${allCleared}:${filter}`,
        items: items.filter(item => filter === 'all' || item.status === filter), filter, page: 0, matched: counts[filter] ?? 0, counts, sizes,
        speed: 0, transfers: 0, canContinue: false, batches: [], currentBatchId: submitted ? 'current' : '', paused: false, concurrency, optimizationConcurrency};
    };
    await page.route(sourceRow.url, route => route.fulfill({
      contentType: 'image/png',
      body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l2sAAAAASUVORK5CYII=', 'base64'),
    }));
    await page.route('**/api/**', async route => {
      const request = route.request();
      const {pathname: path, searchParams: query} = new URL(request.url());
      let data = {ready: false, loading: false, warnings: [], availability: {beneficiaries: width > 500}, sheets: []};
      if (path.endsWith('/export-recovery')) {
        data = [];
      } else if (path.endsWith('/downloads/sources')) {
        data = {sources: inspections ? [workspace, imported, saved] : [workspace, saved]};
      } else if (path.includes('/downloads/sources/')) {
        const id = decodeURIComponent(path.split('/').at(-1));
        const selected = [workspace, imported, saved].find(source => source.id === id);
        if (request.method() === 'PATCH') selected.displayName = request.postDataJSON().displayName;
        const available = id === workspace.id ? [{...sheets[0], headers: [...sheets[0].headers.filter(header => [0, 2, 4, 5].includes(header.index)),
          {index: -1, label: 'Name from Beneficiaries'}], mapping: {caseId: 0, name: -1, url: 2}}] : sheets;
        data = {...selected, sheets: available};
      } else if (path.endsWith('/downloads/inspect')) {
        assert.match(request.postData(), /batch\.csv/);
        inspections += 1;
        data = {...imported, sheets};
      } else if (path.endsWith('/legal/case')) {
        const {query, caseIds} = request.postDataJSON();
        assert.equal(query, '');
        assert.ok(['0080888', '0004'].includes(caseIds[0]));
        const beneficiary = {'Case ID': '0080888', 'Name (Filter Color Red)': 'Source Beneficiary'};
        const assessment = {assessment: {'Assessment ID': 'A1'}, services: [
          {service: {'Service ID': 'S1', 'Secured documents files': sourceRow.url}, followups: [], fees: []},
        ]};
        data = {cases: caseIds[0] === beneficiary['Case ID'] ? [{beneficiary, assessments: [assessment]}] : []};
      } else if (path.endsWith('/downloads/preview/source-values')) {
        const {column} = request.postDataJSON();
        data = {values: Object.fromEntries([2, 3, 4, 6, 7, 8, 9, 10, 11].map(row => [row, column === 4
          ? [3, 4].includes(row) ? 'Outreach' : 'Protection' : [3, 4].includes(row) ? 'Referral' : row === 6 ? 'Other' : 'Intake']))};
      } else if (path.endsWith('/downloads/preview')) {
        assert.match(request.postData(), /name="sourceId"\r\n\r\n(?:(?:saved|uploaded)-source|workspace:current:legalservices)/);
        assert.doesNotMatch(request.postData(), /name="file"/);
        assert.match(request.postData(), /"caseId":0,"name":(?:[13]|-1),"url":2/);
        assert.match(request.postData(), /name="wholeSheet"\r\n\r\ntrue/);
        assert.doesNotMatch(request.postData(), /name="includeSourceValues"/);
        const previewName = request.postData().includes('"name":-1') ? 'Linked Beneficiary' : request.postData().includes('"name":3') ? 'Alternate Person' : sourceRow.name;
        const form = await new Request('http://localhost', {method: 'POST', headers: request.headers(), body: request.postDataBuffer()}).formData();
        const {parts, separator} = JSON.parse(form.get('filenamePattern'));
        const format = (row, extension, alternate = '') => {
          const values = [row.caseId, row.name, '', alternate, row.sourceValues?.['4'], row.sourceValues?.['5']];
          const namedFields = {caseId: row.caseId, name: row.name};
          const stem = parts.map(part => part.kind === 'text' ? part.text : part.kind === 'field' ? namedFields[part.field] : values[part.column]).filter(Boolean).join(separator);
          return {...row, filename: stem ? stem + extension : '', extension, filenameStem: stem,
              groupFolder: form.has('groupColumns') ? JSON.parse(form.get('groupColumns')).map(column => values[column] || 'Unspecified').join('/') : undefined};
        };
        data = {rows: [
          format({...sourceRow, name: previewName, error: '', sourceValues: {'4': 'Protection', '5': 'Intake'}}, '.png', 'Alternate Person'),
          {row: 3, caseId: '', name: 'Skipped', url: 'bad', filename: '', error: 'Missing Case ID.', sourceValues: {'4': 'Outreach', '5': 'Referral'}},
          format({row: 4, caseId: '0004', name: 'Earlier Person', url: 'https://files.example.test/earlier.pdf', error: '', alreadyDownloaded: true, sourceValues: {'4': 'Outreach', '5': 'Referral'}}, '.pdf'),
          {row: 5, caseId: '0005', name: 'No attachment', url: '', filename: '', error: 'Missing URL.'},
          ...[6, 7, 8, 9, 10].map(row => {
            const item = format({...laterRow, row, error: '', alreadyDownloaded: true, sourceValues: {'4': 'Protection', '5': row === 6 ? 'Other' : 'Intake'}}, '.pdf');
            return form.has('manualFilename') ? item : {...item, filename: 'Attachment ' + row + '.pdf'};
          }),
          format({...laterRow, error: '', alreadyDownloaded: true, sourceValues: {'4': 'Protection', '5': 'Intake'}}, '.pdf'),
        ]};
      } else if (path.endsWith('/downloads/pasted-links')) {
        const {text} = request.postDataJSON();
        assert.equal(text, 'https://files.example.test/doc.png\ninvalid\nhttps://files.example.test/doc.png');
        data = {rows: [
          {row: 1, caseId: '', name: '', url: 'https://files.example.test/doc.png', filenameStem: 'doc', filename: 'doc.png', extension: '.png', error: '', websiteFolder: 'files.example.test'},
          {row: 3, caseId: '', name: '', url: 'https://files.example.test/doc.png', filenameStem: 'doc', filename: 'doc.png', extension: '.png',
            error: 'This link is already in the pasted list.', duplicate: true, websiteFolder: 'files.example.test'},
          {row: 2, caseId: '', name: '', url: 'invalid', filename: '', error: 'Enter a valid URL.'},
        ]};
      } else if (path.endsWith('/downloads/compression-preview')) {
        const options = request.postDataJSON();
        if (options.convertTo === 'jpeg') {
          assert.equal(options.url, 'https://files.example.test/doc.png');
          await holdJpeg;
          return route.fulfill({json: {originalBytes: 64, savedBytes: 7, status: 'converted', message: '', outputExtension: '.jpg'}}).catch(() => {});
        } else if (options.convertTo) {
          assert.deepEqual(options, {url: 'https://files.example.test/doc.png', mode: compress ? 'smaller' : 'lossless', convertTo: 'webp', ...(!compress && {compress: false})});
          directPreviews += 1;
          if (directPreviews === 1) return route.fulfill({status: 503, json: {detail: 'Sample measurement temporarily unavailable.'}});
          data = {originalBytes: 64, savedBytes: 50, status: 'converted', message: '', outputExtension: '.webp'};
        } else if (options.url === 'https://files.example.test/doc.png') {
          assert.equal(options.mode, 'smaller');
          data = {originalBytes: 64, savedBytes: 48, status: 'optimized', message: '', outputExtension: '.png'};
        } else if (options.url === laterRow.url) {
          return route.fulfill({status: 400, json: {detail: 'The link did not return a supported PDF or image.'}});
        } else if (options.url === 'https://files.example.test/earlier.pdf') {
          data = {originalBytes: 64, savedBytes: 50, status: 'optimized', message: ''};
        } else if (options.mode === 'balanced') {
          assert.deepEqual(options, {url: sourceRow.url, mode: 'balanced'});
          data = {originalBytes: 64, savedBytes: 64, status: 'unchanged', message: 'This setting did not reduce the file size.'};
        } else {
          assert.deepEqual(options, {url: sourceRow.url, mode: 'smaller'});
          smallerPreviews += 1;
          data = {originalBytes: 64, savedBytes: 42, status: 'optimized', message: '', source: 'saved-original'};
        }
      } else if (path.endsWith('/downloads/failed.xlsx')) {
        assert.equal(new URL(request.url()).searchParams.get('batchId'), null);
        return route.fulfill({contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', body: 'synthetic workbook bytes'});
      } else if (path.endsWith('/downloads/case-files')) {
        data = queueResponse().items.filter(item => item.caseId === query.get('caseId'));
      } else if (path.endsWith('/downloads/totals') || path.endsWith('/downloads/totals/reset')) {
        if (request.method() === 'POST') resetAt = Date.now();
        else totalsReads += 1;
        data = resetAt ? {resetAt, downloaded: 0, original: 0, final: 0, copies: 0, partial: 0, completed: 0, failed: 0, cancelled: 0}
          : {resetAt, downloaded: 80, original: 64, final: compress ? 42 : 64, copies: compress ? 64 : 0, partial: 16, completed: 1, failed: 2, cancelled: 1};
      } else if (path.endsWith('/downloads')) {
        assert.equal(query.get('view'), 'page');
        if (request.method() === 'POST') {
          const body = request.postDataJSON();
          if (body.source === 'Pasted URLs') {
            assert.equal(body.folder, recoveredFolder);
            assert.deepEqual(body.rows, [{row: 1, caseId: '', name: '', url: 'https://files.example.test/doc.png', filenameStem: 'Renamed', groupFolder: 'Case attachments'}]);
            assert.deepEqual(body.pasteSetup, {grouping: 'custom', subfolder: 'Case attachments', naming: 'sequence', prefix: 'Case', skipDuplicates: true});
            assert.equal(body.convertTo, 'webp');
          } else {
            const {importSetup, ...submission} = body;
            assert.equal(importSetup.sourceId, imported.id);
            assert.deepEqual(importSetup.groupColumns, [4]);
            assert.deepEqual(submission, {folder, concurrency: 3, rows: [{...sourceRow, filenameStem: '0080888 - Synthetic Person', groupFolder: 'Protection'}, {...laterRow, filenameStem: '0011 - Later Person', groupFolder: 'Protection'}], source: 'batch.csv', sheet: 'batch',
              ...(compress ? {compress: true, keepOriginal: true, compressionMode: 'smaller'} : {})});
          }
          submitted = true;
          data = {...queueResponse(query), submittedBatchId: 'current'};
        } else {
          data = queueResponse(query);
        }
      } else if (path.endsWith('/downloads/actions')) {
        if (request.postDataJSON().action === 'concurrency') {
          concurrency = request.postDataJSON().concurrency;
        } else if (request.postDataJSON().action === 'optimizationConcurrency') {
          optimizationConcurrency = request.postDataJSON().optimizationConcurrency;
        } else if (request.postDataJSON().action === 'relocate') {
          assert.deepEqual(request.postDataJSON(), {action: 'relocate', folder: recoveredFolder, ids: [failed.id]});
          relocated = true;
        } else if (request.postDataJSON().action === 'newSession') {
          allCleared = true;
        } else {
          assert.deepEqual(request.postDataJSON(), {action: 'clear', clearStatus: 'completed'});
          cleared = true;
        }
        data = queueResponse(query);
      }
      await route.fulfill({json: data});
    });

    const base = process.env.APP_TEST_URL || 'http://127.0.0.1:5198';
    await page.goto(`${base}/?appTheme=${theme}#/legal/downloads`);
    await page.getByRole('heading', {name: 'Import files', exact: true}).waitFor();
    assert.equal(await page.getByRole('region', {name: 'Save attachments'}).count(), 0);
    assert.equal(await page.getByRole('button', {name: 'Start new session', exact: true}).isDisabled(), true);
    assert.equal(await page.getByRole('button', {name: 'Download files', exact: true}).count(), 0);
    const queuePanel = page.getByRole('region', {name: 'Download queue'});
    await queuePanel.getByText('No downloads in the queue.', {exact: true}).waitFor();
    assert.equal(await queuePanel.locator('.ld-current-indicators').count(), 0);
    assert.equal(totalsReads, 0);
    assert.ok(await page.locator('.ld-source-grid').evaluate(grid => {
      const upload = grid.querySelector('.ld-upload-trigger').getBoundingClientRect();
      const [saved, source] = [...grid.querySelectorAll('.ld-source-picker')].map(element => element.getBoundingClientRect());
      return saved.left === source.left && saved.bottom <= source.top && (grid.clientWidth > 730 ? upload.right <= saved.left : upload.bottom <= saved.top);
    }));
    assert.equal(await queuePanel.getByRole('group', {name: 'Filter downloads by status'}).count(), 0);
    assert.equal(await page.getByRole('heading', {name: 'Download Attachments', exact: true}).count(), 0);
    assert.equal(await page.getByText('Match your spreadsheet columns to the fields used to name and download each file.', {exact: true}).count(), 0);
    assert.equal(await page.locator('nav button').getByText('Download Attachments', {exact: true}).textContent(), 'Download Attachments');
    assert.equal(await page.locator('html').getAttribute('data-theme'), theme);
    const choose = page.getByRole('button', {name: 'Upload spreadsheet', exact: true});
    await choose.focus();
    assert.ok(await choose.evaluate(element => element === document.activeElement));
    assert.ok(await choose.evaluate(element => {
      const trigger = element.getBoundingClientRect();
      const icon = element.querySelector('.ld-upload-icon').getBoundingClientRect();
      return Math.abs((trigger.left + trigger.width / 2) - (icon.left + icon.width / 2)) < 1;
    }));
    if (width < 500) {
      const keyboardPicker = page.waitForEvent('filechooser');
      await choose.press('Enter');
      await (await keyboardPicker).setFiles([]);
      const transfer = await page.evaluateHandle(contents => {
        const data = new DataTransfer();
        data.items.add(new File([contents], 'batch.csv', {type: 'text/csv'}));
        return data;
      }, csv);
      await page.locator('.ld-upload').dispatchEvent('drop', {dataTransfer: transfer});
      await transfer.dispose();
    } else {
      const picker = page.waitForEvent('filechooser');
      await choose.click({position: {x: 12, y: 12}});
      await (await picker).setFiles({name: 'batch.csv', mimeType: 'text/csv', buffer: Buffer.from(csv)});
    }
    const preview = page.getByLabel('Spreadsheet preview');
    await preview.getByText(filename, {exact: true}).waitFor();
    const filenameExample = page.getByRole('status', {name: 'Filename preview'});
    await filenameExample.getByText(filename, {exact: true}).waitFor();
    assert.equal(await preview.getByText('No attachment', {exact: true}).count(), 0);
    const compressOption = page.getByRole('checkbox', {name: 'Compress attachments'});
    assert.equal(await compressOption.isChecked(), true);
    if (!compress) await compressOption.uncheck();
    const copyLink = preview.getByRole('button', {name: 'Copy URL for row 2', exact: true});
    await copyLink.click();
    await page.getByText('Attachment URL copied', {exact: true}).waitFor();
    assert.equal(await page.evaluate(() => window.copiedAttachmentURL), sourceRow.url);
    const imageLink = preview.getByRole('button', {name: 'Preview attachment for row 2', exact: true});
    assert.equal(await preview.getByRole('button', {name: 'Preview attachment for row 3', exact: true}).count(), 0);
    await imageLink.click();
    const imageDialog = page.getByRole('dialog', {name: 'Preview ' + filename, exact: true});
    const image = imageDialog.getByRole('img', {name: filename});
    await image.waitFor();
    await page.waitForFunction(expected => [...document.querySelectorAll('dialog[open] img')].some(img => img.alt === expected && img.naturalWidth === 1), filename);
    assert.equal(await image.getAttribute('src'), sourceRow.url);
    await page.keyboard.press('Escape');
    await imageDialog.waitFor({state: 'hidden'});
    assert.equal(await imageLink.evaluate(button => document.activeElement === button), true);
    const caseOpener = preview.getByRole('button', {name: 'Open case 0080888'});
    await caseOpener.click();
    const dialog = page.getByRole('dialog', {name: 'Case 0080888'});
    await dialog.getByRole('heading', {name: compress ? 'Source Beneficiary' : 'Attachment records'}).waitFor();
    assert.ok(await dialog.evaluate(element => {
      const panel = element.querySelector('.case-modal-panel');
      const bounds = panel.getBoundingClientRect();
      const body = element.querySelector('.case-modal-scroll');
      const viewport = document.documentElement;
      return element.matches(':modal') &&
        Math.abs(bounds.left + bounds.right - viewport.clientWidth) < 3 &&
        Math.abs(bounds.top + bounds.bottom - viewport.clientHeight) < 3 &&
        bounds.top > 0 && bounds.bottom < viewport.clientHeight &&
        panel.contains(document.elementFromPoint(bounds.left + 20, bounds.top + 20)) &&
        getComputedStyle(body).overflowY === 'auto';
    }));
    if (compress) {
      await dialog.locator('.assessment-node > summary').click();
      await dialog.locator('.service-node > summary').click();
      await dialog.getByRole('button', {name: 'Preview .png', exact: true}).click();
      const caseImage = page.getByRole('dialog', {name: 'Preview .png', exact: true});
      await caseImage.getByRole('img', {name: '.png', exact: true}).waitFor();
      assert.equal(await caseImage.evaluate(element => element.matches(':modal')), true);
      await page.keyboard.press('Escape');
      await caseImage.waitFor({state: 'hidden'});
      assert.equal(await dialog.isVisible(), true);
    }
    await page.keyboard.press('Escape');
    await dialog.waitFor({state: 'hidden'});
    assert.equal(await caseOpener.evaluate(button => document.activeElement === button), true);
    await preview.getByRole('button', {name: 'Open case 0004'}).click();
    const missing = page.getByRole('dialog', {name: 'Case 0004'});
    await missing.getByRole('heading', {name: 'Attachment records'}).waitFor();
    await missing.getByRole('cell', {name: '0004 - Earlier Person.pdf'}).waitFor();
    await missing.getByRole('button', {name: 'Close case review'}).click();
    await missing.waitFor({state: 'hidden'});
    const savedPicker = page.getByRole('button', {name: 'Choose imported spreadsheet', exact: true});
    await page.getByRole('button', {name: 'Import from data source', exact: true}).click();
    await page.getByRole('option', {name: 'legalservices.csv', exact: true}).click();
    await choose.getByText(workspace.name, {exact: true}).waitFor();
    await filenameExample.getByText('0080888 - Linked Beneficiary.png', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Name', exact: true}).getByText('Name from Beneficiaries', {exact: true}).waitFor();
    const previewCard = page.getByRole('region', {name: 'File preview'});
    const filterDrawer = page.getByRole('complementary', {name: 'Filter attachments'});
    const openFilters = () => previewCard.getByRole('button', {name: /^Filters/}).click();
    const field = label => filterDrawer.locator('summary').filter({hasText: label});
    await openFilters();
    await filterDrawer.getByRole('textbox', {name: 'Search filters'}).fill('project');
    await field('Project · Column 5').click();
    await filterDrawer.getByRole('textbox', {name: 'Search values for Project · Column 5'}).fill('out');
    await filterDrawer.getByRole('checkbox', {name: 'Outreach', exact: true}).check();
    await field('Project · Column 6').click();
    await filterDrawer.getByRole('checkbox', {name: 'Intake', exact: true}).check();
    await filterDrawer.getByRole('button', {name: 'Done'}).click();
    await previewCard.getByText('No attachments match these filters.').waitFor();
    await previewCard.getByRole('button', {name: 'Reset filters', exact: true}).last().click();
    await preview.getByText('0080888 - Linked Beneficiary.png', {exact: true}).waitFor();
    await savedPicker.click();
    await page.getByRole('option', {name: /Previously imported\.xlsx/}).click();
    await choose.getByText(saved.name, {exact: true}).waitFor();
    assert.equal(await page.getByRole('button', {name: 'Rename', exact: true}).count(), 0);
    await preview.getByText(filename, {exact: true}).waitFor();
    await savedPicker.click();
    await page.getByRole('option', {name: /batch\.csv/}).click();
    await preview.getByText(filename, {exact: true}).waitFor();
    assert.equal(inspections, 1);
    if (width < 500) assert.ok(await page.getByLabel('Spreadsheet preview').evaluate(element => element.scrollWidth <= element.clientWidth + 1));
    const nameSelect = page.getByRole('button', {name: 'Name', exact: true});
    await nameSelect.press('ArrowDown');
    assert.deepEqual(await page.getByRole('textbox', {name: 'Search name'}).evaluate(input => {
      const style = getComputedStyle(input);
      return [style.borderTopWidth, style.outlineStyle, document.activeElement === input];
    }), ['0px', 'none', true]);
    await page.getByRole('textbox', {name: 'Search name'}).fill('alternate');
    await page.getByRole('option', {name: 'Alternate name / الاسم · Column 4'}).click();
    await filenameExample.getByText('0080888 - Alternate Person.png', {exact: true}).waitFor();
    await nameSelect.click();
    await page.getByRole('option', {name: 'Name · Column 2', exact: true}).click();
    await preview.getByText(filename, {exact: true}).waitFor();
    const naming = page.getByRole('group', {name: 'Filename mode'});
    const automatic = naming.getByRole('button', {name: /^Automatic/});
    const manual = naming.getByRole('button', {name: /^Manual/});
    const addColumn = page.getByRole('button', {name: 'Add filename column'});
    assert.equal(await automatic.getAttribute('aria-pressed'), 'true');
    const filenamePanel = page.getByRole('region', {name: 'Filename', exact: true});
    const mappingPanel = page.getByRole('region', {name: 'Match spreadsheet columns'});
    assert.equal(await filenamePanel.getByRole('region', {name: 'Match spreadsheet columns'}).count(), 1);
    await assertFilenameSetupLayout(page);
    const addText = filenamePanel.getByRole('button', {name: 'Add text', exact: true});
    const separatorControl = filenamePanel.getByRole('button', {name: 'Separator', exact: true});
    const chooseSeparator = async name => {
      await separatorControl.click();
      await page.getByRole('option', {name, exact: true}).click();
    };
    const groupControl = filenamePanel.getByRole('button', {name: 'Add level', exact: true});
    await assertSelectLayout(separatorControl);
    await assertSelectLayout(groupControl);
    await groupControl.click();
    await page.getByRole('option', {name: 'Project (Column 5)', exact: true}).click();
    await filenameExample.getByText('Protection\\' + filename, {exact: true}).waitFor();
    await addText.click();
    await filenamePanel.getByRole('textbox', {name: 'Text for filename part 3'}).fill('Intake');
    await filenamePanel.getByRole('button', {name: 'Move text part 3 earlier'}).click();
    await filenamePanel.getByRole('button', {name: 'Move Name earlier'}).click();
    await chooseSeparator('Underscore (_)');
    await filenameExample.getByText('Protection\\0080888_Synthetic Person_Intake.png', {exact: true}).waitFor();
    await filenamePanel.getByRole('button', {name: 'Move Name earlier'}).click();
    await chooseSeparator('Custom');
    const customSeparator = filenamePanel.getByRole('textbox', {name: 'Custom separator'});
    await customSeparator.fill('/');
    await filenamePanel.getByRole('alert').getByText(/Windows forbids/).waitFor();
    await customSeparator.fill('+');
    await filenameExample.getByText('Protection\\Synthetic Person+0080888+Intake.png', {exact: true}).waitFor();
    await filenamePanel.getByRole('button', {name: 'Remove text part 3'}).click();
    await filenamePanel.getByRole('button', {name: 'Move Case ID earlier'}).click();
    await chooseSeparator('Dash with spaces');
    await filenamePanel.getByRole('button', {name: 'Remove Project (Column 5)', exact: true}).click();
    await filenameExample.getByText(filename, {exact: true}).waitFor();
    await manual.click();
    assert.equal(await mappingPanel.count(), 0);
    await assertFilenameSetupLayout(page);
    await separatorControl.focus();
    await assertSelectLayout(separatorControl);
    await assertSelectLayout(groupControl);
    const sourceUrl = filenamePanel.getByRole('button', {name: 'URL', exact: true});
    assert.equal(await sourceUrl.count(), 0);
    assert.equal(await filenamePanel.getByRole('button', {name: 'Sheet', exact: true}).count(), 0);
    await automatic.click();
    await mappingPanel.getByRole('button', {name: 'URL', exact: true}).click();
    await page.getByRole('option', {name: 'Choose a column', exact: true}).click();
    await manual.click();
    await filenamePanel.getByRole('heading', {name: 'Set attachment source'}).waitFor();
    await filenamePanel.getByText('Choose a URL column and use different columns for each mapped field.', {exact: true}).waitFor();
    await sourceUrl.click();
    await page.getByRole('option', {name: 'URL · Column 3', exact: true}).click();
    await sourceUrl.waitFor({state: 'hidden'});
    const filenameInput = preview.getByRole('textbox', {name: 'Filename for spreadsheet row 2'});
    const waitForFilename = value => page.waitForFunction(expected => document.querySelector('input[aria-label="Filename for spreadsheet row 2"]')?.value === expected, value);
    await filenameInput.waitFor();
    assert.equal(await filenameInput.inputValue(), '');
    await filenameExample.getByText('Type a name in the file table to see it here.', {exact: true}).waitFor();
    assert.equal(await preview.getByRole('checkbox', {name: 'Select spreadsheet row 2'}).isDisabled(), true);
    await filenameInput.fill('Client document.png');
    await filenameExample.getByText('Client document.png', {exact: true}).waitFor();
    await filenameInput.press('Tab');
    assert.equal(await filenameInput.inputValue(), 'Client document');
    assert.equal(await preview.getByRole('checkbox', {name: 'Select spreadsheet row 2'}).isChecked(), true);
    await addColumn.click();
    await page.getByRole('option', {name: 'Alternate name / الاسم · Column 4'}).click();
    await filenameInput.waitFor();
    await filenameExample.getByText('Client document.png', {exact: true}).waitFor();
    await addText.click();
    await filenamePanel.getByRole('textbox', {name: 'Text for filename part 2'}).fill('Memo');
    await filenamePanel.getByRole('button', {name: 'Move text part 2 earlier'}).click();
    await filenameExample.getByText('Client document.png', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Reset filename for spreadsheet row 2 to pattern'}).click();
    await waitForFilename('Memo - Alternate Person');
    await filenamePanel.getByRole('button', {name: 'Remove text part 1'}).click();
    await waitForFilename('Alternate Person');
    await addColumn.click();
    await page.getByRole('option', {name: 'Case ID · Column 1'}).click();
    await waitForFilename('Alternate Person - 0080888');
    await filenameExample.getByText('Alternate Person - 0080888.png', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Move Case ID earlier'}).click();
    await waitForFilename('0080888 - Alternate Person');
    await filenameExample.getByText('0080888 - Alternate Person.png', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Remove Alternate name / الاسم'}).click();
    await waitForFilename('0080888');
    const filenameParts = filenamePanel.getByRole('list', {name: 'Filename part order'});
    const caseIdPart = filenameParts.getByRole('listitem').filter({hasText: 'Case ID'});
    assert.equal(await caseIdPart.getByText('Case ID', {exact: true}).count(), 1);
    assert.equal(await caseIdPart.getByRole('button', {name: /^Rename/}).count(), 0);
    assert.equal(await caseIdPart.getByRole('textbox').count(), 0);
    await addText.click();
    const customText = filenameParts.getByRole('textbox', {name: 'Text for filename part 2'});
    assert.deepEqual(await customText.evaluate(input => {
      const style = getComputedStyle(input);
      return [input === document.activeElement, style.borderRadius, style.outlineStyle, style.outlineOffset, style.borderTopColor];
    }), [true, '8px', 'solid', '-2px', 'rgba(0, 0, 0, 0)']);
    await customText.fill('Reference');
    await customText.press('Enter');
    await waitForFilename('0080888 - Reference');
    await filenameParts.getByRole('button', {name: 'Remove text part 2'}).click();
    await waitForFilename('0080888');
    await automatic.click();
    await mappingPanel.waitFor({state: 'visible'});
    await filenameExample.getByText(filename, {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Sheet', exact: true}).click();
    assert.equal(await page.getByRole('option', {name: 'batch', exact: true}).getAttribute('aria-selected'), 'true');
    await page.keyboard.press('Escape');
    await page.getByRole('listbox', {name: 'Sheet options'}).waitFor({state: 'hidden'});
    const skipped = previewCard.getByRole('button', {name: /^Skipped \d/});
    await skipped.click();
    await page.getByText('Missing Case ID.', {exact: true}).waitFor();
    await skipped.click();
    const limit = page.getByRole('button', {name: 'Simultaneous downloads'});
    await limit.locator('..').click({position: {x: 12, y: 14}});
    await page.getByRole('option', {name: '4 files', exact: true}).click();
    await limit.getByText('4 files', {exact: true}).waitFor();
    await limit.press('ArrowDown');
    await page.getByRole('option', {name: '3 files', exact: true}).click();
    await limit.getByText('3 files', {exact: true}).waitFor();
    const optimizationLimit = page.getByRole('button', {name: 'Simultaneous optimizations'});
    await optimizationLimit.getByText('5 files', {exact: true}).waitFor();
    await optimizationLimit.click();
    assert.deepEqual(await page.getByRole('listbox', {name: 'Simultaneous optimizations options'}).getByRole('option').allTextContents(), ['5 files', '7 files', '10 files', '15 files', '20 files']);
    await page.getByRole('option', {name: '20 files', exact: true}).click();
    await optimizationLimit.getByText('20 files', {exact: true}).waitFor();
    assert.equal(optimizationConcurrency, 20);
    assert.equal(concurrency, 3);
    const navigation = previewCard.locator('.ld-preview-navigation');
    assert.equal(await navigation.getByRole('button', {name: /^Filters/}).count(), 1);
    assert.equal(await navigation.getByText('Total', {exact: true}).count(), 1);
    assert.equal(await navigation.getByRole('button', {name: 'Next page'}).count(), 1);
    assert.equal(await previewCard.getByRole('button', {name: 'Show repeat downloads'}).count(), 0);
    const allFiles = preview.getByRole('checkbox', {name: 'Select all matching files across pages'});
    assert.equal(await allFiles.evaluate(input => input.indeterminate), true);
    await allFiles.check();
    await page.getByRole('button', {name: 'Download 8 files', exact: true}).waitFor();
    await previewCard.getByRole('button', {name: 'Next page'}).click();
    const laterRepeat = preview.getByRole('checkbox', {name: 'Select spreadsheet row 11'});
    assert.equal(await laterRepeat.isChecked(), true);
    const selectReady = previewCard.getByRole('button', {name: 'Select all ready', exact: true});
    assert.equal(await selectReady.locator('svg').count(), 1);
    await selectReady.click();
    await page.getByRole('button', {name: 'Download 1 file', exact: true}).waitFor();
    assert.equal(await laterRepeat.isChecked(), false);
    await previewCard.getByRole('button', {name: 'Previous page'}).click();
    const invalidRow = preview.getByRole('checkbox', {name: 'Select spreadsheet row 3'});
    assert.equal(await invalidRow.isChecked(), false);
    assert.equal(await invalidRow.isDisabled(), true);
    const repeat = page.getByRole('checkbox', {name: 'Select spreadsheet row 4'});
    assert.equal(await repeat.isChecked(), false);
    await openFilters();
    assert.equal(await navigation.getByRole('button', {name: /^Filters/}).getAttribute('aria-expanded'), 'true');
    await field('Review status').click();
    await filterDrawer.getByRole('checkbox', {name: 'Already downloaded', exact: true}).check();
    await filterDrawer.getByRole('button', {name: 'Done'}).click();
    await filterDrawer.waitFor({state: 'hidden'});
    assert.equal(await allFiles.isChecked(), false);
    await allFiles.check();
    await page.getByRole('button', {name: 'Download 7 files', exact: true}).waitFor();
    await previewCard.getByRole('button', {name: 'Next page'}).click();
    assert.equal(await preview.getByRole('checkbox', {name: 'Select spreadsheet row 11'}).isChecked(), true);
    await allFiles.uncheck();
    assert.equal(await preview.getByRole('checkbox', {name: 'Select spreadsheet row 11'}).isChecked(), false);
    await previewCard.getByRole('button', {name: 'Select all repeat downloads'}).click();
    await page.getByRole('button', {name: 'Download 7 files', exact: true}).waitFor();
    assert.equal(await preview.getByRole('checkbox', {name: 'Select spreadsheet row 11'}).isChecked(), true);
    await previewCard.getByRole('button', {name: 'Deselect repeat downloads'}).click();
    assert.equal(await preview.getByRole('checkbox', {name: 'Select spreadsheet row 11'}).isChecked(), false);
    await previewCard.getByRole('button', {name: 'Previous page'}).click();
    await repeat.check();
    await page.getByRole('button', {name: 'Download 1 file', exact: true}).waitFor();
    await previewCard.getByRole('button', {name: 'Reset filters', exact: true}).click();
    assert.equal(await preview.locator('tbody tr').count(), 5);
    await openFilters();
    await field('Project · Column 5').click();
    await filterDrawer.getByRole('checkbox', {name: 'Protection', exact: true}).check();
    await field('Project · Column 6').click();
    await filterDrawer.getByRole('checkbox', {name: 'Intake', exact: true}).check();
    await filterDrawer.getByRole('button', {name: 'Done'}).click();
    await filterDrawer.waitFor({state: 'hidden'});
    await previewCard.getByRole('button', {name: 'Next page'}).click();
    assert.equal(await preview.locator('tbody tr').count(), 1);
    await preview.getByRole('checkbox', {name: 'Select spreadsheet row 11'}).check();
    await previewCard.getByRole('button', {name: 'Previous page'}).click();
    assert.equal(await preview.locator('tbody tr').count(), 5);
    const savePanel = page.getByRole('region', {name: 'Save attachments'});
    if (compress) await savePanel.getByRole('radio', {name: 'Extra small', exact: true}).waitFor();
    assert.equal(await savePanel.locator('summary').count(), 0);
    await compressOption.waitFor({state: 'visible'});
    await savePanel.getByRole('button', {name: 'Convert images to'}).waitFor({state: 'visible'});
    assert.equal(await compressOption.isChecked(), compress);
    if (compress) {
      assert.equal(await page.getByRole('radio', {name: 'Original quality'}).count(), 0);
      assert.equal(await page.getByRole('radio', {name: 'Smaller size', exact: true}).isChecked(), true);
      const measurement = page.getByRole('region', {name: 'Compression size preview'});
      await measurement.getByText('22 B (34.4%)', {exact: true}).waitFor();
      const measuredBeforePresetChange = smallerPreviews;
      await page.getByRole('radio', {name: 'Balanced', exact: true}).check();
      await measurement.getByText('Same size', {exact: true}).waitFor();
      await measurement.getByRole('button', {name: 'Try Smaller size'}).click();
      await measurement.getByText('22 B (34.4%)', {exact: true}).waitFor();
      assert.equal(smallerPreviews, measuredBeforePresetChange);
      const original = page.getByRole('checkbox', {name: 'Keep an original copy'});
      assert.equal(await original.isChecked(), false);
      await original.check();
      await page.getByText('Keeping both copies would use 106 B for this attachment.', {exact: true}).waitFor();
      await measurement.getByText('Measured from the saved original. The source link is currently unavailable for preview.', {exact: true}).waitFor();
      await previewCard.getByRole('button', {name: 'Next page'}).click();
      await measurement.getByText('Preview unavailable for row 11.', {exact: true}).waitFor();
      await measurement.getByRole('button', {name: 'Try another attachment'}).click();
      await measurement.getByText('22 B (34.4%)', {exact: true}).waitFor();
      await previewCard.getByRole('button', {name: 'Previous page'}).click();
    }
    const downloadOne = page.getByRole('button', {name: 'Download 1 file', exact: true});
    const downloadTwo = page.getByRole('button', {name: 'Download 2 files', exact: true});
    await groupControl.click();
    await page.getByRole('option', {name: 'Project (Column 5)', exact: true}).click();
    await filenameExample.getByText('Protection\\' + filename, {exact: true}).waitFor();
    assert.equal(await downloadTwo.isEnabled(), true);
    assert.equal(await page.getByRole('button', {name: 'Choose folder', exact: true}).count(), 0);
    await page.evaluate(() => {window.cancelNextFolder = true;});
    await downloadTwo.click();
    assert.equal(submitted, false);
    assert.equal(await page.getByRole('checkbox', {name: 'Select spreadsheet row 2'}).isChecked(), true);
    assert.deepEqual(await page.evaluate(() => window.folderRequests), ['']);
    await downloadTwo.click();
    const queue = page.getByRole('region', {name: 'Download queue'});
    await previewCard.getByRole('button', {name: 'Expand preview'}).waitFor();
    assert.equal(await preview.isVisible(), false);
    assert.equal(await queue.getByRole('heading', {name: 'Download queue'}).evaluate(heading => document.activeElement === heading), true);
    await queue.getByText('1 of 4 files completed', {exact: true}).waitFor();
    assert.equal(await queue.getByRole('region', {name: 'Download speed'}).count(), 0);
    const finalSize = queue.getByRole('region', {name: 'Final size', exact: true});
    const downloadedSize = queue.getByRole('region', {name: 'Downloaded size', exact: true});
    await downloadedSize.getByText('64 B', {exact: true}).waitFor();
    const sizeSummary = compress ? '22 B saved · 34.4% smaller' : 'No size change';
    await finalSize.getByText(compress ? '42 B' : '64 B', {exact: true}).waitFor();
    await finalSize.getByText(sizeSummary, {exact: true}).waitFor();
    const totalsButton = queue.getByRole('button', {name: 'Queue totals'});
    await totalsButton.click();
    const totals = page.getByRole('dialog', {name: 'Queue totals'});
    const metric = label => totals.locator('.ld-lifetime-metrics > div').filter({has: page.getByText(label, {exact: true})});
    await metric('Downloaded').getByText('80 B', {exact: true}).waitFor();
    await metric('Space saved').getByText(compress ? '22 B' : '0 B', {exact: true}).waitFor();
    await metric('Final size').getByText(compress ? '42 B' : '64 B', {exact: true}).waitFor();
    await metric('Retained originals').getByText(compress ? '64 B' : '0 B', {exact: true}).waitFor();
    assert.ok(await totals.evaluate(element => element.scrollWidth <= element.clientWidth + 1));
    await totals.getByText('Lifetime totals', {exact: true}).waitFor();
    await totals.getByRole('button', {name: 'Reset totals', exact: true}).click();
    const keepTotals = totals.getByRole('button', {name: 'Keep totals'});
    await keepTotals.waitFor();
    assert.equal(await keepTotals.evaluate(button => document.activeElement === button), true);
    await page.keyboard.press('Escape');
    await totals.getByText('Lifetime totals', {exact: true}).waitFor();
    await totals.getByRole('button', {name: 'Reset totals', exact: true}).click();
    await totals.getByRole('button', {name: 'Confirm reset'}).click();
    await totals.getByText('Queue totals reset.', {exact: true}).waitFor();
    await totals.getByText(/^Since /).waitFor();
    await metric('Downloaded').getByText('0 B', {exact: true}).waitFor();
    await page.keyboard.press('Escape');
    assert.equal(await totalsButton.evaluate(button => document.activeElement === button), true);
    await finalSize.getByText(sizeSummary, {exact: true}).waitFor();
    await savePanel.getByRole('button', {name: 'View queue', exact: true}).click();
    assert.equal(await queue.getByRole('heading', {name: 'Download queue'}).evaluate(heading => document.activeElement === heading), true);
    assert.equal(await queue.getByRole('button', {name: 'Pause all'}).count(), 0);
    const queueResults = queue.getByLabel('Download queue results');
    assert.ok(await queueResults.evaluate(element => element.scrollWidth <= element.clientWidth + 1));
    assert.equal(await queueResults.getByRole('row').nth(1).evaluate(element => getComputedStyle(element).display), width < 500 ? 'grid' : 'table-row');
    await queue.getByRole('button', {name: 'Paused 0', exact: true}).click();
    await queue.getByText('No downloads match this status.', {exact: true}).waitFor();
    await downloadedSize.getByText('64 B', {exact: true}).waitFor();
    await queue.getByRole('button', {name: 'Show all downloads'}).click();
    await queueResults.getByText(filename, {exact: true}).waitFor();
    await queue.getByRole('button', {name: 'Open case 0080888'}).first().click();
    await dialog.getByRole('heading', {name: compress ? 'Source Beneficiary' : 'Attachment records'}).waitFor();
    await dialog.getByRole('button', {name: 'Close case review'}).click();
    await queue.getByText('An earlier attachment.pdf', {exact: true}).waitFor();
    assert.equal(await queue.getByRole('button', {name: 'Batch history', exact: true}).count(), 0);
    await queue.getByRole('button', {name: 'Show in folder'}).click();
    await queue.getByRole('button', {name: 'Open file'}).click();
    if (compress) {
      await queue.getByText('22 B smaller', {exact: true}).waitFor();
      await queue.getByRole('button', {name: 'Open original'}).click();
    }
    assert.deepEqual(await page.evaluate(() => window.openRequests), [['synthetic', true], ['synthetic', false],
      ...(compress ? [['synthetic', false, true]] : [])]);
    const exportButton = queue.getByRole('button', {name: 'Export failed to Excel'});
    await queue.getByText(failed.message, {exact: true}).waitFor();
    await queue.getByText('What to try', {exact: true}).waitFor();
    const failedUrl = queue.getByRole('button', {name: `Copy URL for ${failed.filename}`, exact: true});
    assert.equal(await failedUrl.textContent(), failed.url);
    await failedUrl.click();
    await page.evaluate(() => {window.open = url => {window.openedFailedUrl = url; return null;};});
    await queue.getByRole('row').filter({hasText: failed.filename}).getByRole('button', {name: 'Open link', exact: true}).click();
    assert.equal(await page.evaluate(() => window.openedFailedUrl), failed.url);
    await page.getByText('Attachment URL copied', {exact: true}).waitFor();
    assert.equal(await page.evaluate(() => window.copiedAttachmentURL), failed.url);
    await queueResults.getByRole('row').filter({hasText: failed.filename}).getByRole('button', {name: 'Change folder', exact: true}).click();
    await queue.getByText(recoveredFolder, {exact: true}).waitFor();
    const download = page.waitForEvent('download');
    await exportButton.click();
    assert.equal((await download).suggestedFilename(), 'failed-attachment-downloads.xlsx');
    assert.ok(await page.locator('.legal-downloads').evaluate(element => element.scrollWidth <= element.clientWidth + 1));
    const clearFinished = queue.getByRole('button', {name: 'Clear finished'});
    const clearAll = queue.getByRole('button', {name: 'Clear all', exact: true});
    assert.equal(await queue.getByRole('button', {name: 'Retry failed', exact: true}).evaluate(button => getComputedStyle(button).backgroundColor),
      theme === 'glass-dark' ? 'rgb(71, 52, 17)' : 'rgb(255, 240, 204)');
    const queueActions = queue.getByRole('group', {name: 'Queue actions'});
    const clearBounds = await queue.getByRole('group', {name: 'Clear downloads'}).boundingBox();
    const actionsBounds = await queueActions.boundingBox();
    assert.ok(Math.abs(clearBounds.x + clearBounds.width - actionsBounds.x - actionsBounds.width) < 2);
    assert.equal(await clearFinished.evaluate(button => getComputedStyle(button).backgroundColor),
      theme === 'glass-dark' ? 'rgb(73, 50, 30)' : 'rgb(255, 236, 212)');
    assert.equal(await clearAll.evaluate(button => getComputedStyle(button).backgroundColor),
      theme === 'glass-dark' ? 'rgb(75, 42, 40)' : 'rgb(255, 231, 227)');
    await clearFinished.click();
    await queue.getByRole('button', {name: 'Open file'}).waitFor({state: 'hidden'});
    await finalSize.getByText('No completed files yet', {exact: true}).waitFor();
    await exportButton.waitFor();
    assert.ok(cleared);
    await queue.getByText('Cancelled attachment.pdf', {exact: true}).waitFor();
    await clearAll.click();
    await page.getByRole('alertdialog', {name: 'Clear the entire download queue?'}).getByRole('button', {name: 'Clear all', exact: true}).click();
    await queue.getByText('No downloads in the queue.').waitFor();
    await previewCard.getByRole('button', {name: 'Expand preview'}).waitFor();
    assert.ok(allCleared);
    await page.getByRole('button', {name: 'Paste URLs'}).click();
    assert.equal(await page.getByRole('button', {name: 'Download files', exact: true}).count(), 0);
    await page.getByRole('textbox', {name: 'Attachment URLs'}).fill('https://files.example.test/doc.png\ninvalid\nhttps://files.example.test/doc.png');
    await page.getByRole('button', {name: 'Review links'}).click();
    const linkPreview = page.getByLabel('Link preview');
    await linkPreview.getByText('Enter a valid URL.', {exact: true}).waitFor();
    assert.equal(await linkPreview.getByRole('checkbox', {name: 'Select link 2'}).isDisabled(), true);
    await page.getByText('1 duplicate link skipped', {exact: true}).waitFor();
    const duplicates = page.getByRole('button', {name: 'Duplicates 1'});
    await duplicates.click();
    await linkPreview.getByText('This link is already in the pasted list.').waitFor();
    await duplicates.click();
    await page.getByText('More settings', {exact: true}).click();
    const skipDuplicates = page.getByRole('checkbox', {name: /Skip duplicate links/});
    assert.equal(await skipDuplicates.isChecked(), true);
    await skipDuplicates.uncheck();
    assert.equal(await linkPreview.getByRole('checkbox', {name: 'Select link 3'}).isChecked(), true);
    await skipDuplicates.check();
    const group = page.getByRole('button', {name: 'Group files'});
    await group.click();
    await page.getByRole('option', {name: 'By website', exact: true}).click();
    await linkPreview.getByLabel('Folder files.example.test').waitFor();
    await group.click();
    await page.getByRole('option', {name: 'Custom subfolder', exact: true}).click();
    await page.getByRole('textbox', {name: 'Subfolder name'}).fill('Case attachments');
    await linkPreview.getByLabel('Folder Case attachments').waitFor();
    await page.getByRole('button', {name: 'Filename pattern'}).click();
    await page.getByRole('option', {name: 'Prefix and sequence', exact: true}).click();
    await page.getByRole('textbox', {name: 'Filename prefix'}).fill('Case');
    const linkFilename = linkPreview.getByRole('textbox', {name: 'Filename for link 1'});
    assert.equal(await linkFilename.inputValue(), 'Case-001');
    await linkFilename.fill('Renamed');
    const formatPicker = page.getByRole('button', {name: 'Convert images to'});
    await formatPicker.click();
    const jpegStarted = page.waitForRequest(request => request.url().endsWith('/downloads/compression-preview') && request.postDataJSON().convertTo === 'jpeg');
    await page.getByRole('option', {name: 'JPEG', exact: true}).click();
    await jpegStarted;
    await formatPicker.click();
    await page.getByRole('option', {name: 'WebP (recommended)', exact: true}).click();
    await page.getByText('Sample measurement temporarily unavailable.', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Retry preview'}).click();
    await linkPreview.getByLabel('Original 64 B, output 50 B').waitFor();
    await linkPreview.getByText('21.9% smaller', {exact: true}).waitFor();
    await linkPreview.getByText('.webp', {exact: true}).waitFor();
    releaseJpeg();
    assert.equal(await linkPreview.getByLabel('Original 64 B, output 7 B').count(), 0);
    await downloadOne.click();
    await page.getByText('1 file added to the download queue.', {exact: true}).waitFor();
    assert.deepEqual(await page.evaluate(() => window.folderRequests), ['', '', folder, folder]);
  } finally {
    releaseJpeg();
    await page.close();
  }
}

async function checkMultipleAttachments(browser, width, theme) {
  const page = await browser.newPage({viewport: {width, height: 950}});
  const labels = ['Case ID', 'Name', 'Attachment 1', 'Attachment 2', 'Attachment 3', 'Other'];
  const sheets = [{name: 'batch', headers: labels.map((label, index) => ({label, index})),
    mapping: {caseId: 0, name: 1, url: null}, attachmentColumns: [2, 3, 4]}];
  const source = {id: 'multiple', name: 'batch.csv', fingerprint: 'a'.repeat(64), sheets};
  const emptyQueue = {revision: '1', items: [], batches: [], concurrency: 3, optimizationConcurrency: 5, paused: false,
    page: 0, filter: 'all', matched: 0, counts: {}, transfers: 0, speed: 0, canContinue: false,
    sizes: {downloadedBytes: 0, completedOriginalBytes: 0, finalBytes: 0}};
  const restoredWorkspace = width !== 900;
  const savedBatch = {id: 'restored', source: 'earlier.csv', ...(restoredWorkspace && {sourceOrigin: 'workspace'}), sourceFingerprint: source.fingerprint, sheet: 'batch',
    createdAt: null, total: 2, completed: 0, failed: 0, cancelled: 0, remaining: 2, downloadedBytes: 0, resumable: 2};
  const savedSource = {...source, id: restoredWorkspace ? 'workspace:current:earlier' : 'earlier-upload', name: savedBatch.source,
    ...(restoredWorkspace && {origin: 'workspace'})};
  const pausedUrl = 'https://files.example.test/restored.pdf?signature=synthetic%2Fvalue';
  const pausedRows = [
    {...completed, id: 'old-source', filename: 'Dataset attachment.pdf', status: 'paused', batchId: savedBatch.id,
      pausedSource: {kind: restoredWorkspace ? 'workspace' : 'spreadsheet', name: savedBatch.source, sheet: savedBatch.sheet}},
    {...completed, id: 'old-spreadsheet', filename: 'Spreadsheet attachment.pdf', status: 'paused', batchId: 'uploaded',
      pausedSource: {kind: 'spreadsheet', name: 'Cases.xlsx', sheet: 'Cases'}},
    {...completed, id: 'old-pasted', filename: 'Pasted attachment.pdf', status: 'paused', batchId: 'pasted', pausedSource: {kind: 'links', url: pausedUrl}},
    {...completed, id: 'old-legacy', filename: 'Legacy attachment.pdf', status: 'paused', batchId: 'legacy'},
  ];
  let resumed = false;
  const url = 'https://files.example.test/shared.pdf';
  let submittedRows;
  let releaseQueue, releaseInspect;
  const openingQueue = new Promise(resolve => {releaseQueue = resolve;});
  const inspecting = new Promise(resolve => {releaseInspect = resolve;});
  try {
    await page.addInitScript(({saveFolder, selectedTheme}) => {
      localStorage.setItem('app-theme', selectedTheme);
      localStorage.setItem('legal-platform-theme', selectedTheme);
      window.pywebview = {api: {choose_legal_download_folder: async () => saveFolder}};
      Object.defineProperty(navigator, 'clipboard', {value: {writeText: async text => {window.copiedPausedUrl = text;}}});
    }, {saveFolder: folder, selectedTheme: theme});
    await page.route('**/api/**', async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      let data = {ready: false, loading: false, warnings: [], availability: {}, sheets: []};
      if (path.endsWith('/export-recovery')) data = [];
      if (path.endsWith('/downloads/sources')) data = {sources: []};
      if (path.includes('/downloads/sources/')) data = width === 360 ? {...savedSource, fingerprint: 'b'.repeat(64)} : savedSource;
      if (path.endsWith('/batches/restored/settings')) data = {source: savedBatch.source, sheet: savedBatch.sheet,
        sourceId: savedSource.id, sourceFingerprint: savedSource.fingerprint, folder: recoveredFolder,
        compress: false, compressionMode: 'lossless', keepOriginal: true, convertTo: 'webp', allowLargeFiles: true,
        setup: {sourceId: savedSource.id, mapping: sheets[0].mapping, manual: true,
          pattern: {parts: [{kind: 'text', text: 'Saved filename'}], separator: '_'}, groupBy: 5,
          attachments: {columns: [{column: 3, label: 'Saved field'}], includeField: true}}};
      if (path.endsWith('/downloads/compression-preview')) data = {originalBytes: 64, savedBytes: 50, status: 'optimized', message: ''};
      if (path.endsWith('/downloads/inspect')) {
        await inspecting;
        data = source;
      }
      if (path.endsWith('/downloads/preview')) {
        const form = await new Request('http://localhost', {method: 'POST', headers: request.headers(), body: request.postDataBuffer()}).formData();
        const settings = JSON.parse(form.get('attachmentSelection'));
        const pattern = JSON.parse(form.get('filenamePattern'));
        const baseName = pattern.parts.map(part => part.kind === 'column' ? ['8829', 'Mohammed'][part.column] :
          part.kind === 'field' ? {caseId: '8829', name: 'Mohammed'}[part.field] : part.text).filter(Boolean);
        const files = (row, columns, alreadyDownloaded = false) => settings.columns.filter(({column}) => columns.includes(column)).map(({column, label}) => {
          const parts = settings.includeField ? [...baseName, label || labels[column]] : baseName;
          const filenameStem = parts.join(pattern.separator);
          const error = row === 3 && column === 2 ? 'Invalid attachment URL' : '';
          const isArchive = row === 3 && column === 4;
          const extension = isArchive ? '.zip' : '.pdf';
          const attachmentUrl = isArchive ? 'https://files.example.test/package.zip' : url;
          return {row, caseId: '8829', name: 'Mohammed', url: attachmentUrl, attachmentColumn: column, attachmentField: labels[column],
            fieldScoped: settings.columns.length > 1 || settings.includeField, error, extension, alreadyDownloaded,
          groupFolder: form.has('groupColumns') ? 'Protection' : undefined,
            filenameStem, filename: filenameStem && !error ? filenameStem + extension : ''};
        });
        data = {rows: [...files(2, [2, 3, 4]), ...files(3, [2, 4], true),
          ...[4, 5, 6, 7].flatMap(row => files(row, [2], true))]};
      }
      if (path.endsWith('/downloads')) {
        if (request.method() === 'GET') await openingQueue;
        const filter = new URL(request.url()).searchParams.get('status') || 'all';
        data = resumed ? {...emptyQueue, filter} : {...emptyQueue, filter, batches: restoredWorkspace ? [savedBatch] : [], restorableBatch: savedBatch,
          items: pausedRows, matched: pausedRows.length, counts: {all: pausedRows.length, paused: pausedRows.length}, canContinue: true};
        if (request.method() === 'POST') {
          const submission = request.postDataJSON();
          assert.equal(submission.compress, true);
          assert.equal(submission.compressionMode, 'smaller');
          submittedRows = submission.rows;
          data = {...emptyQueue, submittedBatchId: 'new-batch'};
        }
      }
      if (path.endsWith('/downloads/actions')) {
        assert.equal(request.postDataJSON().action, restoredWorkspace ? 'resumeBatch' : 'continueAll');
        if (restoredWorkspace) assert.equal(request.postDataJSON().batchId, 'restored');
        resumed = true;
        data = {...emptyQueue, revision: '2'};
      }
      await route.fulfill({json: data});
    });
    const base = process.env.APP_TEST_URL || 'http://127.0.0.1:5198';
    await page.goto(base + '/?appTheme=' + theme + '#/legal/downloads');
    const queueLoading = page.getByText('Loading download queue\u2026', {exact: true});
    await queueLoading.waitFor();
    const downloadsNav = page.getByRole('navigation', {name: 'File tools'}).getByRole('button', {name: 'Download Attachments'});
    assert.equal(await downloadsNav.getAttribute('aria-current'), 'page');
    await page.getByLabel('Import download spreadsheet').setInputFiles({name: 'batch.csv', mimeType: 'text/csv', buffer: Buffer.from(csv)});
    await page.getByText('Reading spreadsheet\u2026', {exact: true}).waitFor();
    assert.equal(await page.getByRole('button', {name: 'Download files', exact: true}).count(), 0);
    assert.equal(await queueLoading.count(), 0);
    releaseInspect();
    const panel = page.getByRole('group', {name: 'Attachment columns'});
    const include = index => panel.getByRole('checkbox', {name: 'Include Attachment ' + index + ', column ' + (index + 2)});
    const preview = page.getByLabel('Spreadsheet preview');
    const suffix = panel.getByRole('checkbox', {name: 'Include attachment field in filename'});
    const filePreview = page.getByRole('region', {name: 'File preview'});
    const examples = page.getByRole('status', {name: 'Filename preview'});
    const exampleItem = label => examples.getByRole('listitem').filter({hasText: label});
    const firstRecord = preview.locator('tbody tr').first();
    await firstRecord.getByText('8829 - Mohammed - Attachment 3.pdf', {exact: true}).waitFor();
    await queueLoading.waitFor();
    releaseQueue();
    await queueLoading.waitFor({state: 'hidden'});
    const banner = page.locator('.ld-resume-batch');
    const queue = page.getByRole('region', {name: 'Download queue'});
    const pausedTab = queue.getByRole('button', {name: 'Paused 4', exact: true});
    if (restoredWorkspace) {
      await banner.getByText(savedBatch.source, {exact: true}).waitFor();
      await banner.getByText(savedBatch.sheet, {exact: true}).waitFor();
      assert.match(await banner.locator('p').textContent(), /^Data source/);
      await banner.getByRole('button', {name: 'View paused downloads', exact: true}).click();
    } else await pausedTab.click();
    assert.equal(await pausedTab.getAttribute('aria-pressed'), 'true');
    const table = queue.getByRole('table');
    await table.getByText(`${restoredWorkspace ? 'Data source' : 'Source'} earlier.csv · Sheet batch`, {exact: true}).waitFor();
    await table.getByText('Source Cases.xlsx · Sheet Cases', {exact: true}).waitFor();
    await table.getByText('Source unavailable', {exact: true}).waitFor();
    await table.getByRole('button', {name: 'Copy URL for Pasted attachment.pdf', exact: true}).click();
    assert.equal(await page.evaluate(() => window.copiedPausedUrl), pausedUrl);
    const resume = page.getByRole('button', {name: 'Resume downloads', exact: true});
    assert.equal(resumed, false);
    if (restoredWorkspace) await resume.click();
    else await queue.getByRole('button', {name: 'Continue queue', exact: true}).click();
    await resume.waitFor({state: 'hidden'});
    await page.getByRole('button', {name: 'Restore saved settings', exact: true}).waitFor();
    assert.equal(resumed, true);
    assert.equal(await examples.getByRole('listitem').count(), 3);
    await assertFilenameSetupLayout(page);
    assert.ok(await panel.locator('ul').evaluate(list => {
      const inputs = [...list.querySelectorAll('input[type=text]')].map(input => input.getBoundingClientRect());
      return inputs.every((input, index) => index === 0 || Math.abs(inputs[index - 1].width - input.width) < 2);
    }));
    assert.deepEqual(await preview.locator('.ld-attachment-heading').allTextContents(), ['Attachment 1', 'Attachment 2', 'Attachment 3']);
    assert.equal(await preview.locator('tbody tr').count(), 5);
    assert.equal(await firstRecord.getByRole('checkbox').count(), 4);
    const selectRecord = firstRecord.getByRole('checkbox', {name: 'Select all files for row 2'});
    assert.equal(await firstRecord.getByRole('rowheader').getByRole('checkbox').count(), 1);
    await selectRecord.uncheck();
    assert.equal(await firstRecord.locator('td input:checked').count(), 0);
    await selectRecord.check();
    assert.equal(await firstRecord.locator('td input:checked').count(), 3);
    assert.equal(await firstRecord.getByRole('button', {name: /^Preview attachment for row 2/}).count(), 3);
    assert.equal(await preview.getByRole('button', {name: 'Preview attachment for row 3 (Attachment 2, column 4)', exact: true}).count(), 0);
    const stacked = await firstRecord.evaluate(record => getComputedStyle(record).display === 'grid');
    assert.ok(await firstRecord.evaluate((record, stacked) => {
      const cells = [...record.querySelectorAll('td')];
      const bounds = cells.map(cell => cell.getBoundingClientRect());
      const rowHeading = record.querySelector('th').getBoundingClientRect();
      return !stacked ? bounds[0].top === bounds[2].top && bounds[0].left < bounds[2].left && rowHeading.width >= 110 && rowHeading.right <= bounds[0].left + 1
        : bounds[0].left === bounds[2].left && bounds[0].top < bounds[2].top &&
          cells.every(cell => getComputedStyle(cell.querySelector('.ld-stacked-field')).display !== 'none') &&
          record.closest('.ld-grouped-preview-wrap').scrollWidth <= record.closest('.ld-grouped-preview-wrap').clientWidth + 1;
    }, stacked));
    const nextPage = filePreview.getByRole('button', {name: 'Next page'});
    await nextPage.click();
    await preview.getByRole('rowheader').getByText('Row 7', {exact: true}).waitFor();
    await filePreview.getByRole('button', {name: 'Previous page'}).click();
    const archiveButton = preview.getByRole('button', {name: 'Preview attachment for row 3 (Attachment 3, column 5)'});
    await archiveButton.click();
    const archiveDialog = page.getByRole('dialog', {name: /Preview .*\.zip/});
    await archiveDialog.getByText('ZIP archive', {exact: true}).waitFor();
    assert.equal(await archiveDialog.getByRole('img').count(), 0);
    await page.keyboard.press('Escape');
    await archiveDialog.waitFor({state: 'hidden'});
    const thirdRowThirdFile = preview.getByRole('checkbox', {name: 'Select all files for row 3'});
    assert.equal(await preview.locator('tbody tr').nth(1).getByRole('checkbox').count(), 1);
    await thirdRowThirdFile.check();
    await exampleItem('Attachment 3').getByText('Row 3', {exact: true}).waitFor();
    await exampleItem('Attachment 2').getByText('Row 2', {exact: true}).waitFor();
    assert.equal(await preview.locator('tbody tr').nth(1).getByText('No attachment', {exact: true}).count(), 1);
    assert.equal(await preview.getByText('Invalid attachment URL', {exact: true}).count(), 1);
    await thirdRowThirdFile.uncheck();
    const skipped = filePreview.getByRole('button', {name: /^Skipped \d/});
    await skipped.click();
    await preview.getByText('Hidden by filters', {exact: true}).waitFor();
    assert.equal(await examples.getByText('No filename available', {exact: true}).count(), 3);
    await skipped.click();
    for (const index of [1, 2, 3]) assert.equal(await include(index).isChecked(), true);
    await include(2).uncheck();
    await include(3).uncheck();
    await firstRecord.getByText('8829 - Mohammed.pdf', {exact: true}).waitFor();
    assert.equal(await suffix.isChecked(), false);
    await include(2).check();
    await include(3).check();
    const alias = panel.getByRole('textbox', {name: 'Name in filename for Attachment 2, column 4'});
    assert.equal(await alias.inputValue(), 'Attachment 2');
    await alias.press('End');
    await page.keyboard.insertText(' X');
    await exampleItem('Attachment 2 X').getByText('8829 - Mohammed - Attachment 2 X.pdf', {exact: true}).waitFor();
    await alias.fill('');
    await alias.press('Tab');
    assert.equal(await alias.inputValue(), 'Attachment 2');

    const displayedFields = stacked ? firstRecord : preview.locator('thead');
    await alias.fill('Attachment 1');
    await displayedFields.getByText('Attachment 1 \u00b7 Column 4', {exact: true}).waitFor();
    const longLabel = 'DocumentReference'.repeat(5);
    await alias.fill(longLabel);
    await exampleItem(longLabel).getByText('8829 - Mohammed - ' + longLabel + '.pdf', {exact: true}).waitFor();
    await assertFilenameSetupLayout(page);
    await alias.fill('ID Card');
    await displayedFields.getByText('ID Card', {exact: true}).waitFor();
    await preview.getByText('8829 - Mohammed - ID Card.pdf', {exact: true}).waitFor();
    const groupControl = page.getByRole('button', {name: 'Add level', exact: true});
    await groupControl.click();
    await page.getByRole('option', {name: 'Other', exact: true}).click();
    await exampleItem('ID Card').getByText('Protection\\8829 - Mohammed - ID Card.pdf', {exact: true}).waitFor();

    const rowOne = preview.getByRole('checkbox', {name: 'Select spreadsheet row 2 (Attachment 1, column 3)'});
    const rowTwo = preview.getByRole('checkbox', {name: 'Select spreadsheet row 2 (ID Card, column 4)'});
    await rowOne.uncheck();
    assert.equal(await rowTwo.isChecked(), true);
    await rowOne.check();

    await page.getByRole('group', {name: 'Filename mode'}).getByRole('button', {name: /^Manual/}).click();
    const inputOne = preview.getByRole('textbox', {name: 'Filename for spreadsheet row 2 (Attachment 1, column 3)'});
    const inputTwo = preview.getByRole('textbox', {name: 'Filename for spreadsheet row 2 (ID Card, column 4)'});
    await page.waitForFunction(() => [...document.querySelectorAll('.ld-preview-name input')].some(input => input.value === 'ID Card'));
    await inputOne.fill('First file only');
    assert.equal(await inputTwo.inputValue(), 'ID Card');
    await alias.fill('Identity');
    await page.waitForFunction(() => [...document.querySelectorAll('.ld-preview-name input')].some(input => input.value === 'Identity'));
    assert.equal(await inputOne.inputValue(), 'First file only');
    await preview.getByRole('button', {name: 'Reset filename for spreadsheet row 2 (Attachment 1, column 3) to pattern'}).click();
    assert.equal(await inputOne.inputValue(), 'Attachment 1');
    await page.getByRole('button', {name: 'Download 3 files', exact: true}).click();
    await page.getByText('3 files added to the download queue.', {exact: true}).waitFor();
    assert.deepEqual(submittedRows.map(row => [row.row, row.attachmentColumn, row.filenameStem, row.attachmentLabel, row.groupFolder]), [
      [2, 2, 'Attachment 1', 'Attachment 1', 'Protection'], [2, 3, 'Identity', 'Identity', 'Protection'], [2, 4, 'Attachment 3', 'Attachment 3', 'Protection'],
    ]);
    await page.getByRole('button', {name: 'Restore saved settings', exact: true}).click();
    if (width === 360) {
      await page.getByText('Saved settings restored. The original source (earlier.csv) is unavailable or has changed.', {exact: true}).waitFor();
    } else {
      await page.getByText('Saved settings restored.', {exact: true}).waitFor();
      const restoredPicker = restoredWorkspace ? 'Import from data source' : 'Choose imported spreadsheet';
      await page.getByRole('button', {name: restoredPicker, exact: true}).getByText(savedSource.name, {exact: true}).waitFor();
      await page.getByRole('button', {name: 'Top-level folder, Other', exact: true}).waitFor();
      assert.equal(await preview.getByLabel('Filename for spreadsheet row 2', {exact: true}).inputValue(), 'Saved filename_Saved field');
    }
    assert.equal(await page.getByRole('checkbox', {name: 'Allow attachments over 50 MB'}).isChecked(), true);
  } finally {
    releaseInspect();
    releaseQueue();
    await page.close();
  }
}

async function checkAutomaticQueueLoading(browser) {
  const page = await browser.newPage({viewport: {width: 1440, height: 900}});
  let release;
  let requests = 0;
  const openingQueue = new Promise(resolve => {release = resolve;});
  try {
    await page.route('**/api/**', async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path.endsWith('/downloads')) {
        assert.equal(request.method(), 'GET');
        requests += 1;
        await openingQueue;
        await route.fulfill({json: {revision: 'automatic', items: [], batches: [], concurrency: 3, optimizationConcurrency: 5, paused: false,
          page: 0, filter: 'all', matched: 0, counts: {}, transfers: 0, speed: 0, canContinue: false,
          sizes: {downloadedBytes: 0, completedOriginalBytes: 0, finalBytes: 0}}});
      } else if (path.endsWith('/export-recovery')) await route.fulfill({json: []});
      else await route.fulfill({json: {ready: false, loading: false, warnings: [], availability: {}, sheets: []}});
    });
    const base = process.env.APP_TEST_URL || 'http://127.0.0.1:5198';
    await page.goto(`${base}/#/legal/overview`);
    await page.getByRole('heading', {name: 'Import Legal Platform data'}).waitFor();
    assert.equal(await page.locator('.legal-shell .sidebar nav button').filter({hasText: 'Download Attachments'}).count(), 0);
    assert.equal(requests, 0);
    await page.goto(base + '/#/');
    await page.getByRole('link', {name: /Download & Compress Files/}).click();
    const loading = page.getByText('Loading download queue\u2026', {exact: true});
    await loading.waitFor();
    release();
    await loading.waitFor({state: 'hidden'});
    assert.equal(requests, 1);
    assert.equal(new URL(page.url()).hash, '#/files/downloads');
  } finally {
    release();
    await page.close();
  }
}

async function checkLiveQueueEvents(browser) {
  const page = await browser.newPage({viewport: {width: 1440, height: 900}});
  let queueReads = 0;
  try {
    await page.addInitScript(() => {
      const fetchPage = window.fetch.bind(window);
      window.fetch = (url, options) => {
        if (typeof url !== 'string' || !url.includes('/downloads/events?')) return fetchPage(url, options);
        return Promise.resolve(new Response(new ReadableStream({start(controller) {
          window.pushQueueEvent = data => controller.enqueue(new TextEncoder().encode(JSON.stringify(data) + '\n'));
          options?.signal?.addEventListener('abort', () => controller.close(), {once: true});
        }}), {headers: {'Content-Type': 'application/x-ndjson'}}));
      };
    });
    const queueSnapshot = {revision: 'live:1', page: 0, filter: 'all', matched: 2, counts: {all: 2, completed: 1, active: 1},
      sizes: {downloadedBytes: 64, completedOriginalBytes: 64, finalBytes: 32}, items: [completed],
      paused: false, concurrency: 10, optimizationConcurrency: 10, speed: 0, transfers: 0, canContinue: false, batches: []};
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/downloads')) {
        queueReads += 1;
        return route.fulfill({json: queueSnapshot});
      }
      if (path.endsWith('/downloads/sources')) return route.fulfill({json: {sources: []}});
      if (path.endsWith('/export-recovery')) return route.fulfill({json: []});
      return route.fulfill({json: {ready: false, loading: false, warnings: [], availability: {}, sheets: []}});
    });
    const base = process.env.APP_TEST_URL || 'http://127.0.0.1:5198';
    await page.goto(`${base}/#/legal/downloads`);
    const queue = page.getByRole('region', {name: 'Download queue'});
    const progress = queue.getByRole('region', {name: 'Current queue progress'});
    await progress.getByText('50%', {exact: true}).waitFor();
    assert.equal(await queue.getByText('Includes partial downloads', {exact: true}).count(), 0);
    await page.waitForFunction(() => Boolean(window.pushQueueEvent));
    const initialReads = queueReads;
    await page.evaluate(data => window.pushQueueEvent(data), {...queueSnapshot, revision: 'live:2', counts: {all: 2, completed: 2}});
    await progress.getByText('100%', {exact: true}).waitFor();
    await page.waitForTimeout(1400);
    assert.equal(queueReads, initialReads);
  } finally {
    await page.close();
  }
}

async function checkQueueSessionActions(browser) {
  const page = await browser.newPage({viewport: {width: 1440, height: 900}});
  const savedPdf = {...completed, id: 'protected', filename: 'Protected attachment.pdf', received: 64, unlockedFilename: 'Protected attachment (unlocked).pdf', encryptionStatus: 'unlocked',
    compression: {status: 'optimized', savedBytes: 32, originalFilename: '', message: ''}};
  const paused = {...savedPdf, id: 'resumable', status: 'paused', filename: 'Paused attachment.pdf', received: 32, unlockedFilename: undefined, encryptionStatus: 'password_required'};
  let rows = [savedPdf, paused];
  let globalPause = true;
  let recoverable = true;
  const savedLink = 'https://files.example.test/recovered.pdf';
  const actions = [];
  try {
    await page.addInitScript(() => {window.pywebview = {api: {open_legal_download: async (...args) => {window.openedEncryptedFile = args;}}};});
    await page.route('**/api/**', async route => {
      const request = route.request();
      const {pathname, searchParams} = new URL(request.url());
      if (pathname.endsWith('/batches/current/settings')) return route.fulfill({json: {source: 'Pasted URLs', sheet: '', sourceId: null,
        sourceFingerprint: '', setup: null, folder, compress: false, compressionMode: 'lossless', keepOriginal: true, convertTo: 'webp', allowLargeFiles: true,
        pasteSetup: {grouping: 'custom', subfolder: 'Saved folder', naming: 'sequence', prefix: 'Case', skipDuplicates: false},
        links: [{url: savedLink, stem: 'Saved attachment'}]}});
      if (pathname.endsWith('/downloads/pasted-links')) return route.fulfill({json: {rows: [{row: 1, caseId: '', name: '', url: savedLink,
        filename: 'recovered.pdf', filenameStem: 'recovered', extension: '.pdf', error: ''}]}});
      if (pathname.endsWith('/downloads') || pathname.endsWith('/downloads/actions')) {
        if (request.method() === 'POST') {
          const action = request.postDataJSON();
          actions.push(action.action);
          if (action.action === 'resumeBatch') {
            assert.equal(action.batchId, 'current');
            globalPause = recoverable = false;
          } else if (action.action === 'continueAll') {
            rows = [savedPdf, {...paused, status: 'completed'}];
          } else if (action.action === 'newSession') {
            rows = [];
          } else assert.fail(`Unexpected action ${action.action}`);
        }
        const filter = searchParams.get('status') || 'all';
        const items = rows.filter(row => filter === 'all' || row.status === filter);
        const counts = {all: rows.length, completed: rows.filter(row => row.status === 'completed').length,
          paused: rows.filter(row => row.status === 'paused').length};
        const sizes = {downloadedBytes: rows.reduce((sum, row) => sum + row.received, 0),
          completedOriginalBytes: rows.reduce((sum, row) => sum + (row.status === 'completed' ? row.received : 0), 0), finalBytes: counts.completed * 32};
        return route.fulfill({json: {revision: String(actions.length), page: 0, filter, matched: items.length, counts, sizes, items,
          paused: globalPause, concurrency: 10, optimizationConcurrency: 10, speed: 0, transfers: 0, canContinue: counts.paused > 0,
          batches: recoverable ? [{id: 'current', source: 'Pasted URLs', sheet: '', resumable: 1}] : []}});
      }
      if (pathname.endsWith('/downloads/sources')) return route.fulfill({json: {sources: []}});
      if (pathname.endsWith('/export-recovery')) return route.fulfill({json: []});
      return route.fulfill({json: {ready: false, loading: false, warnings: [], availability: {}, sheets: []}});
    });
    const base = process.env.APP_TEST_URL || 'http://127.0.0.1:5198';
    await page.goto(`${base}/#/legal/downloads`);
    const queue = page.getByRole('region', {name: 'Download queue'});
    await queue.getByText('Queue paused', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'View paused downloads', exact: true}).click();
    await queue.getByText('Paused attachment.pdf', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Resume downloads', exact: true}).click();
    await page.getByText('Saved settings restored.', {exact: true}).waitFor();
    assert.equal(await page.getByLabel('Attachment URLs').inputValue(), savedLink);
    assert.equal(await page.getByRole('textbox', {name: 'Filename for link 1', exact: true}).inputValue(), 'Saved attachment');
    await page.getByLabel('Folder Saved folder').waitFor();
    await page.getByText('More settings', {exact: true}).click();
    assert.equal(await page.getByRole('textbox', {name: 'Filename prefix'}).inputValue(), 'Case');
    assert.equal(await page.getByRole('checkbox', {name: /Skip duplicate links/}).isChecked(), false);
    assert.equal(await page.getByRole('checkbox', {name: 'Allow attachments over 50 MB'}).isChecked(), true);
    await queue.getByText('Queue paused', {exact: true}).waitFor({state: 'hidden'});
    assert.equal(await queue.getByRole('button', {name: 'All 2', exact: true}).getAttribute('aria-pressed'), 'true');
    await queue.getByRole('button', {name: 'Paused 1', exact: true}).click();
    await queue.getByRole('button', {name: 'Continue queue', exact: true}).click();
    await queue.getByText('2 of 2 files completed', {exact: true}).waitFor();
    await queue.getByRole('region', {name: 'Final size'}).getByText('64 B', {exact: true}).waitFor();
    await queue.getByText('Encrypted file unlocked', {exact: true}).waitFor();
    await queue.getByText('Encrypted · Password required', {exact: true}).waitFor();
    assert.equal(await queue.getByRole('button', {name: 'Open or unlock', exact: true}).count(), 0);
    await queue.getByRole('button', {name: 'Open file', exact: true}).first().click();
    assert.deepEqual(await page.evaluate(() => window.openedEncryptedFile), ['protected', false]);
    await page.getByRole('button', {name: 'Start new session', exact: true}).click();
    const confirm = page.getByRole('alertdialog', {name: 'Start a new download session?'});
    await confirm.getByRole('button', {name: 'Cancel', exact: true}).click();
    assert.deepEqual(actions, ['resumeBatch', 'continueAll']);
    await page.getByRole('button', {name: 'Start new session', exact: true}).click();
    await confirm.getByRole('button', {name: 'Start new session', exact: true}).click();
    await queue.getByText('No downloads in the queue.', {exact: true}).waitFor();
    assert.deepEqual(actions, ['resumeBatch', 'continueAll', 'newSession']);
  } finally {
    await page.close();
  }
}

async function checkQueuePaging(browser) {
  const page = await browser.newPage({viewport: {width: 390, height: 900}, reducedMotion: 'reduce'});
  let speed = 0;
  let expanded = false;
  let queueLength = 25;
  let cancelled = [];
  const items = Array.from({length: 25}, (_, index) => ({...completed, id: String(index + 1), row: index + 1,
    filename: `Attachment ${index + 1}.pdf`, received: 8, status: index === 0 ? 'downloading' : 'queued'}));
  try {
    await page.route('**/api/**', async route => {
      const request = route.request();
      const {pathname, searchParams} = new URL(request.url());
      if (pathname.endsWith('/downloads') || pathname.endsWith('/downloads/actions')) {
        if (request.method() === 'POST') cancelled = request.postDataJSON().ids;
        const pageNumber = Math.min(Number(searchParams.get('page')), Math.ceil(queueLength / 20) - 1);
        const filter = searchParams.get('status');
        const visible = items.slice(0, queueLength).map(item => cancelled.includes(item.id) ? {...item, status: 'cancelled', received: 0}
          : expanded && item.id === '25' ? {...item, status: 'completed', total: 8, compression: {status: 'converted', savedBytes: 12}} : item);
        const transfers = cancelled.length ? 0 : 1;
        await route.fulfill({json: {revision: `${speed}:${pageNumber}:${cancelled.length}:${expanded}:${queueLength}`, filter, page: pageNumber, matched: queueLength,
          counts: {all: queueLength, active: visible.filter(item => item.status === 'queued' || item.status === 'downloading').length,
            cancelled: visible.filter(item => item.status === 'cancelled').length, completed: visible.filter(item => item.status === 'completed').length},
          sizes: {downloadedBytes: visible.reduce((sum, item) => sum + item.received, 0), completedOriginalBytes: expanded ? 8 : 0, finalBytes: expanded ? 12 : 0},
          items: visible.slice(pageNumber * 20, (pageNumber + 1) * 20),
          batches: [], paused: false, concurrency: 3, optimizationConcurrency: 5, canContinue: false, speed, transfers}});
      } else if (pathname.endsWith('/downloads/sources')) await route.fulfill({json: {sources: []}});
      else if (pathname.endsWith('/export-recovery')) await route.fulfill({json: []});
      else await route.fulfill({json: {ready: false, loading: false, warnings: [], availability: {}, sheets: []}});
    });
    const base = process.env.APP_TEST_URL || 'http://127.0.0.1:5198';
    await page.goto(`${base}/#/legal/downloads`);
    const queue = page.getByRole('region', {name: 'Download queue'});
    const speedCard = queue.getByRole('region', {name: 'Download speed'});
    await speedCard.getByText('Waiting for data').waitFor();
    const needle = speedCard.locator('.ld-speed-needle');
    const idleNeedle = await needle.getAttribute('transform');
    const downloadedSize = queue.getByRole('region', {name: 'Downloaded size', exact: true});
    await downloadedSize.getByText('200 B', {exact: true}).waitFor();
    const finalSize = queue.getByRole('region', {name: 'Final size', exact: true});
    await finalSize.getByText('No completed files yet', {exact: true}).waitFor();
    assert.ok(await finalSize.evaluate(card => card.getBoundingClientRect().top > card.previousElementSibling.getBoundingClientRect().top));
    assert.equal(await queue.getByRole('region', {name: 'Current queue progress'}).count(), 0);
    speed = 2 * 1024 ** 2;
    await speedCard.locator('strong').filter({hasText: '2.0 MB/s'}).waitFor();
    const slowerNeedle = await needle.getAttribute('transform');
    assert.notEqual(slowerNeedle, idleNeedle);
    await speedCard.getByText('1 active download', {exact: true}).waitFor();
    await speedCard.getByText('Last 30 seconds', {exact: true}).waitFor();
    const chart = speedCard.locator('.ld-speed-plot');
    const trace = chart.locator('svg g');
    await chart.locator('polyline').waitFor();
    assert.equal(await trace.evaluate(element => element.getAnimations().length), 0);
    assert.ok(await chart.evaluate(element => element.getBoundingClientRect().top >= element.closest('.ld-speed-card').querySelector('.ld-speed-text').getBoundingClientRect().bottom));
    await page.emulateMedia({reducedMotion: 'no-preference'});
    speed = 4 * 1024 ** 2;
    await page.waitForFunction(() => Boolean(document.querySelector('.ld-speed-plot svg g')?.getAnimations().length));
    await speedCard.locator('strong').filter({hasText: '4.0 MB/s'}).waitFor();
    assert.notEqual(await needle.getAttribute('transform'), slowerNeedle);
    speed = 0;
    await speedCard.getByText('Waiting for data').waitFor();
    assert.equal(await needle.getAttribute('transform'), idleNeedle);
    assert.equal(await chart.locator('.ld-speed-endpoint').count(), 0);
    assert.equal(await trace.evaluate(element => element.getAnimations().length), 0);
    await queue.getByRole('checkbox', {name: 'Select Attachment 1.pdf', exact: true}).check();
    assert.equal(await queue.getByLabel('Download queue results').locator('tbody tr').count(), 20);
    assert.ok(await queue.locator('.ld-queue-pager').evaluate(pager => pager.getBoundingClientRect().bottom <= pager.nextElementSibling.getBoundingClientRect().top));
    await queue.getByRole('button', {name: 'Next page'}).click();
    await queue.getByText('Page 2 of 2', {exact: true}).waitFor();
    await queue.getByRole('checkbox', {name: 'Select Attachment 21.pdf', exact: true}).check();
    await downloadedSize.getByText('200 B', {exact: true}).waitFor();
    expanded = true;
    await page.setViewportSize({width: 1440, height: 950});
    await finalSize.getByText('4 B increase · 50% larger', {exact: true}).waitFor();
    assert.ok(await queue.locator('.ld-current-indicators').evaluate(grid => {
      const cards = [...grid.children].map(card => card.getBoundingClientRect());
      return cards.length === 4 && cards.every(card => card.top === cards[0].top && card.width > 0);
    }));
    await page.setViewportSize({width: 1080, height: 950});
    assert.ok(await queue.locator('.ld-current-indicators').evaluate(grid => {
      const [progress, downloaded, final, speed] = [...grid.children].map(card => card.getBoundingClientRect());
      return progress.top === downloaded.top && final.top === speed.top && final.top > progress.top;
    }));
    await queue.getByRole('button', {name: 'Cancel selected (2)', exact: true}).click();
    await speedCard.waitFor({state: 'hidden'});
    assert.deepEqual(cancelled, ['1', '21']);
    queueLength = 20;
    await queue.getByText('Attachment 1.pdf', {exact: true}).waitFor();
    queueLength = 25;
    await queue.getByText('Page 1 of 2', {exact: true}).waitFor();
  } finally {
    await page.close();
  }
}

(async () => {
  const browser = await chromium.launch({headless: true, executablePath: process.env.EDGE_PATH || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
  try {
    await checkAutomaticQueueLoading(browser);
    await checkLiveQueueEvents(browser);
    await checkQueueSessionActions(browser);
    await checkQueuePaging(browser);
    await checkMultipleAttachments(browser, 1440, 'glass-light');
    await checkMultipleAttachments(browser, 900, 'glass-dark');
    await checkMultipleAttachments(browser, 360, 'glass-dark');
    await checkPage(browser, 'glass-light', 1440);
    await checkPage(browser, 'glass-dark', 428);
    await checkPage(browser, 'glass-light', 360);
    console.log('Downloads import and queue UI passed in light and dark themes.');
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
