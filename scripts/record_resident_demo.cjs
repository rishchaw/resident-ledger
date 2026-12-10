/* Record the public walkthrough against a disposable, synthetic building. Requires Chrome, Playwright and ffmpeg. */
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const os = require("node:os");
const {spawn, spawnSync} = require("node:child_process");
const {once} = require("node:events");
const {setTimeout: sleep} = require("node:timers/promises");
const net = require("node:net");
const root = path.resolve(__dirname, "..");
const {chromium} = require(path.join(root, ".tools/browser/node_modules/playwright"));
const python = process.platform === "win32" ? path.join(root, ".venv/Scripts/python.exe") : path.join(root, ".venv/bin/python");
const work = fs.mkdtempSync(path.join(os.tmpdir(), "resident-ledger-demo-"));
const env = {...process.env, STORAGE_MODE:"sqlite", SQLITE_PATH:path.join(work, "demo.db"),
    ADMIN_TOKEN:crypto.randomBytes(24).toString("hex"), METRICS_TOKEN:"fictional-demo-metrics",
    APARTMENT_UNITS:"1A,1B,2A,2B,2C,3A,3B,3C", APARTMENT_NAME:"Maple Court · Demo building",
    TENANT_COOKIE_SECURE:"false", AWS_EC2_METADATA_DISABLED:"true", DOCUMENT_RAG_MODEL:"", LLM_PROVIDER:"none"};
const frames = [];
const scenes = [];
let server, browser, active, capturing = false, captureTask, encoder, encoderExit;

async function port() {
    const socket = net.createServer();
    socket.listen(0,"127.0.0.1");
    await once(socket,"listening");
    const port = socket.address().port;
    await new Promise(done => socket.close(done));
    return port;
}

async function capture() {
    while (capturing) {
        const started = Date.now();
        const image = await active.screenshot({type:"jpeg", quality:85, animations:"disabled"});
        if (!encoder.stdin.write(image)) await once(encoder.stdin, "drain");
        frames.push(started);
        await sleep(Math.max(1, 100 - Date.now() + started));
    }
}

function scene(caption) { scenes.push({at:frames.length, caption}); }
function stamp(frame) {
    const ms = frame * 100;
    return new Date(ms).toISOString().slice(11,23).replace(".",",");
}

async function main() {
    const temp = path.join(work,"fictional-accounts.json");
    const provision = spawnSync(python, ["-m","ticketpilot.tenant_accounts","provision","--credentials-file",temp,"--units",env.APARTMENT_UNITS],
        {cwd:root,env,stdio:"ignore",windowsHide:true});
    if (provision.status !== 0) throw Error("Could not create isolated fictional accounts.");
    const account = JSON.parse(fs.readFileSync(temp, "utf8")).accounts[0];
    const listen = await port();
    const base = "http://127.0.0.1:" + listen;
    server = spawn(python, ["-m","uvicorn","ticketpilot.api:app","--host","127.0.0.1","--port",String(listen),"--no-access-log"],
        {cwd:root, env, stdio:"ignore", windowsHide:true});
    for(let i=0;i<100;i++) { try {if ((await fetch(base+"/health")).ok) break;} catch {} await sleep(180); }
    browser = await chromium.launch({channel:process.env.PLAYWRIGHT_CHANNEL || "chrome",headless:true});
    const context = await browser.newContext({viewport:{width:1200,height:674},deviceScaleFactor:1});
    await context.route("**/*", async route => {
        if (route.request().url().startsWith(base + "/")) await route.continue(); else await route.abort();
    });
    const tenant = await context.newPage();
    const login = await context.request.post(base+"/api/tenant/login",{data:{username:account.username,password:account.password},headers:{"X-TicketPilot-Login":"1"}});
    if (!login.ok()) throw Error("Fictional sign-in failed");
    const session = await login.json();
    const created = await context.request.post(base+"/api/apartments/concerns",{headers:{"X-CSRF-Token":session.csrf_token},
      data:{unit:"1A",category:"water",title:"Low water pressure in kitchen",description:"Fictional resident report for the demo building.",language:"en",urgent:false}});
    if (!created.ok()) throw Error("Could not seed the demo concern.");
    const mgr = await context.newPage();
    await mgr.goto(base+"/manager");
    await mgr.locator("#managerToken").fill(env.ADMIN_TOKEN);
    await mgr.locator("#loginForm button").click();
    await mgr.locator("#managerContent").waitFor({state:"visible"});
    await mgr.click("#openRent");
    const form = mgr.locator("#rentTerms");
    await mgr.selectOption("#rentUnit","1A");
    await mgr.click("#newRentLease");
    for (const [name,value] of Object.entries({rate:"8500",start:"2027-01-01",end:"2027-12-31",firstDue:"2027-01-05"}))
        await form.locator('[name="'+name+'"]').fill(value);
    await form.getByRole("button",{name:"Save contract"}).click();
    await mgr.locator(".rent-table tbody tr").first().waitFor();
    await mgr.click("#closeRent");
    const scan = await context.newPage();
    await scan.setContent("<h1>Maple Court · fictional lease</h1><p>Unit 1A. The lease expires on December 31, 2027.</p><p>The monthly rent is 8,500 pesos. Rent is due on the fifth day of each month.</p>");
    const png = await scan.locator("body").screenshot({type:"png"});
    await scan.close();
    await tenant.goto(base+"/tenant");
    await tenant.locator("#tenantView").waitFor({state:"visible"});
    active=tenant;
    encoder = spawn("ffmpeg",["-hide_banner","-loglevel","error","-y","-f","image2pipe","-framerate","10","-vcodec","mjpeg",
        "-i","pipe:0","-c:v","libx264","-preset","veryfast","-pix_fmt","yuv420p","-crf","18","raw.mp4"],
        {cwd:work,stdio:["pipe","ignore","inherit"],windowsHide:true});
    encoderExit = once(encoder,"exit");
    capturing = true;
    captureTask = capture();
    scene("Residents report concerns from their own account.");
    await sleep(2500);
    await tenant.locator("#openTenantDocuments").click();
    await tenant.locator("#tenantDocuments").scrollIntoViewIfNeeded();
    scene("Upload a private scan from the tenant portal.");
    await tenant.locator("#tenantDocuments input[type=file]").setInputFiles({name:"Sample lease.png",mimeType:"image/png",buffer:png});
    await sleep(1100);
    await tenant.getByRole("button",{name:"Upload scan",exact:true}).click();
    await tenant.locator("#tenantDocuments strong").filter({hasText:"Sample lease.png"}).waitFor({timeout:30000});
    await sleep(2200);
    active=mgr;
    await mgr.evaluate(()=>window.scrollTo(0,0));
    scene("Managers track requests in a shared work queue.");
    await sleep(2700);
    await mgr.click("#openRent");
    await mgr.locator(".rent-table tbody tr").first().waitFor();
    await mgr.locator(".rent-table").scrollIntoViewIfNeeded();
    scene("The rent tracker shows dues and contract dates by unit.");
    await sleep(2900);
    await mgr.click("#closeRent");
    await mgr.click("#openManagerDocuments");
    await mgr.locator("#documentUnit").waitFor();
    await mgr.selectOption("#documentUnit","1A");
    const query = mgr.getByRole("textbox",{name:"Question",exact:true});
    await query.scrollIntoViewIfNeeded();
    scene("Search current and former tenancies for supporting evidence.");
    await query.pressSequentially("When does the lease for Unit 1A expire?",{delay:36});
    await sleep(900);
    await mgr.getByRole("button",{name:"Ask",exact:true}).click();
    const quote=mgr.locator("#managerDocuments blockquote").first();
    await quote.waitFor();
    await quote.scrollIntoViewIfNeeded();
    scene("Each answer links to a source file and page.");
    await sleep(3500);
    const poster = path.join(root,"docs/images/resident-ledger-demo.png");
    await mgr.locator("#managerDocuments section").last().screenshot({path:poster});
    const today = new Intl.DateTimeFormat("en-CA", {timeZone:"Asia/Manila",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
    await mgr.getByLabel("Actual move-out date",{exact:true}).fill(today);
    mgr.once("dialog", dialog=>dialog.accept());
    await mgr.getByRole("button",{name:"Record move-out",exact:true}).click();
    await mgr.locator("#managerDocuments [role=status]").getByText("Move-out recorded. Former tenant files are now manager-only.",{exact:true}).waitFor();
    await mgr.getByLabel("Tenancy status",{exact:true}).selectOption("moved_out");
    await mgr.getByRole("textbox",{name:"Question",exact:true}).fill("When does the lease for Unit 1A expire?");
    await mgr.getByRole("button",{name:"Ask",exact:true}).click();
    const former = mgr.locator("#managerDocuments").getByRole("button",{name:/p\. 1 .* Moved out/});
    await former.waitFor();
    await former.scrollIntoViewIfNeeded();
    scene("Former tenants are labeled. Managers retain access until the cutoff.");
    await sleep(2800);
    await mgr.getByRole("button",{name:"Remove",exact:true}).first().scrollIntoViewIfNeeded();
    mgr.once("dialog", dialog=>dialog.accept());
    await mgr.getByRole("button",{name:"Remove",exact:true}).first().click();
    await mgr.getByText("Document removed.",{exact:true}).waitFor();
    scene("Removing a scan also withdraws its searchable text.");
    await sleep(2300);
    capturing=false;
    await captureTask;
    encoder.stdin.end();
    if ((await encoderExit)[0]!==0) throw Error("Frame encoding failed");
    const subtitles=scenes.map((s,i)=>[i+1,stamp(s.at)+" --> "+stamp(scenes[i+1]?.at || frames.length),s.caption,""].join("\n")).join("\n");
    fs.writeFileSync(path.join(work,"captions.srt"),subtitles);
    const target=path.join(root,"docs/media/resident-ledger-demo.mp4");
    fs.mkdirSync(path.dirname(target),{recursive:true});
    const result=spawnSync("ffmpeg",["-hide_banner","-loglevel","error","-y","-i","raw.mp4","-vf",
        "pad=1200:750:0:0:color=0x252119,subtitles=captions.srt:force_style='FontName=Arial,FontSize=16,Alignment=2,MarginV=7,Outline=0,Shadow=0'",
        "-an","-c:v","libx264","-preset","medium","-crf","20","-pix_fmt","yuv420p","-movflags","+faststart",target],
        {cwd:work,stdio:"inherit",windowsHide:true});
    if (result.status!==0) throw Error("Captioned video encoding failed");
    console.log("Recorded " + (frames.length/10).toFixed(1) + " seconds from the fictional portal.");
}
main().catch(error=>{console.error(error.message);process.exitCode=1;}).finally(async()=>{
    capturing=false;
    if (captureTask) await captureTask.catch(()=>{});
    if (encoder && encoder.exitCode===null) encoder.kill();
    if (browser) await browser.close();
    if (server && server.exitCode===null) {const stopped=once(server,"exit");server.kill();await stopped;}
    if (path.dirname(work)===os.tmpdir() && path.basename(work).startsWith("resident-ledger-demo-")) fs.rmSync(work,{recursive:true,force:true});
});
