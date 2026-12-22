"use strict";
const $=id=>document.getElementById(id);
const words = {
    myDocuments: ["My documents", "Mga dokumento ko"],
    footer: ["English / Filipino · Updates from management", "English / Filipino · Mga update mula sa management"],
    headline: ["Tenant portal", "Tenant portal"],
    jumpToTracking: ["Track a concern", "I-check ang report"],
    noticeLabel: ["FROM BUILDING MANAGEMENT", "ABISO MULA SA MANAGEMENT"],
    newConcern: ["Report a concern", "Mag-report ng concern"],
    formIntro: ["Your concern is shared with building management.", "Makikita ng building management ang report ninyo."],
    unit: ["Your unit", "Unit ninyo"],
    category: ["Concern type", "Uri ng concern"],
    title: ["Short title", "Maikling pamagat"],
    titleHint: ["No water in the unit", "Halimbawa: Walang tubig sa unit"],
    description: ["What happened?", "Ano ang nangyari?"],
    descriptionHint: ["When did it start? Where is the problem?", "Kailan nagsimula? Saan ang problema?"],
    helpfulDetails: ["Helpful details", "Mga detalyeng makakatulong"],
    urgent: ["Needs urgent attention", "Kailangang asikasuhin agad"],
    emergency: ["For immediate danger, use your established emergency contact. This portal is not an emergency response service.", "Kung may agarang panganib, tawagan agad ang emergency contact ninyo."],
    submit: ["Submit concern", "Ipadala ang report"],
    privacy: ["Do not include passwords, card details, or private documents. Your unit is linked to your tenant account.", "Huwag isama ang password, card details, o pribadong dokumento. Naka-link na ang unit ninyo sa account."],
    howTitle: ["What happens next?", "Ano ang susunod?"],
    how1: ["Save your private tracking link.", "I-save ang private tracking link."],
    how1Body: ["Sign in to your tenant account to open this link. Keep the link private.", "Mag-sign in sa tenant account ninyo para mabuksan ito. Huwag i-share ang link."],
    how2: ["Management reviews your report.", "Titingnan ng management ang report."],
    how2Body: ["A saved report does not mean it has been read. Updates appear on your tracking page.", "Na-save na ang report, pero maaaring hindi pa ito nababasa. Makikita ang mga update sa tracking page."],
    how3: ["Follow the progress.", "Tingnan ang status."],
    how3Body: ["Reply with details or reopen a resolved concern if the problem persists.", "Mag-reply kung may dagdag na detalye. I-reopen ang concern kung may problema pa."],
    haveLink: ["Already have a concern?", "May na-report na ba kayo?"],
    haveLinkBody: ["Open the private tracking link you saved when you submitted it.", "Buksan ang private tracking link na nakuha ninyo noong nag-report kayo."],
    pasteLink: ["Paste your tracking link", "I-paste ang tracking link"],
    openTracking: ["Open tracking", "Tingnan ang status"],
    yourConcern: ["Your concern", "Concern ninyo"],
    saveLink: ["Save this private tracking link", "I-save ang private tracking link na ito"],
    copy: ["Copy link", "I-copy ang link"],
    refresh: ["Refresh updates", "I-refresh ang mga update"],
    reply: ["Add a reply", "Mag-reply"],
    reopen: ["The issue persists; reopen this concern.", "May problema pa. I-reopen ang concern na ito."],
    sendReply: ["Send reply", "Ipadala ang reply"],
    signInSettings: ["Sign-in settings", "Mga setting sa pag-sign in"],
    changeSetting: ["What would you like to change?", "Ano ang gusto ninyong palitan?"],
    changeUsername: ["Change username", "Palitan ang username"],
    newUsername: ["New username", "Bagong username"],
    usernameHelp: ["Use 3 to 64 letters, numbers, dots, hyphens or underscores. Start with a letter or number.", "Gumamit ng 3 hanggang 64 character: letra, numero, tuldok, gitling, o underscore. Magsimula sa letra o numero."],
    saveUsername: ["Save username", "I-save ang username"],
    changePassword: ["Change password", "Palitan ang password"],
    signOut: ["Sign out", "Mag-sign out"],
    currentPassword: ["Current password", "Kasalukuyang password"],
    newPassword: ["New password", "Bagong password"],
    repeatPassword: ["Repeat new password", "I-type ulit ang bagong password"],
    passwordHelp: ["Use at least 15 characters. Choose a password you do not use elsewhere.", "Gumamit ng 15 character o higit pa. Pumili ng password na hindi ninyo ginagamit sa ibang account."],
    savePassword: ["Save password", "I-save ang password"],
    cancel: ["Cancel", "I-cancel"],
};
const statusLabels={received:["Received","Natanggap"],acknowledged:["Acknowledged","Nabasa na"],scheduled:["Scheduled","Naka-schedule"],in_progress:["In progress","Inaaksyunan"],waiting_for_tenant:["Waiting for tenant","Naghihintay sa tenant"],resolved:["Resolved","Naayos na"]};
let refreshTimer;
let tenantSession=null;
let config,language="en",ownerToken="",queueItems=[],selected=null,tracked=null,trackingId="",trackingKey="",noticeVersion=null;
const isManager=location.pathname==="/manager";
const languageKey = "ticketpilot-tenant-language";
if (!isManager) {
    try { if (localStorage.getItem(languageKey) === "fil") language = "fil"; } catch {}
    $("language").value = language;
}
const tenantErrors = {
    "Current password is incorrect": "Mali ang kasalukuyang password.",
    "That username is unavailable": "Pumili ng ibang username. May gumagamit na nito.",
    "Choose a different username": "Pumili ng ibang username.",
    "Use 3 to 64 letters, numbers, dots, hyphens or underscores. Start with a letter or number.": words.usernameHelp[1],
    "Choose a different password": "Pumili ng ibang password.",
    "Use a password between 15 and 128 characters": "Gumamit ng password na may 15 hanggang 128 character.",
    "Account changed. Sign in again before retrying.": "May nabago sa account. Mag-sign in ulit bago subukan muli.",
    "Refresh the page before submitting this request": "I-refresh ang page bago subukan ulit.",
    "This record changed. Refresh and try again.": "May bagong update sa concern. I-refresh ang page at subukan ulit.",
    "Too many requests. Please wait a minute.": "Masyadong maraming request. Maghintay ng isang minuto bago subukan ulit.",
    "Concern not found or tracking key is incorrect": "Hindi makita ang concern. I-check ang private tracking link ninyo.",
    "Only a resolved concern can be reopened": "Maaaring i-reopen ang concern kapag ang status ay Naayos na.",
    "Tenant login is temporarily unavailable": "Hindi makapag-sign in ngayon. Subukan ulit mamaya.",
};
function tenantError(detail, fallback) {
    if (!isManager && language === "fil") return tenantErrors[detail] || fallback;
    return typeof detail === "string" ? detail : fallback;
}
function text(pair){return pair[language==="fil"?1:0]}
function node(tag,value,cls){const n=document.createElement(tag);if(value!==undefined)n.textContent=value;if(cls)n.className=cls;return n}
function message(value, error = false) {
    const root = $("globalMessage");
    root.replaceChildren();
    if (!value) return;
    const box = node("div", value, error ? "message error" : "message");
    const dismiss = node("button", "×");
    dismiss.type = "button";
    dismiss.setAttribute("aria-label", text(["Dismiss", "Isara"]));
    dismiss.onclick = () => box.remove();
    box.append(dismiss);
    root.append(box);
}
function date(value){return new Date(value).toLocaleString(language==="fil"?"fil-PH":"en-PH",{timeZone:"Asia/Manila",dateStyle:"medium",timeStyle:"short"})}
function categoryLabel(id){const c=config?.categories.find(c=>c.id===id);return c?c[language]:id}
function statusLabel(id){return statusLabels[id]?text(statusLabels[id]):id}
function option(value,label){const o=node("option",label);o.value=value;return o}
function tag(value,urgent=false){return node("span",value,"tag"+(urgent?" urgent":""))}
async function api(path,method="GET",body,manager=false,key){const headers={};if(body!==undefined)headers["Content-Type"]="application/json";if(manager)headers["X-Admin-Token"]=ownerToken;else if(method!=="GET"&&method!=="HEAD"){if(!tenantSession?.csrf_token){signInAgain();throw new Error("Tenant sign-in required")}headers["X-CSRF-Token"]=tenantSession.csrf_token}if(key)headers["X-Ticket-Key"]=key;const r=await fetch("/api/apartments"+path,{method,headers,credentials:"same-origin",body:body===undefined?undefined:JSON.stringify(body),cache:"no-store"});if(!r.ok){if(r.status===401){if(manager)lockManager();else signInAgain()}let detail;try{detail=(await r.json()).detail}catch{detail="Request failed"}throw new Error(tenantError(detail, text(["Please check the form details and try again.", "I-check ang mga detalye at subukan ulit."])))}return r.json()}
function translate(){document.documentElement.lang=language==="fil"?"fil":"en";document.querySelectorAll("[data-t]").forEach(n=>{if(words[n.dataset.t])n.textContent=text(words[n.dataset.t])});document.querySelectorAll("[data-t-placeholder]").forEach(n => { n.placeholder = text(words[n.dataset.tPlaceholder]); });if(config){const current=$("category").value;$("category").replaceChildren(...config.categories.map(c=>option(c.id,c[language])));if(current)$("category").value=current;showGuidance();if(tracked)renderTenant(tracked)}}
function showGuidance(){$("guidance").textContent=config?.guidance[$("category").value]?.[language]||""}
function showNotice(){const n=config.notice;$("buildingNotice").hidden=!n;if(n){$("noticeTitle").textContent=n.title;$("noticeMessage").textContent=n.message;$("noticeTime").textContent=date(n.updated_at)}}
function trackingUrl(){const u=new URL("/tenant",location.origin);u.hash=new URLSearchParams({ticket:trackingId,key:trackingKey}).toString();return u.href}
function addHistory(root,updates){root.append(node("h3",language==="fil"?"Mga update":"Updates"));if(!updates.length)root.append(node("p",language==="fil"?"Wala pang update mula sa management.":"No updates from management yet."));for(const u of updates){const row=node("div",undefined,"update");row.append(node("small",u.author+" \u00b7 "+date(u.at)),node("p",u.author==="system"&&u.text.startsWith("Status: ")?statusLabel(u.text.slice(8)):u.text));root.append(row)}}
function details(record){const root=node("div");root.append(node("h3",record.title));const meta=node("div",undefined,"meta");meta.append(tag("Unit "+record.unit),tag(categoryLabel(record.category)),tag(statusLabel(record.status)),tag(record.priority,record.priority==="urgent"));root.append(meta,node("p",record.description,"description"),node("p",record.reference+" \u00b7 "+date(record.created_at),"fine"));return root}
function renderTenant(record){tracked=record;$("trackingPanel").hidden=false;$("trackingReference").textContent=record.reference;$("trackingLink").value=trackingUrl();const root=$("tenantDetail");root.replaceChildren(details(record));addHistory(root,record.updates);$("reopenLabel").hidden=record.status!=="resolved";$("reopen").checked=false}
async function refreshTracked(){const [record,latestConfig]=await Promise.all([api("/concerns/"+encodeURIComponent(trackingId),"GET",undefined,false,trackingKey),api("/config")]);config=latestConfig;showNotice();renderTenant(record)}
async function loadTracking(value){const u=new URL(value,location.origin);if(u.origin!==location.origin||u.pathname!=="/tenant")throw new Error(text(["Use the private tracking link from this portal.", "Gamitin ang private tracking link na galing sa portal na ito."]));const params=new URLSearchParams(u.hash.slice(1));if(!params.get("ticket")||!params.get("key"))throw new Error(text(["The tracking link is incomplete.", "Kulang ang tracking link. I-copy ulit ang buong link."]));trackingId=params.get("ticket");trackingKey=params.get("key");await refreshTracked();history.replaceState(null,"",trackingUrl());tenantTool("jumpToTracking");$("trackingPanel").scrollIntoView({block:"start"})}
function busy(form,fn){return async event=>{event.preventDefault();const button=form.querySelector("button[type=submit]");button.disabled=true;try{await fn();}catch(e){message(e.message,true)}finally{button.disabled=false}}}
$("language").onchange=()=>{language=$("language").value;if(!isManager){try { localStorage.setItem(languageKey, language); } catch {}}translate();if(tenantSession){updateTenantIdentity();showNotice()}};$("category").onchange=showGuidance;
$("concernForm").onsubmit=busy($("concernForm"),async()=>{if(!tenantSession?.tenant?.unit){signInAgain();return}const f=new FormData($("concernForm"));const result=await api("/concerns","POST",{unit:tenantSession.tenant.unit,category:f.get("category"),title:f.get("title"),description:f.get("description"),language,urgent:$("urgent").checked});trackingId=result.ticket.id;trackingKey=result.tracking_key;renderTenant(result.ticket);history.replaceState(null,"",trackingUrl());$("concernForm").reset();showGuidance();message(language==="fil"?"Na-save na ang report. I-save ang private tracking link para makita ang mga update mula sa management.":result.receipt+" Save your private tracking link.");tenantTool("jumpToTracking");$("trackingPanel").scrollIntoView({block:"start"})});
function tenantTool(id) {
    if (id !== "openTenantDocuments" && !$("tenantDocuments").hidden) {
        document.dispatchEvent(new Event("close-vault"));
    }
    for (const button of document.querySelectorAll(".tenant-tools button")) {
        if (button.id === id) button.setAttribute("aria-current", "location");
        else button.removeAttribute("aria-current");
    }
}
$("jumpToReport").onclick = () => {
    tenantTool("jumpToReport");
    $("newReport").scrollIntoView({block: "start"});
    $("category").focus({preventScroll: true});
};
$("jumpToTracking").onclick = () => {
    tenantTool("jumpToTracking");
    if (tracked && !$("trackingPanel").hidden) {
        $("trackingPanel").scrollIntoView({block: "start"});
        $("refreshTracking").focus({preventScroll: true});
        return;
    }
    $("existingConcern").scrollIntoView({block: "start"});
    $("existingLink").focus({preventScroll: true});
};
$("openTrackingForm").onsubmit=busy($("openTrackingForm"),async()=>loadTracking($("existingLink").value.trim()));
$("refreshTracking").onclick=()=>refreshTracked().catch(e=>message(e.message,true));
$("copyTracking").onclick=async()=>{try{await navigator.clipboard.writeText(trackingUrl());message(language==="fil"?"Na-copy na ang private link. Huwag itong i-share sa group chat.":"Private link copied. Do not share it in the group chat.")}catch{$("trackingLink").select();message(text(["Select and copy the private link above.", "Piliin at i-copy ang private link sa itaas."]))}};
$("replyForm").onsubmit=busy($("replyForm"),async()=>{const result=await api("/concerns/"+trackingId+"/replies","POST",{version:tracked.version,message:$("replyText").value,reopen:$("reopen").checked},false,trackingKey);renderTenant(result);$("replyText").value="";message(language==="fil"?"Na-save ang reply.":"Reply saved.")});
function matchesStatus(record, status) {
    if (status === "urgent") return record.priority === "urgent" && record.status !== "resolved";
    if (status === "active") return record.status !== "resolved";
    return status === "all" || record.status === status;
}

function queueRender() {
    const root = $("queueList");
    root.replaceChildren();
    const query = $("queueSearch").value.trim().toLowerCase();
    const status = $("statusFilter").value;
    const unit = $("unitFilter").value;
    const category = $("categoryFilter").value;
    const rows = queueItems.filter(r =>
        matchesStatus(r, status) && (unit === "all" || r.unit === unit) &&
        (category === "all" || r.category === category) &&
        [r.title, r.reference, "Unit " + r.unit, categoryLabel(r.category)]
            .some(label => label.toLowerCase().includes(query))
    );
    for (const item of document.querySelectorAll(".stat")) {
        item.setAttribute("aria-pressed", String(item.dataset.status === status));
    }
    $("queueCount").textContent = rows.length + (rows.length === 1 ? " concern" : " concerns") + " · Newest first";
    if (!rows.length) {
        const empty = !queueItems.length ? "No reports yet. New concerns will appear here."
            : status === "active" && !query && unit === "all" && category === "all"
                ? "No unresolved concerns in the recent queue."
                : "No matching concerns. Try another search or reset the filters.";
        root.append(node("p", empty, "empty"));
    }
    for (const r of rows) {
        const row = node("div", undefined, "queue-row");
        const unit = node("div", undefined, "unit-badge");
        unit.append(node("small", "Unit"), r.unit);
        const body = node("div");
        body.append(node("strong", r.title), node("p", categoryLabel(r.category) + " · " + r.reference),
            node("p", date(r.created_at), "fine"));
        const meta = node("div", undefined, "meta");
        meta.append(node("span", statusLabel(r.status), "tag status " + r.status),
            node("span", r.priority[0].toUpperCase() + r.priority.slice(1), "tag " + r.priority));
        const button = node("button", "Review", "secondary");
        button.setAttribute("aria-label", "Review " + r.title + " for Unit " + r.unit);
        button.onclick = () => openManagerRecord(r.id).catch(e => message(e.message, true));
        row.append(unit, body, meta, button);
        root.append(row);
    }
}

function filterQueue(status = "active") {
    $("queueSearch").value = "";
    $("unitFilter").value = $("categoryFilter").value = "all";
    $("statusFilter").value = status;
    queueRender();
}
$("queueSearch").oninput = queueRender;
$("clearFilters").onclick = () => filterQueue();
for (const item of document.querySelectorAll(".stat")) {
    item.onclick = () => filterQueue(item.dataset.status);
}

let sessionVersion = 0;
let workspaceVersion = 0;
let queueVersion = 0;
async function refreshQueue() {
    const version = ++queueVersion;
    const q = await api("/manage/concerns", "GET", undefined, true);
    if (!ownerToken || queueVersion !== version) return;
    queueItems = q.items;
    queueRender();
    $("queueScope").textContent = q.scope;
    $("lastChecked").textContent = "Checked " + new Date().toLocaleTimeString("en-PH", {
        timeZone: "Asia/Manila", timeStyle: "short"
    }) + " Manila · " + refreshDescription();
    for (const item of document.querySelectorAll(".stat")) {
        item.querySelector("strong").textContent = queueItems.filter(r => matchesStatus(r, item.dataset.status)).length;
    }
    const active = q.items.filter(r => r.status !== "resolved");
    document.title = (active.length ? "(" + active.length + ") " : "") + "Resident Ledger | Manager";
    const shared = $("sharedIssues");
    shared.replaceChildren();
    for (const g of q.possible_shared_issues) {
        const n = node("aside", undefined, "notice");
        n.append(node("strong", categoryLabel(g.category) + " · Reports from " + g.unit_count + " units"), node("p", g.note));
        shared.append(n);
    }
}

// Each private tool owns its cleanup and its requests. Invalidate late responses on navigation.
function showWorkspace(panel) {
    workspaceVersion++;
    message("");
    if (panel !== "managerDocuments" && !$("managerDocuments").hidden) document.dispatchEvent(new Event("close-vault"));
    if (panel !== "managerObservability" && !$("managerObservability").hidden) document.dispatchEvent(new Event("close-observability"));
    if (panel !== "rentTracker" && !$("rentTracker").hidden) closeRentTracker();
    if (panel !== "managerRecovery" && !$("managerRecovery").hidden) closeManagerRecovery();
    $("queueView").hidden = panel !== "queueView";
    $("managerNotice").hidden = panel !== "managerNotice";
    $("managerDetail").hidden = panel !== "managerDetail";
    if ($("managerDetail").hidden) {
        selected = null;
        $("managerDetail").replaceChildren();
    }
    for (const button of document.querySelectorAll(".workspace-links button")) {
        const target = button.getAttribute("aria-controls");
        button.setAttribute("aria-expanded", String(target === panel || (target === "queueView" && panel === "managerDetail")));
    }
}

function focusPanel(panel) {
    panel.focus({preventScroll: true});
    panel.scrollIntoView({block: "nearest"});
}

function returnToQueue() {
    showWorkspace("queueView");
    focusPanel($("queueView"));
}

$("openQueue").onclick = returnToQueue;
$("openNotice").onclick = () => {
    showWorkspace("managerNotice");
    focusPanel($("managerNotice"));
};
$("copyPortal").onclick = async () => {
    try {
        await navigator.clipboard.writeText($("portalLink").value);
        message("Tenant sign-in link copied.");
    } catch {
        $("portalLink").select();
        message("Select and copy the link in Share tenant portal.");
    }
};

function field(label,input){const l=node("label",label);input.setAttribute("aria-label",label);l.append(input);return l}
function select(values,current){const n=node("select");n.append(...values.map(v=>option(v[0],v[1])));n.value=current;return n}
async function openManagerRecord(id) {
    const version = ++workspaceVersion;
    const r = await api("/manage/concerns/" + id, "GET", undefined, true);
    if (!ownerToken || version !== workspaceVersion) return;
    showWorkspace("managerDetail");
    selected = r;
    const root = $("managerDetail");
    const back = node("button", "← Back to queue", "text-button");
    back.id = "backToQueue";
    back.onclick = returnToQueue;
    root.replaceChildren(back, node("h2", "Review concern"), details(r));
    addHistory(root, r.updates);
    const privateBox = node("div", undefined, "private");
    privateBox.append(node("h3", "Private manager notes"));
    if (!r.internal_notes.length) privateBox.append(node("p", "No private notes."));
    for (const note of r.internal_notes) privateBox.append(node("p", note.text, "description"), node("small", date(note.at)));
    root.append(privateBox);

    const form = node("form");
    const status = select(Object.keys(statusLabels).map(s => [s, statusLabels[s][0]]), r.status);
    const priority = select(["normal", "high", "urgent"].map(s => [s, s]), r.priority);
    const assigned = node("input"), update = node("textarea"), internal = node("textarea");
    assigned.maxLength = 80;
    assigned.value = r.assigned_to;
    update.maxLength = internal.maxLength = 1000;
    const pair = node("div", undefined, "pair");
    pair.append(field("Status", status), field("Priority (manager reviewed)", priority));
    form.append(pair, field("Assigned to / responsible person", assigned), field("Update for this tenant", update),
        field("Private note (not visible to tenant)", internal));
    const save = node("button", "Save changes");
    save.type = "submit";
    const reload = node("button", "Reload concern", "secondary");
    reload.type = "button";
    reload.onclick = () => openManagerRecord(id).catch(e => message(e.message, true));
    form.append(save, " ", reload);
    form.onsubmit = busy(form, async () => {
        await api("/manage/concerns/" + id, "PATCH", {
            version: r.version, status: status.value, priority: priority.value, assigned_to: assigned.value,
            message: update.value, internal_note: internal.value
        }, true);
        if (selected !== r) return;
        await refreshQueue();
        if (selected !== r) return;
        await openManagerRecord(id);
        if (selected?.id === id) message("Concern updated. Tenant-visible messages appear on the private tracking page.");
    });
    root.append(form);
    root.focus({preventScroll: true});
    root.scrollIntoView({block: "start"});
}

$("loginForm").onsubmit = busy($("loginForm"), async () => {
    const version = ++sessionVersion;
    ownerToken = $("managerToken").value.trim();
    $("managerToken").value = "";
    try {
        config = await api("/config", "GET", undefined, true);
        if (sessionVersion !== version) return;
        applyConfig();
        await refreshQueue();
        if (sessionVersion !== version) return;
        const n = await api("/manage/notice", "GET", undefined, true);
        if (sessionVersion !== version) return;
        noticeVersion = n.version;
        $("noticeHeading").value = n.title;
        $("noticeBody").value = n.message;
        $("noticeActive").checked = n.active;
        $("managerContent").hidden = false;
        $("managerLogin").hidden = true;
        $("property").hidden = false;
        showWorkspace("queueView");
        $("openQueue").focus({preventScroll: true});
    } catch (error) {
        if (sessionVersion === version) lockManager();
        throw error;
    }
});
function lockManager() {
    sessionVersion++;
    queueVersion++;
    clearInterval(refreshTimer);
    ownerToken = "";
    queueItems = [];
    showWorkspace("queueView");
    filterQueue();
    $("queueList").replaceChildren();
    $("lastChecked").textContent = "";
    $("queueScope").textContent = "";
    $("queueCount").textContent = "";
    $("unitFilter").replaceChildren(option("all", "All units"));
    $("categoryFilter").replaceChildren(option("all", "All categories"));
    config = null;
    for (const item of document.querySelectorAll(".stat strong")) item.textContent = "0";
    $("sharedIssues").replaceChildren();
    $("noticeForm").reset();
    $("managerContent").hidden = true;
    $("managerLogin").hidden = false;
    $("property").hidden = true;
    $("buildingName").textContent = "";
    $("managerToken").value = "";
    $("managerToken").focus();
    document.title = "Resident Ledger | Manager";
    message("Manager dashboard locked.");
}
$("lockManager").onclick=lockManager;

let recoveryRequest = null;
let recoveryExpiryTimer;

function recoveryStatus(text, error = false) {
    const status = $("managerRecoveryStatus");
    status.replaceChildren();
    if (text) status.append(node("p", text, error ? "message error" : "fine"));
}

function clearRecoveryCode() {
    clearTimeout(recoveryExpiryTimer);
    $("managerRecoveryCode").value = "";
    $("recoveryUnitLabel").textContent = "";
    $("recoveryExpiry").textContent = "";
    $("recoveryDelivery").hidden = true;
}

function closeManagerRecovery() {
    recoveryRequest?.abort();
    recoveryRequest = null;
    clearRecoveryCode();
    recoveryStatus("");
    $("recoveryUnit").replaceChildren(option("", "Choose a unit"));
    $("recoveryUnit").disabled = true;
    $("createRecoveryCode").disabled = true;
    $("managerRecovery").hidden = true;
    $("openRecovery").setAttribute("aria-expanded", "false");
}

async function requestRecovery(body) {
    const controller = new AbortController();
    recoveryRequest = controller;
    const headers = {"X-Admin-Token": ownerToken};
    if (body) headers["Content-Type"] = "application/json";
    try {
        const response = await fetch("/api/tenant/manage/recovery", {
            method: body ? "POST" : "GET",
            headers,
            body: body ? JSON.stringify(body) : undefined,
            cache: "no-store",
            credentials: "same-origin",
            signal: controller.signal
        });
        if (controller.signal.aborted) return;
        if (response.status === 401) {
            lockManager();
            return;
        }
        if (response.status === 409) {
            throw new Error("This resident's account changed. Close and reopen sign-in help to refresh the list.");
        }
        if (response.status === 429) {
            throw new Error("Too many codes requested for this unit. Wait a few minutes and try again.");
        }
        if (!response.ok) throw new Error("Sign-in help is temporarily unavailable. Try again soon.");
        const result = await response.json();
        if (!controller.signal.aborted) return result;
    } catch (error) {
        if (!controller.signal.aborted) {
            recoveryStatus(error instanceof TypeError ? "Could not connect. Check your connection and try again." : error.message, true);
        }
    } finally {
        if (recoveryRequest === controller) recoveryRequest = null;
    }
}

$("openRecovery").onclick = async () => {
    if (!ownerToken) return;
    showWorkspace("managerRecovery");
    const panel = $("managerRecovery");
    if (!panel.hidden) {
        $("managerRecoveryHeading").focus({preventScroll: true});
        return;
    }
    panel.hidden = false;
    $("openRecovery").setAttribute("aria-expanded", "true");
    panel.scrollIntoView({block: "start"});
    $("managerRecoveryHeading").focus({preventScroll: true});
    recoveryStatus("Loading active tenant accounts...");
    const result = await requestRecovery();
    if (!result || panel.hidden) return;
    const unit = $("recoveryUnit");
    for (const account of result.accounts) unit.append(option(account.tenant_id, "Unit " + account.unit));
    unit.disabled = result.accounts.length === 0;
    recoveryStatus(unit.disabled ? "There are no active tenant accounts." : "");
};

$("closeRecovery").onclick = () => {
    returnToQueue();
    $("openRecovery").focus();
};

$("recoveryUnit").onchange = () => {
    clearRecoveryCode();
    recoveryStatus("");
    $("createRecoveryCode").disabled = !$("recoveryUnit").value;
};

$("managerRecoveryForm").onsubmit = async event => {
    event.preventDefault();
    const unit = $("recoveryUnit");
    const tenantId = unit.value;
    if (!ownerToken || !tenantId || recoveryRequest) return;
    const label = unit.selectedOptions[0].textContent;
    clearRecoveryCode();
    recoveryStatus("Creating recovery code...");
    unit.disabled = true;
    $("createRecoveryCode").disabled = true;
    const result = await requestRecovery({tenant_id: tenantId});
    if ($("managerRecovery").hidden || unit.value !== tenantId) return;
    unit.disabled = false;
    $("createRecoveryCode").disabled = false;
    if (!result) return;
    const milliseconds = result.expires_at * 1000 - Date.now();
    if (milliseconds <= 0) {
        recoveryStatus("The code expired. Create another code.", true);
        return;
    }
    $("managerRecoveryCode").value = result.code;
    $("recoveryUnitLabel").textContent = label;
    $("recoveryExpiry").textContent = "Expires " + date(result.expires_at * 1000) + " (Philippine time).";
    $("recoveryDelivery").hidden = false;
    recoveryStatus("Recovery code ready for " + label + ".");
    recoveryExpiryTimer = setTimeout(() => {
        clearRecoveryCode();
        recoveryStatus("The code expired. Create another code if the resident still needs one.");
    }, milliseconds);
};

$("copyRecoveryCode").onclick = async () => {
    const field = $("managerRecoveryCode");
    const code = field.value;
    if (!code) return;
    try {
        await navigator.clipboard.writeText(code);
        if (field.value === code) recoveryStatus("Code copied. Share it privately with the verified resident.");
    } catch {
        if (field.value !== code) return;
        field.focus();
        field.select();
        recoveryStatus("Copy the selected code and share it privately with the verified resident.");
    }
};

window.addEventListener("pagehide", closeManagerRecovery);
$("refreshQueue").onclick = async () => {
    $("refreshQueue").disabled = true;
    try {
        await refreshQueue();
    } catch (error) {
        message(error.message, true);
    } finally {
        $("refreshQueue").disabled = false;
    }
};
for (const id of ["statusFilter", "unitFilter", "categoryFilter"]) $(id).onchange = queueRender;
$("noticeForm").onsubmit=busy($("noticeForm"),async()=>{const n=await api("/manage/notice","PUT",{version:noticeVersion,title:$("noticeHeading").value,message:$("noticeBody").value,active:$("noticeActive").checked},true);noticeVersion=n.version;message("Building notice saved.")});
function applyConfig(){ $("buildingName").textContent=config.building_name;$("unitFilter").replaceChildren(option("all","All units"),...config.units.map(u=>option(u,"Unit "+u)));$("categoryFilter").replaceChildren(option("all","All categories"),...config.categories.map(c=>option(c.id,c.en)));if(!isManager){const unit=tenantSession.tenant.unit;$("unit").replaceChildren(option(unit,"Unit "+unit));$("unit").disabled=true;updateTenantIdentity()}if(isManager)configureRefresh();else{translate();showNotice()}$("submitConcern").disabled=!config.intake_available;if(!config.intake_available)message("Management has not enabled concern intake yet.",true)}
async function start(){$("tenantView").hidden=true;$("managerView").hidden=!isManager;$("modeLink").href=isManager?"/tenant":"/manager";$("modeLink").textContent=isManager?"Tenant portal":"Manager";$("portalLink").value=new URL("/tenant",location.origin).href;if(isManager){document.title="Resident Ledger | Manager";$("language").closest("label").hidden=true;return}tenantSession=await tenantAuth("/session");if(!tenantSession?.tenant?.id||!tenantSession?.tenant?.unit||!tenantSession.csrf_token){signInAgain();return}config=await api("/config");applyConfig();$("tenantView").hidden=false;$("property").hidden=false;if(location.hash)await loadTracking(location.href)}
async function tenantAuth(path,method="GET",body){const headers={};if(body!==undefined)headers["Content-Type"]="application/json";if(method!=="GET"&&method!=="HEAD"&&tenantSession?.csrf_token)headers["X-CSRF-Token"]=tenantSession.csrf_token;const r=await fetch("/api/tenant"+path,{method,headers,credentials:"same-origin",cache:"no-store",body:body===undefined?undefined:JSON.stringify(body)});if(!r.ok){if(r.status===401&&path==="/logout")return {};if(r.status===401&&path==="/session")signInAgain();let detail;try{detail=(await r.json()).detail}catch{detail="Request failed"}throw new Error(tenantError(detail, text(["Could not complete the request.", "Hindi natuloy ang request. Subukan ulit."])))}return r.status===204?{}:r.json()}
function updateTenantIdentity(){const t=tenantSession?.tenant;$("tenantIdentity").textContent=t?(language==="fil"?"Naka-sign in: ":"Signed in: ")+t.username+" · Unit "+t.unit:""}
function clearTenantData(){$("property").hidden=true;document.dispatchEvent(new Event("close-vault"));tracked=null;trackingId="";trackingKey="";$("trackingPanel").hidden=true;$("tenantDetail").replaceChildren();$("trackingLink").value="";$("trackingReference").textContent="";$("concernForm").reset();$("replyForm").reset();$("openTrackingForm").reset();resetCredentialForms();$("tenantPasswordPanel").hidden=true;$("changePasswordToggle").setAttribute("aria-expanded","false");$("buildingNotice").hidden=true;$("noticeTitle").textContent="";$("noticeMessage").textContent="";$("noticeTime").textContent="";history.replaceState(null,"","/tenant")}
function signInAgain(){const target=new URL("/tenant/login",location.origin);const p=new URLSearchParams(location.hash.slice(1));if(/^apt_[0-9a-f]{32}$/.test(p.get("ticket")||"")&&/^[A-Za-z0-9_-]{32,128}$/.test(p.get("key")||""))target.hash=new URLSearchParams({ticket:p.get("ticket"),key:p.get("key")}).toString();clearTenantData();tenantSession=null;$("tenantIdentity").textContent="";$("tenantView").hidden=true;location.replace(target.href)}
$("tenantLogout").onclick=async()=>{const button=$("tenantLogout");button.disabled=true;try{await tenantAuth("/logout","POST");clearTenantData();tenantSession=null;$("tenantIdentity").textContent="";$("tenantView").hidden=true;location.replace(new URL("/tenant/login",location.origin).href)}catch(error){clearTenantData();message(language==="fil"?"Hindi makumpleto ang sign out. Subukan muli.":"Sign out could not be completed. Please try again.",true)}finally{button.disabled=false}};
function resetCredentialForms() {
    $("tenantUsernameForm").reset();
    $("tenantPasswordForm").reset();
    $("tenantCredentialChoice").value = "password";
    $("tenantUsernameForm").hidden = true;
    $("tenantPasswordForm").hidden = false;
}
$("changePasswordToggle").onclick = () => {
    const panel = $("tenantPasswordPanel");
    resetCredentialForms();
    panel.hidden = !panel.hidden;
    $("changePasswordToggle").setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) $("tenantCredentialChoice").focus();
};
$("cancelPasswordChange").onclick = () => { resetCredentialForms(); $("tenantPasswordPanel").hidden = true; $("changePasswordToggle").setAttribute("aria-expanded", "false"); };
$("tenantCredentialChoice").onchange = () => {
    const username = $("tenantCredentialChoice").value === "username";
    $("tenantPasswordForm").reset();
    $("tenantUsernameForm").reset();
    $("tenantPasswordForm").hidden = username;
    $("tenantUsernameForm").hidden = !username;
};
$("tenantUsernameForm").onsubmit = busy($("tenantUsernameForm"), async () => {
    tenantSession = await tenantAuth("/username", "POST", {
        current_password: $("tenantUsernamePassword").value, new_username: $("tenantNewUsername").value,
    });
    resetCredentialForms();
    $("tenantPasswordPanel").hidden = true; $("changePasswordToggle").setAttribute("aria-expanded", "false");
    updateTenantIdentity();
    message(text(["Username changed. Use your new username next time you sign in.", "Napalitan na ang username. Gamitin ang bagong username sa susunod na pag-sign in."]));
});
$("tenantPasswordForm").onsubmit=busy($("tenantPasswordForm"),async()=>{if($("tenantNewPassword").value!==$("tenantRepeatPassword").value)throw new Error(language==="fil"?"Hindi magkapareho ang mga bagong password.":"The new passwords do not match.");const result=await tenantAuth("/password","POST",{current_password:$("tenantCurrentPassword").value,new_password:$("tenantNewPassword").value});tenantSession=result;$("tenantPasswordForm").reset();$("tenantPasswordPanel").hidden=true;updateTenantIdentity();message(language==="fil"?"Napalitan ang password. Naka-sign in pa rin kayo.":"Password changed. You are still signed in.")});
start().catch(e=>message(e.message,true));
function refreshDescription(){const seconds=config?.manager_refresh_seconds??30;return seconds===0?"manual refresh":"refreshes every "+seconds+" seconds while open"}
function configureRefresh(){clearInterval(refreshTimer);const seconds=config?.manager_refresh_seconds??30;if(seconds>0)refreshTimer=setInterval(()=>{if(ownerToken&&!document.hidden&&!$("managerContent").hidden)refreshQueue().catch(e=>message(e.message,true))},seconds*1000)}

// Manager rent ledger. Data and the pending payment ID are discarded on lock.
const rentPrice = new Intl.NumberFormat("en-PH", {style: "currency", currency: "PHP"});
const rentLabels = {scheduled: "Scheduled", due_today: "Due today", overdue: "Overdue", paid: "Paid"};
let rentGeneration = 0;
let rentBusy = false;
let rentList = null;
let rentDetail = null;
let editingRent = false;
let pendingRentPayment = null;

function rentMoney(centavos) {
    return rentPrice.format(centavos / 100);
}

function rentCentavos(value) {
    const parts = /^(\d{1,8})(?:\.(\d{1,2}))?$/.exec(value.trim());
    if (!parts) throw new Error("Enter an amount in pesos, with up to two decimal places.");
    const cents = Number(parts[1]) * 100 + Number((parts[2] || "").padEnd(2, "0"));
    if (cents <= 0 || cents > 1_000_000_000) throw new Error("Enter an amount from PHP 0.01 to PHP 10,000,000.00.");
    return cents;
}

function clearRentDetail() {
    rentDetail = null;
    $("rentDetails").replaceChildren();
    $("rentTerms").reset();
    $("rentTerms").hidden = true;
    for (const field of ["rate", "start", "firstDue"]) $("rentTerms").elements[field].readOnly = false;
    $("rentPayment").reset();
    $("rentPayment").elements.due.replaceChildren();
    $("rentPayment").hidden = true;
}

function closeRentTracker() {
    rentGeneration += 1;
    rentBusy = false;
    rentList = null;
    pendingRentPayment = null;
    clearRentDetail();
    for (const id of ["rentUnit", "rentLease"]) $(id).replaceChildren();
    $("rentMessage").replaceChildren();
    $("rentTracker").hidden = true;
    $("openRent").setAttribute("aria-expanded", "false");
}

function rentStatus(status, error = false) {
    const target = $("rentMessage");
    target.replaceChildren();
    if (status) target.append(node("p", status, error ? "message error" : "message"));
}

async function rentRequest(path, method = "GET", body, generation = rentGeneration) {
    const headers = {"X-Admin-Token": ownerToken};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch("/api/apartments/manage/rent" + path, {
        method, headers, credentials: "same-origin", cache: "no-store",
        body: body === undefined ? undefined : JSON.stringify(body)
    });
    if (generation !== rentGeneration) return null;
    if (response.status === 401) {
        lockManager();
        return null;
    }
    const data = await response.json();
    if (generation !== rentGeneration) return null;
    if (!response.ok) {
        const label = Array.isArray(data.detail) ? data.detail[0]?.msg : data.detail;
        throw new Error(typeof label === "string" ? label : "The rent tracker request failed.");
    }
    return data;
}

async function rentAction(action) {
    if (rentBusy || !ownerToken || $("rentTracker").hidden) return;
    const generation = rentGeneration;
    rentBusy = true;
    const buttons = Array.from($("rentTracker").querySelectorAll("button, select"))
        .filter(control => control.id !== "closeRent");
    buttons.forEach(button => { button.disabled = true; });
    rentStatus("");
    try {
        await action(generation);
    } catch (error) {
        if (generation === rentGeneration) rentStatus(error.message, true);
    } finally {
        if (generation === rentGeneration) {
            rentBusy = false;
            buttons.forEach(button => { button.disabled = false; });
        }
    }
}

async function refreshRentLeases(unit, leaseId, generation) {
    const data = await rentRequest("", "GET", undefined, generation);
    if (!data) return;
    rentList = data;
    $("rentUnit").replaceChildren(...data.units.map(item => option(item, "Unit " + item)));
    $("rentUnit").value = data.units.includes(unit) ? unit : data.units[0];
    await selectRentUnit(leaseId, generation);
}

async function selectRentUnit(leaseId, generation) {
    const leases = rentList.leases.filter(lease => lease.unit === $("rentUnit").value);
    const select = $("rentLease");
    select.replaceChildren(...leases.map(lease => option(lease.id,
        lease.start_date + " to " + lease.end_date + " · " + rentMoney(lease.monthly_centavos))));
    if (!leases.length) {
        select.append(option("", "No contracts for this unit"));
        clearRentDetail();
        rentStatus("Add a contract to begin tracking monthly rent for this unit.");
        return;
    }
    select.value = leases.some(lease => lease.id === leaseId) ? leaseId : leases[0].id;
    await loadRentDetail(generation);
}

async function loadRentDetail(generation) {
    clearRentDetail();
    const id = $("rentLease").value;
    if (!id) return;
    const data = await rentRequest("/" + encodeURIComponent(id), "GET", undefined, generation);
    if (data) showRentDetail(data);
}

function showRentDetail(data) {
    clearRentDetail();
    rentDetail = data;
    const detailBox = $("rentDetails");
    const lease = data.lease;
    const edit = node("button", "Edit contract", "secondary");
    edit.type = "button";
    edit.onclick = () => openRentTerms(true);
    detailBox.append(node("p", "Unit " + lease.unit + " · " + rentMoney(lease.monthly_centavos) +
        " monthly · " + lease.start_date + " to " + lease.end_date), edit, node("h3", "Payment timeline"));
    const table = node("table", undefined, "rent-table");
    const headings = table.createTHead().insertRow();
    ["Due date", "Rent due", "Paid", "Status", "Payment history"].forEach(label => {
        const header = node("th", label);
        header.scope = "col";
        headings.append(header);
    });
    const body = table.createTBody();
    for (const period of data.timeline) {
        const row = body.insertRow();
        const partial = period.paid_centavos > 0 && period.status !== "paid";
        const cellValues = [
            period.due_date, rentMoney(period.amount_centavos), rentMoney(period.paid_centavos),
            rentLabels[period.status] + (partial ? " · Partially paid" : ""),
            period.payments.map(payment => payment.paid_on + " · " + rentMoney(payment.amount_centavos)).join("\n") || "—"
        ];
        cellValues.forEach((value, index) => {
            const cell = row.insertCell();
            if (index === 3) cell.append(node("span", value, "tag " + period.status));
            else cell.textContent = value;
        });
    }
    const scroll = node("div", undefined, "rent-table-scroll");
    scroll.tabIndex = 0;
    scroll.setAttribute("role", "region");
    scroll.setAttribute("aria-label", "Payment timeline");
    scroll.append(table);
    detailBox.append(scroll);
    const outstanding = data.timeline.filter(period => period.status !== "paid");
    const payment = $("rentPayment");
    if (outstanding.length) {
        payment.elements.due.replaceChildren(...outstanding.map(period => option(period.due_date,
            period.due_date + " · " + rentMoney(period.amount_centavos - period.paid_centavos) + " remaining")));
        payment.elements.paidOn.value = rentList.today;
        payment.elements.paidOn.max = rentList.today;
        payment.hidden = false;
    }
}

function openRentTerms(edit) {
    if (rentBusy || !rentList?.units.length) return;
    editingRent = edit;
    const form = $("rentTerms");
    const lease = edit ? rentDetail.lease : null;
    const locked = edit && rentDetail.timeline.some(period => period.paid_centavos > 0);
    form.reset();
    $("rentTermsTitle").textContent = (edit ? "Edit contract for " : "New contract for ") +
        "Unit " + $("rentUnit").value;
    form.elements.rate.value = lease ? (lease.monthly_centavos / 100).toFixed(2) : "";
    form.elements.start.value = lease?.start_date || "";
    form.elements.end.value = lease?.end_date || "";
    form.elements.firstDue.value = lease?.first_due_date || "";
    for (const name of ["rate", "start", "firstDue"]) form.elements[name].readOnly = locked;
    form.hidden = false;
    $("rentPayment").hidden = true;
    if (locked) rentStatus("Rent, contract start and first due date are locked once payments are recorded.");
    form.elements[locked ? "end" : "rate"].focus();
}

$("openRent").onclick = () => {
    if (!ownerToken) return;
    showWorkspace("rentTracker");
    if ($("rentTracker").hidden) {
        $("rentTracker").hidden = false;
        $("openRent").setAttribute("aria-expanded", "true");
        rentAction(generation => refreshRentLeases("", "", generation));
    }
    $("rentTracker").scrollIntoView({block: "start"});
    $("rentHeading").focus({preventScroll: true});
};
$("closeRent").onclick = () => { returnToQueue(); $("openRent").focus(); };
$("rentUnit").onchange = () => rentAction(generation => selectRentUnit("", generation));
$("rentLease").onchange = () => rentAction(loadRentDetail);
$("newRentLease").onclick = () => openRentTerms(false);
$("cancelRentTerms").onclick = () => {
    $("rentTerms").hidden = true;
    if (rentDetail?.timeline.some(period => period.status !== "paid")) $("rentPayment").hidden = false;
    rentStatus("");
};

$("rentTerms").onsubmit = event => {
    event.preventDefault();
    const form = event.currentTarget;
    rentAction(async generation => {
        const terms = {
            monthly_centavos: rentCentavos(form.elements.rate.value),
            start_date: form.elements.start.value,
            end_date: form.elements.end.value,
            first_due_date: form.elements.firstDue.value
        };
        const lease = editingRent ? rentDetail.lease : null;
        const unit = $("rentUnit").value;
        const result = lease
            ? await rentRequest("/" + encodeURIComponent(lease.id), "PATCH", {...terms, expected_version: lease.version}, generation)
            : await rentRequest("", "POST", {...terms, unit}, generation);
        if (!result) return;
        await refreshRentLeases(unit, result.lease.id, generation);
        if (generation === rentGeneration) rentStatus("Contract saved.");
    });
};

$("rentPayment").onsubmit = event => {
    event.preventDefault();
    const form = event.currentTarget;
    rentAction(async generation => {
        const lease = rentDetail.lease;
        const payment = {
            due_date: form.elements.due.value,
            paid_on: form.elements.paidOn.value,
            amount_centavos: rentCentavos(form.elements.amount.value)
        };
        const fingerprint = JSON.stringify([lease.id, payment]);
        if (pendingRentPayment?.fingerprint !== fingerprint) {
            pendingRentPayment = {fingerprint, id: crypto.randomUUID()};
        }
        const result = await rentRequest("/" + encodeURIComponent(lease.id) + "/payments", "POST",
            {...payment, expected_version: lease.version, payment_id: pendingRentPayment.id}, generation);
        if (result) {
            pendingRentPayment = null;
            showRentDetail(result);
            rentStatus("Payment recorded.");
        }
    });
};
