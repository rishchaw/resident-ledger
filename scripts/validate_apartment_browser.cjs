/* Real browser acceptance; fictional accounts and one owned temporary SQLite DB. */
const {chromium}=require('../.tools/browser/node_modules/playwright');
const {spawn,spawnSync}=require('node:child_process');
const {once}=require('node:events');
const fs=require('node:fs');
const path=require('node:path');
const net=require('node:net');
const crypto=require('node:crypto');
const assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const owner='synthetic-browser-validation-only';
const runId=Date.now()+'-'+crypto.randomBytes(4).toString('hex');
const python=process.platform==='win32'?path.join(root,'.venv','Scripts','python.exe'):path.join(root,'.venv','bin','python');
const credentialsFile=path.join(root,'.tools',`browser-${runId}-tenant-accounts.json`);
const databaseFile=path.join(root,'.tools',`browser-${runId}.db`);
const documentDirectory = path.join(path.dirname(databaseFile), '.' + path.basename(databaseFile) + '.ticketpilot-documents');
const fixtureUnits = '1A,1B,2A,2B,2C,3A,3B,3C';
const narrow = {width: 390, height: 844};
let server,browser,base,accounts,prepared=false,ownsFixture=false;
const errors=[];
const secretValues=[owner];
function scrubError(error){let value=String(error?.message||error?.name||'Browser validation failed');for(const secret of secretValues){if(typeof secret==='string'&&secret.length>=3)value=value.split(secret).join('[REDACTED]')}return value}
async function captureCookies(context){const cookies=await context.cookies(base);secretValues.push(...cookies.map(c=>c.value));return cookies}
function environment(){return {...process.env,STORAGE_MODE:'sqlite',SQLITE_PATH:databaseFile,ADMIN_TOKEN:owner,METRICS_TOKEN:'synthetic-browser-metrics-only',LLM_PROVIDER:'none',AWS_EC2_METADATA_DISABLED:'true',APARTMENT_UNITS:fixtureUnits,APARTMENT_NAME:'Maple Court',APARTMENT_REFRESH_SECONDS:'0',DOCUMENT_RAG_MODEL:'',TENANT_COOKIE_SECURE:'false'}}
function prepare(){if(prepared)return;assert.equal(fs.existsSync(credentialsFile),false);assert.equal(fs.existsSync(credentialsFile+'.lock'),false);assert.equal(fs.existsSync(databaseFile),false);assert.equal(fs.existsSync(documentDirectory),false);ownsFixture=true;for(const action of ['generate','provision']){const result=spawnSync(python,['-m','ticketpilot.tenant_accounts',action,'--credentials-file',credentialsFile,'--units',fixtureUnits],{cwd:root,env:environment(),encoding:'utf8',windowsHide:true});if(result.error||result.status!==0)throw new Error('Synthetic tenant fixture '+action+' failed; no credential output was printed')}try{accounts=JSON.parse(fs.readFileSync(credentialsFile,'utf8')).accounts}catch{throw new Error('Synthetic tenant credential file could not be parsed')}secretValues.push(...accounts.map(a=>a.password));assert.equal(accounts.length,8);assert.equal(new Set(accounts.map(a=>a.username)).size,8);prepared=true}
async function start(port){prepare();server=spawn(python,['-m','uvicorn','ticketpilot.api:app','--host','127.0.0.1','--port',String(port),'--no-access-log'],{cwd:root,env:environment(),windowsHide:true,stdio:'ignore'});server.on('error',e=>errors.push(e.name));for(let i=0;i<100;i++){try{if((await fetch(base+'/health')).ok)return}catch{}await delay(150)}throw new Error('Isolated validation server did not start')}
async function stop(){if(server&&server.exitCode===null){const exited=once(server,'exit');server.kill();await exited}server=null}
async function signIn(page, account, link = '/tenant', locale = 'en') {
    await page.goto(base + link);
    await page.locator('#tenantLoginForm').waitFor({state: 'visible'});
    await page.selectOption('#loginLanguage', locale);
    await fitsScreen(page, 'Tenant login');
    // Verify the reveal control while the password field is still empty.
    await page.click('#showPassword');
    assert.equal(await page.getAttribute('#tenantPassword', 'type'), 'text');
    await page.click('#showPassword');
    assert.equal(await page.getAttribute('#tenantPassword', 'type'), 'password');
    await page.fill('#tenantUsername', account.username);
    await page.fill('#tenantPassword', account.password);
    await page.click('#tenantSignIn');
    await page.locator('#category option').nth(5).waitFor({state: 'attached'});
    await page.locator('#tenantView').waitFor({state: 'visible'});
    assert.equal(await page.locator('#tenantPassword').count(), 0);
    await captureCookies(page.context());
}
function cookieHeader(cookies){return cookies.map(c=>c.name+'='+c.value).join('; ')}
async function noBrowserCredentialStorage(page,secrets){const saved=await page.evaluate(()=>JSON.stringify({local:{...localStorage},session:{...sessionStorage}}));for(const value of secrets)assert.equal(saved.includes(value),false);const url=new URL(page.url());for(const value of secrets)assert.equal(url.search.includes(value),false)}
async function fitsScreen(page, name) {
    const width = await page.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(width <= page.viewportSize().width, name + ' should fit the viewport');
}

async function checkWorkspace(manager, panel) {
    await manager.locator('#' + panel).waitFor({state: 'visible'});
    const tools = ['queueView', 'managerNotice', 'rentTracker', 'managerDocuments', 'managerRecovery', 'managerObservability'];
    for (const tool of tools) {
        assert.equal(await manager.locator('#' + tool).isVisible(), tool === panel, 'Unexpected tool state for ' + tool);
    }
    await fitsScreen(manager, panel);
}

async function checkTenantDocuments(tenant) {
    await tenant.click('#openTenantDocuments');
    const panel = tenant.locator('#tenantDocuments');
    await panel.locator('input[type=file]').waitFor({state: 'attached'});
    assert.ok(await panel.isVisible());
    assert.equal(await panel.locator('input[type=file]').inputValue(), '');
    assert.equal(await panel.locator('textarea').count(), 0, 'Manager search must stay private');
    await fitsScreen(tenant, 'Tenant documents');
    await panel.getByRole('button', {name: 'Isara', exact: true}).click();
    assert.ok(await panel.isHidden());
}

async function checkManagerDocuments(manager) {
    await manager.click('#openManagerDocuments');
    await checkWorkspace(manager, 'managerDocuments');
    const panel = manager.locator('#managerDocuments');
    await panel.getByRole('textbox', {name: 'Question', exact: true}).waitFor();
    assert.equal(await panel.locator('#documentUnit option').count(), 8);
    assert.equal(await panel.locator('input[type=file]').inputValue(), '');
    await fitsScreen(manager, 'Manager documents');
    await panel.getByRole('button', {name: 'Search documents', exact: true}).click();
    assert.equal(await manager.evaluate(() => document.activeElement.getAttribute('aria-label')), 'Question');
    const assistant = panel.locator('.document-search');
    const list = assistant.getByRole('button', {name: 'List documents', exact: true});
    await list.click();
    await assistant.getByText(/No documents in this selection/).waitFor();
    const image = await manager.evaluate(() => {
        const canvas = document.createElement('canvas');
        canvas.width = 1250;
        canvas.height = 320;
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#fff';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.fillStyle = '#111';
        ctx.font = '52px sans-serif';
        ctx.fillText('SAMPLE LEASE AGREEMENT', 60, 100);
        ctx.fillText('Monthly rent is 12500 pesos.', 60, 200);
        return canvas.toDataURL('image/jpeg').split(',')[1];
    });
    await panel.locator('input[type=file]').setInputFiles({
        name: 'Example Lease.jpg', mimeType: 'image/jpeg', buffer: Buffer.from(image, 'base64')
    });
    await panel.getByRole('button', {name: 'Upload scan', exact: true}).click();
    await panel.getByText('Document saved and searchable.', {exact: true}).waitFor();
    await list.click();
    await assistant.getByText('Example Lease.jpg', {exact: true}).waitFor();
    await assistant.getByRole('button', {name: 'Summarize', exact: true}).click();
    const excerpt = assistant.locator('blockquote').filter({hasText: /12500|rent/i}).first();
    await excerpt.waitFor();
    await assistant.getByRole('textbox', {name: 'Question'}).fill('What is Example Lease.jpg about?');
    await assistant.getByRole('button', {name: 'Ask', exact: true}).click();
    await excerpt.waitFor();
    await fitsScreen(manager, 'Manager scan summary');
    manager.once('dialog', dialog => dialog.accept());
    await panel.getByRole('button', {name: 'Remove', exact: true}).click();
    await panel.getByText('Document removed.', {exact: true}).waitFor();
    await list.click();
    await assistant.getByText(/No documents in this selection/).waitFor();
    await manager.click('#openQueue');
    await checkWorkspace(manager, 'queueView');
    assert.equal(await panel.textContent(), '', 'Leaving the vault must clear its contents');
}

async function captureQueue(manager, unit, reference) {
    await checkWorkspace(manager, 'queueView');
    await manager.evaluate(() => window.scrollTo(0, 0));
    const bottom = await manager.locator('#concernQueue, .manager-rail').evaluateAll(
        nodes => Math.max(...nodes.map(node => node.getBoundingClientRect().bottom)));
    const desktop = manager.viewportSize();
    await manager.screenshot({
        path: path.join(root, '.tools', 'apartment-manager-desktop.png'),
        animations: 'disabled',
        clip: {x: 0, y: 0, width: desktop.width, height: Math.min(desktop.height, Math.ceil(bottom) + 20)}
    });

    await manager.setViewportSize(narrow);
    await fitsScreen(manager, 'Manager queue');
    const search = manager.locator('#queueSearch');
    const item = manager.locator('#queueList').getByText('Low water pressure in the kitchen', {exact: true});
    for (const term of ['KITCHEN', reference, 'Unit ' + unit, 'plumbing']) {
        await search.fill('no such concern');
        await item.waitFor({state: 'hidden'});
        await search.fill(term);
        await item.waitFor({state: 'visible'});
    }
    await manager.selectOption('#statusFilter', 'resolved');
    await manager.selectOption('#categoryFilter', 'billing');
    await manager.selectOption('#unitFilter', accounts[1].unit);
    await item.waitFor({state: 'hidden'});
    await manager.click('#clearFilters');
    await item.waitFor({state: 'visible'});
    assert.equal(await search.inputValue(), '');
    assert.equal(await manager.inputValue('#statusFilter'), 'active');
    assert.equal(await manager.inputValue('#unitFilter'), 'all');
    assert.equal(await manager.inputValue('#categoryFilter'), 'all');
    await manager.click('.stat[data-status="urgent"]');
    assert.equal(await manager.inputValue('#statusFilter'), 'urgent');
    assert.equal(await manager.locator('#queueList .queue-row').count(), 0);
    await manager.click('.stat[data-status="received"]');
    await item.waitFor({state: 'visible'});
    await manager.click('.stat[data-status="active"]');
    await checkManagerDocuments(manager);
    await manager.setViewportSize(desktop);
}

async function checkCloudCharts(manager) {
    // Intercept only the local manager metrics endpoint. No provider credentials or calls.
    const endpoint = base + '/api/apartments/manage/observability?*';
    const desktop = manager.viewportSize();
    const start = Date.UTC(2026, 0, 2, 0, 0) / 1000;
    const points = [[start, 4], [start + 300, 9], [start + 600, 7]];
    for (const [provider, source, requestLabel, latencyId, latencyLabel] of [
        ['aws', 'Amazon CloudWatch', 'HTTP requests', 'duration_p95', 'Lambda duration p95'],
        ['gcp', 'Google Cloud Monitoring', 'Requests', 'latency_p95', 'p95 request latency']
    ]) {
        await manager.route(endpoint, route => route.fulfill({json: {
            provider, source, start, end: start + 3600, period: 300,
            series: [
                {id: 'requests', label: requestLabel, unit: 'count', summary: 'sum', points},
                {id: latencyId, label: latencyLabel, unit: 'ms', summary: 'peak', points}
            ]
        }}), {times: 1});
        await manager.click('#openObservability');
        await checkWorkspace(manager, 'managerObservability');
        await manager.locator('#observabilitySource').getByText(source, {exact: true}).waitFor();
        assert.ok(await manager.locator('#observabilityRange').isEnabled());
        const charts = manager.locator('#observabilityMetrics');
        await charts.getByRole('heading', {name: latencyLabel, exact: true}).waitFor();
        assert.deepEqual(await charts.locator('.observability-value').allTextContents(), ['20', '9 ms']);
        assert.equal(await charts.locator('canvas:visible').count(), 2);
        await manager.setViewportSize(narrow);
        await charts.locator('summary').first().click();
        await charts.locator('tbody tr').first().waitFor();
        assert.equal(await charts.locator('tbody tr').count(), points.length);
        await fitsScreen(manager, source + ' chart and sample table');
        await manager.click('#closeObservability');
        await checkWorkspace(manager, 'queueView');
        assert.equal(await charts.textContent(), '');
        await manager.setViewportSize(desktop);
    }
}

async function captureRent(manager, unit) {
    await manager.click("#openRent");
    await checkWorkspace(manager, "rentTracker");
    assert.equal(await manager.getAttribute("#openRent", "aria-expanded"), "true");
    assert.equal(await manager.evaluate(() => document.activeElement.id), "rentHeading");
    await manager.locator("#rentUnit option").nth(7).waitFor({state: "attached"});
    await manager.selectOption("#rentUnit", unit);
    await manager.click("#newRentLease");
    const terms = manager.locator("#rentTerms");
    await terms.locator('[name="rate"]').fill("8500");
    await terms.locator('[name="start"]').fill("2025-01-15");
    await terms.locator('[name="end"]').fill("2025-03-31");
    await terms.locator('[name="firstDue"]').fill("2025-01-31");
    await terms.getByRole("button", {name: "Save contract"}).click();
    await manager.locator("#rentMessage").getByText("Contract saved.", {exact: true}).waitFor();
    const timeline = manager.locator(".rent-table tbody");
    assert.deepEqual(await timeline.locator("tr td:first-child").allTextContents(),
        ["2025-01-31", "2025-02-28", "2025-03-31"]);
    const payment = manager.locator("#rentPayment");
    for (const [due, paidOn, amount] of [
        ["2025-01-31", "2025-01-30", "8500"],
        ["2025-02-28", "2025-02-28", "4250"],
    ]) {
        await payment.locator('[name="due"]').selectOption(due);
        await payment.locator('[name="paidOn"]').fill(paidOn);
        await payment.locator('[name="amount"]').fill(amount);
        await payment.getByRole("button", {name: "Record payment"}).click();
        const recorded = timeline.locator("td:last-child").filter({hasText: paidOn});
        await recorded.waitFor();
        assert.match(await recorded.innerText(), amount === "8500" ? /8,500\.00/ : /4,250\.00/);
    }
    await timeline.getByText(/Partially paid/).waitFor();
    await manager.locator("#rentTracker").screenshot({path: path.join(root, ".tools", "apartment-rent-tracker.png")});
    const desktop = manager.viewportSize();
    await manager.setViewportSize(narrow);
    assert.ok(await manager.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    const tableScroll = manager.getByRole("region", {name: "Payment timeline"});
    assert.ok(await tableScroll.evaluate(element => element.scrollWidth > element.clientWidth));
    await manager.setViewportSize(desktop);
    await manager.click("#closeRent");
    await checkWorkspace(manager, "queueView");
    assert.equal(await manager.getAttribute("#openRent", "aria-expanded"), "false");
    assert.equal(await manager.locator("#rentDetails").textContent(), "");
}
async function recoverThroughDashboard(manager, tenant, account) {
    await manager.click('#openRecovery');
    await checkWorkspace(manager, 'managerRecovery');
    const unit = manager.locator('#recoveryUnit');
    await unit.locator('option').nth(1).waitFor({state: 'attached'});
    await unit.selectOption(account.tenant_id);
    await manager.click('#createRecoveryCode');
    await manager.waitForFunction(() => Boolean(document.querySelector('#managerRecoveryCode')?.value));
    const code = await manager.inputValue('#managerRecoveryCode');
    const password = crypto.randomBytes(32).toString('base64url');
    secretValues.push(code, password);
    await manager.click('#closeRecovery');
    await checkWorkspace(manager, 'queueView');
    assert.equal(await manager.inputValue('#managerRecoveryCode'), '');
    await tenant.click('#openRecovery');
    await tenant.fill('#tenantRecoveryCode', code);
    await tenant.fill('#tenantNewPassword', password);
    await tenant.fill('#tenantConfirmPassword', password);
    await tenant.click('#tenantResetPassword');
    await tenant.locator('#tenantLoginForm').waitFor({state: 'visible'});
    assert.equal(await tenant.inputValue('#tenantUsername'), 'fictional.resident');
    assert.equal(await tenant.inputValue('#tenantPassword'), '');
    assert.equal(await tenant.inputValue('#tenantRecoveryCode'), '');
    await noBrowserCredentialStorage(tenant, [code, password]);
    await noBrowserCredentialStorage(manager, [code, password]);
    await tenant.fill('#tenantPassword', password);
    await tenant.click('#tenantSignIn');
    await tenant.locator('#tenantView').waitFor({state: 'visible'});
    const session = await tenant.context().request.get(base + '/api/tenant/session');
    assert.equal((await session.json()).tenant.id, account.tenant_id);
}
async function main(){fs.mkdirSync(path.join(root,'.tools'),{recursive:true});const probe=net.createServer();await new Promise(r=>probe.listen(0,'127.0.0.1',r));const port=probe.address().port;await new Promise(r=>probe.close(r));base='http://127.0.0.1:'+port;await start(port);browser=await chromium.launch({channel:process.env.PLAYWRIGHT_CHANNEL||'chrome',headless:true});
const anonymousContext=await browser.newContext();const anonymous=await anonymousContext.newPage();await anonymous.goto(base+'/tenant');assert.equal(new URL(anonymous.url()).pathname,'/tenant/login');assert.equal(await anonymous.locator('#concernForm').count(),0);assert.equal(await anonymous.locator('#buildingNotice').count(),0);assert.equal((await anonymousContext.request.get(base+'/api/apartments/config')).status(),401);const fixtureBody={unit:accounts[0].unit,category:'water',title:'Synthetic denied intake',description:'Synthetic unauthenticated browser check only.',language:'fil'};assert.equal((await anonymousContext.request.post(base+'/api/apartments/concerns',{data:fixtureBody})).status(),401);
await anonymous.setViewportSize({width: 1280, height: 812});
await anonymous.locator('.courtyard img').evaluate(img => img.decode());
await anonymous.screenshot({path: path.join(root, '.tools', 'apartment-login.png')});
const tenantContext=await browser.newContext({viewport:narrow,isMobile:true,hasTouch:true});const tenant=await tenantContext.newPage();tenant.on('pageerror',e=>errors.push(e.name));await signIn(tenant,accounts[0],'/tenant','fil');assert.equal(await tenant.locator('#unit').isDisabled(),true);assert.equal(await tenant.inputValue('#unit'),accounts[0].unit);assert.equal(await tenant.locator('#unit option').count(),1);const sessionA=await (await tenantContext.request.get(base+'/api/tenant/session')).json();secretValues.push(sessionA.csrf_token);assert.equal(sessionA.tenant.unit,accounts[0].unit);const authCookies=await captureCookies(tenantContext);assert.ok(authCookies.some(c=>c.httpOnly));assert.ok(authCookies.every(c=>c.httpOnly&&['Strict','Lax'].includes(c.sameSite)));assert.equal((await tenantContext.request.get(base+'/api/apartments/manage/concerns')).status(),401);
assert.equal((await tenantContext.request.post(base+'/api/apartments/concerns',{data:fixtureBody})).status(),403);assert.equal((await tenantContext.request.post(base+'/api/apartments/concerns',{headers:{'X-CSRF-Token':'synthetic-wrong-csrf'},data:fixtureBody})).status(),403);assert.ok([403,422].includes((await tenantContext.request.post(base+'/api/apartments/concerns',{headers:{'X-CSRF-Token':sessionA.csrf_token},data:{...fixtureBody,unit:accounts[1].unit}})).status()));
assert.equal(await tenant.inputValue('#language'),'fil');assert.equal(await tenant.locator('#tenantView h1').innerText(),'Tenant portal');
await checkTenantDocuments(tenant);
await tenant.getByRole('button',{name:'I-check ang report',exact:true}).click();
assert.equal(await tenant.evaluate(()=>document.activeElement.id),'existingLink');
assert.equal(new URL(tenant.url()).hash,'');assert.equal(await tenant.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);assert.match(await tenant.getAttribute('#concernTitle','placeholder'),/Walang tubig/);
assert.match(await tenant.locator('#guidance').innerText(),/mahina ang agos/);
await tenant.locator('#newReport').screenshot({path:path.join(root,'.tools','apartment-tenant-mobile.png')});await tenant.fill('#concernTitle','Low water pressure in the kitchen');await tenant.fill('#description','Walang tubig sa kusina mula ngayong umaga. Synthetic browser test only.');await tenant.click('#submitConcern');await tenant.locator('#trackingPanel').waitFor({state:'visible'});const link=await tenant.inputValue('#trackingLink');const params=new URLSearchParams(new URL(link).hash.slice(1));const id=params.get('ticket'),key=params.get('key');assert.ok(key&&id);secretValues.push(key);assert.equal(new URL(link).search.length,0);
const secondTenantContext=await browser.newContext();const secondTenant=await secondTenantContext.newPage();await signIn(secondTenant,accounts[1]);const sessionB=await (await secondTenantContext.request.get(base+'/api/tenant/session')).json();secretValues.push(sessionB.csrf_token);const concernPath=base+'/api/apartments/concerns/'+id;assert.equal((await secondTenantContext.request.get(concernPath,{headers:{'X-Ticket-Key':key}})).status(),404);assert.equal((await secondTenantContext.request.post(concernPath+'/replies',{headers:{'X-Ticket-Key':key,'X-CSRF-Token':sessionB.csrf_token},data:{version:1,message:'Synthetic attempted cross-account reply'}})).status(),404);assert.equal((await anonymousContext.request.get(concernPath,{headers:{'X-Ticket-Key':key}})).status(),401);
const managerContext=await browser.newContext({viewport:{width:1280,height:900}});const manager=await managerContext.newPage();manager.on('pageerror',e=>errors.push(e.name));await manager.goto(base+'/manager');await manager.fill('#managerToken',owner);await manager.locator('#loginForm button[type=submit]').click();await manager.locator('#managerContent').waitFor({state:'visible'});
const reference = (await tenant.locator('#trackingReference').textContent()).trim();
assert.match(reference, /^APT-/);
await captureQueue(manager, accounts[0].unit, reference);
const review = manager.locator('#queueList button').first();
const detail = manager.locator('#managerDetail');
await review.click();
await detail.locator('form').waitFor();
assert.ok(await manager.locator('#concernQueue').isHidden());
await manager.click('#backToQueue');
await manager.locator('#concernQueue').waitFor();
assert.ok(await detail.isHidden());
await review.click();
await detail.getByLabel('Status',{exact:true}).selectOption('resolved');await detail.getByLabel('Update for this tenant',{exact:true}).fill('Synthetic manager update: water service checked.');await detail.getByLabel('Private note (not visible to tenant)',{exact:true}).fill('SYNTHETIC PRIVATE NOTE - must not be sent to tenants');await detail.locator('button[type=submit]').click();await manager.waitForFunction(()=>document.getElementById('globalMessage').textContent.includes('Concern updated.'));
await tenant.click('#openTenantDocuments');
await tenant.locator('#tenantDocuments input[type=file]').waitFor();
await tenant.click('#jumpToReport');
assert.ok(await tenant.locator('#tenantDocuments').isHidden());
assert.equal(tenant.url() === link, true, 'Tenant navigation must preserve the tracking fragment');
await tenant.click('#refreshTracking');await tenant.locator('#tenantDetail .tag').filter({hasText:/^Naayos na$/}).waitFor();assert.equal((await tenant.locator('#tenantDetail').innerText()).includes('SYNTHETIC PRIVATE NOTE'),false);await tenant.fill('#replyText','Mahina pa rin ang tubig. Synthetic follow-up.');await tenant.check('#reopen');await tenant.locator('#replyForm button').click();await tenant.locator('#tenantDetail .tag').filter({hasText:/^Natanggap$/}).waitFor();assert.equal((await tenantContext.request.get(concernPath)).status(),404);assert.equal((await tenantContext.request.get(concernPath,{headers:{'X-Ticket-Key':'another-tenant-key'}})).status(),404);const publicResult=await tenantContext.request.get(concernPath,{headers:{'X-Ticket-Key':key}});assert.equal(publicResult.status(),200);const publicBody=await publicResult.text();for(const value of ['tracking_hash','internal_notes','tenant_id','SYNTHETIC PRIVATE NOTE'])assert.equal(publicBody.includes(value),false);
await manager.click('#openNotice');
await checkWorkspace(manager, 'managerNotice');
await manager.fill('#noticeHeading','Water service update');await manager.fill('#noticeBody','Management is checking the water supply. No restoration estimate confirmed.');await manager.check('#noticeActive');await manager.locator('#noticeForm button[type=submit]').click();await manager.waitForFunction(()=>document.getElementById('globalMessage').textContent.includes('Building notice saved.'));
await manager.click('#openQueue');
await checkWorkspace(manager, 'queueView');
await manager.click('#refreshQueue');
await review.click();
await manager.locator('#managerDetail').getByText('Mahina pa rin ang tubig. Synthetic follow-up.',{exact:true}).waitFor();assert.equal((await manager.inputValue('#managerToken')).length,0);
assert.equal((await tenantContext.request.get(base+'/api/apartments/manage/rent')).status(),401);
await captureRent(manager, accounts[0].unit);await tenant.click('#refreshTracking');await tenant.locator('#buildingNotice').waitFor({state:'visible'});
const oldCookie=cookieHeader(await tenantContext.cookies(base));const changedPassword=crypto.randomBytes(32).toString('base64url');secretValues.push(changedPassword);await tenant.click('#changePasswordToggle');await tenant.fill('#tenantCurrentPassword',accounts[0].password);await tenant.fill('#tenantNewPassword',changedPassword);await tenant.fill('#tenantRepeatPassword',changedPassword);await tenant.locator('#tenantPasswordForm button[type=submit]').click();await tenant.waitForFunction(()=>/Password changed|Napalitan ang password/.test(document.getElementById('globalMessage').textContent));assert.equal((await anonymousContext.request.get(base+'/api/tenant/session',{headers:{Cookie:oldCookie}})).status(),401);await captureCookies(tenantContext);assert.equal((await tenantContext.request.get(base+'/api/tenant/session')).status(),200);await noBrowserCredentialStorage(tenant,[owner,accounts[0].password,accounts[1].password,changedPassword,key,sessionA.csrf_token]);
const beforeRename = cookieHeader(await tenantContext.cookies(base));
await tenant.click('#changePasswordToggle');
await tenant.selectOption('#tenantCredentialChoice', 'username');
await tenant.fill('#tenantUsernamePassword', changedPassword);
await tenant.fill('#tenantNewUsername', 'fictional.resident');
await tenant.locator('#tenantUsernameForm button[type=submit]').click();
await tenant.waitForFunction(() => document.getElementById('tenantIdentity').textContent.includes('fictional.resident'));
assert.equal((await anonymousContext.request.get(base + '/api/tenant/session', {headers: {Cookie: beforeRename}})).status(), 401);
assert.equal((await tenantContext.request.get(concernPath, {headers: {'X-Ticket-Key': key}})).status(), 200);
await stop();await start(port);await tenant.goto(link);await tenant.reload();assert.equal(await tenant.inputValue('#language'),'fil');await tenant.locator('#trackingPanel').waitFor({state:'visible'});await tenant.locator('#buildingNotice').waitFor({state:'visible'});assert.match(await tenant.locator('#noticeMessage').innerText(),/No restoration estimate confirmed/);assert.match(await tenant.locator('#tenantDetail').innerText(),/Mahina pa rin ang tubig/);assert.equal(await tenant.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);
const oldSecondCookie=cookieHeader(await secondTenantContext.cookies(base));await secondTenant.click('#tenantLogout');await secondTenant.locator('#tenantLoginForm').waitFor({state:'visible'});assert.equal(new URL(secondTenant.url()).hash.length,0);assert.equal((await secondTenantContext.request.get(base+'/api/tenant/session')).status(),401);assert.equal((await anonymousContext.request.get(base+'/api/tenant/session',{headers:{Cookie:oldSecondCookie}})).status(),401);await tenant.click('#tenantLogout');await tenant.locator('#tenantLoginForm').waitFor({state:'visible'});assert.equal(new URL(tenant.url()).hash.length,0);assert.equal(await tenant.locator('#tenantDetail').count(),0);assert.equal((await tenantContext.request.get(concernPath,{headers:{'X-Ticket-Key':key}})).status(),401);await noBrowserCredentialStorage(tenant,[owner,accounts[0].password,accounts[1].password,changedPassword,key]);assert.deepEqual(errors,[]);
await recoverThroughDashboard(manager, tenant, accounts[0]);
assert.equal((await tenantContext.request.get(concernPath, {headers: {'X-Ticket-Key': key}})).status(), 200);
assert.deepEqual(errors, []);
await checkCloudCharts(manager);
await manager.click('#openObservability');
await checkWorkspace(manager, 'managerObservability');
await manager.locator('#observabilitySource').getByText('Local application', {exact: true}).waitFor();
await manager.locator('#observabilityMetrics').getByRole('heading', {name: 'Requests since process start', exact: true}).waitFor();
assert.equal(await manager.locator('#observabilityRange').isDisabled(), true);
assert.equal((await tenantContext.request.get(base + '/api/apartments/manage/observability')).status(), 401);
await manager.click('#lockManager');
assert.equal(await manager.locator('#managerObservability').isHidden(), true);
assert.equal(await manager.locator('#observabilityMetrics').textContent(), '');
assert.deepEqual(errors, []);
const report={manager_observability:'Mocked CloudWatch and Cloud Monitoring charts, real local snapshot, and clearing on lock passed',documents:'Tenant and manager vaults opened. Manager uploaded a fictional JPEG, listed it, checked OCR excerpts by filename and removed it.',queue:'Search by title, reference, unit and category, reset filters and navigate between tools at 390px',tenant_recovery:'Manager issued a private code and a resident recovered their custom username and signed in on mobile',tenant_login:'approved fictional accounts; private cookie sessions; fixed authenticated unit',tenant_mobile:'English/Filipino form, submit and private tracking passed at 390px',manager:'Separate manager login, review, resolve, private notes and shared notice passed',rent_tracker:'Manager recorded a fictional lease, full payment and partial payment; tenant access denied',tenant_followup:'Authenticated reply and reopening passed',privacy:'Anonymous401; other account with valid key404; forged unit and missing/wrong CSRF denied; private notes and credential/storage fields excluded',credential_security:'Password and username changes rotated sessions; earlier cookies denied; concern ownership retained; logout revoked sessions; no credentials in browser storage or URL query',restart_persistence:'Authenticated session, concern, reply and notice survived server restart',page_errors:errors,cloud_calls:'None; isolated SQLite, eight fictional accounts and test-only manager code'};fs.writeFileSync(path.join(root,'.tools','apartment-browser-validation.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2))}
main().catch(error => {
    console.error(scrubError(error));
    process.exitCode = 1;
}).finally(async () => {
    if (browser) await browser.close();
    await stop();
    if (!ownsFixture) return;
    const files = [
        credentialsFile, credentialsFile + '.lock', databaseFile,
        databaseFile + '-wal', databaseFile + '-shm', databaseFile + '-journal'
    ];
    for (const name of files) {
        assert.equal(path.dirname(name), path.join(root, '.tools'));
        fs.rmSync(name, {force: true});
    }
    // Opening either vault creates an encrypted sibling store for this run.
    assert.equal(path.dirname(documentDirectory), path.join(root, '.tools'));
    if (fs.existsSync(documentDirectory)) {
        for (const name of ['storage.key', 'documents.db', 'documents.db-wal', 'documents.db-shm', 'documents.db-journal']) {
            fs.rmSync(path.join(documentDirectory, name), {force: true});
        }
        fs.rmdirSync(documentDirectory);
    }
});
