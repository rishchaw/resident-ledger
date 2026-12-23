/* The dashboard owns the current session. Private files and chat stay out of browser storage. */
(() => {
    "use strict";
    let view = 0;
    let pending = new AbortController();
    const root = $(isManager ? "managerDocuments" : "tenantDocuments");
    const toggle = $(isManager ? "openManagerDocuments" : "openTenantDocuments");
    const label = (en, fil) => (!isManager && language === "fil" ? fil : en);
    const fileTypes = {pdf: "application/pdf", png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg"};

    function close() {
        view++;
        pending.abort();
        pending = new AbortController();
        root.replaceChildren();
        root.hidden = true;
        toggle.setAttribute("aria-expanded", "false");
        if (!isManager) tenantTool("jumpToReport");
    }
    document.addEventListener("close-vault", close);

    async function request(path, method = "GET", data, headers = {}, binary = false) {
        const active = view;
        if (isManager) headers["X-Admin-Token"] = ownerToken;
        else if (method !== "GET") headers["X-CSRF-Token"] = tenantSession?.csrf_token || "";
        const response = await fetch("/api/apartments/" + path, {
            method, headers, body: data, signal: pending.signal, credentials: "same-origin",
            cache: "no-store", redirect: "error", referrerPolicy: "no-referrer"
        });
        if (active !== view) throw new DOMException("Closed", "AbortError");
        if (response.status === 401) {
            if (isManager) lockManager(); else signInAgain();
            throw new DOMException("Closed", "AbortError");
        }
        if (!response.ok) throw new Error((await response.json()).detail || "Request failed.");
        const result = binary ? await response.blob() : response.status === 204 ? null : await response.json();
        if (active !== view) throw new DOMException("Closed", "AbortError");
        return result;
    }

    function button(title, action, kind = "secondary") {
        const item = node("button", title, kind);
        item.type = "button";
        item.onclick = () => run(item, action);
        return item;
    }

    async function run(item, action) {
        const active = view;
        item.disabled = true;
        try {
            await action();
        } catch (error) {
            if (active === view && error.name !== "AbortError") feedback(error.message);
        } finally {
            item.disabled = false;
        }
    }

    function feedback(value) {
        const target = root.querySelector("[role=status]");
        if (target) target.textContent = value;
    }

    function field(title, input) {
        const item = node("label", title);
        input.setAttribute("aria-label", title);
        item.append(input);
        return item;
    }

    function json(path, data) {
        return request(path, "POST", JSON.stringify(data), {"Content-Type": "application/json"});
    }

    const unitPath = unit => "manage/documents/unit/" + encodeURIComponent(unit);

    async function download(doc) {
        const path = isManager ? unitPath(doc.unit) + "/file/" + doc.id : "documents/" + doc.id;
        const blob = await request(path, "GET", undefined, {}, true);
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = doc.filename || doc.title;
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    function filePanel(box, documents, unit, occupancy, reload, summarize) {
        box.append(node("h3", isManager ? "Files for Unit " + unit : label("Files", "Mga file")));
        if (occupancy) {
            const file = document.createElement("input");
            file.type = "file";
            file.accept = ".pdf,.jpeg,.jpg,.png";
            const share = document.createElement("input");
            share.type = "checkbox";
            box.append(field(label("Choose a PDF, JPG or PNG, up to 3 MiB", "Pumili ng PDF, JPG o PNG, hanggang 3 MiB"), file));
            box.append(node("p", label("PDFs can have up to 8 pages. Use a clear scan or a static export.",
                "Hanggang 8 pahina ang PDF. Gumamit ng malinaw na scan o static na PDF."), "fine"));
            if (isManager) box.append(field("Share this file with the current tenant", share));
            box.append(button(label("Upload scan", "I-upload ang scan"), async () => {
                const selected = file.files[0];
                if (!selected) throw new Error(label("Choose a scan first.", "Pumili muna ng scan."));
                const type = fileTypes[selected.name.split(".").pop().toLowerCase()];
                if (!type || selected.size === 0 || selected.size > 3 * 1024 * 1024)
                    throw new Error(label("Choose a PDF, JPG or PNG up to 3 MiB.", "Pumili ng PDF, JPG o PNG na hanggang 3 MiB."));
                const path = isManager ? unitPath(unit) + "/" + encodeURIComponent(occupancy) + "/upload" : "documents";
                feedback(label("Reading and indexing scan…", "Binabasa ang scan para mahanap ito sa search…"));
                await request(path, "POST", selected, {"Content-Type": type, "X-Document-Name": encodeURIComponent(selected.name),
                    "X-Share-With-Tenant": String(isManager && share.checked)});
                await reload();
                feedback(label("Document saved and searchable.", "Na-save na ang dokumento at makikita na ito sa search ng manager."));
            }, "primary"));
        }
        if (!documents.length) box.append(node("p", label("No documents on file.", "Wala pang dokumento."), "empty"));
        for (const doc of documents) {
            const row = node("div", undefined, "update");
            row.append(node("strong", doc.filename));
            const info = [doc.uploaded_by === "tenant" ? label("Uploaded by tenant", "Mula sa tenant") : label("Uploaded by management", "Mula sa management")];
            if (doc.status === "moved_out") info.push("Moved out " + doc.moved_out_on);
            if (isManager && doc.uploaded_by === "manager") info.push(doc.shared_with_tenant ? "Shared with tenant" : "Manager only");
            row.append(node("p", info.join(" · ")), button(label("Download", "I-download"), () => download(doc)));
            if (summarize) row.append(button("Summarize", () => summarize(doc)));
            if (isManager || doc.uploaded_by === "tenant") {
                row.append(button(label("Remove", "Alisin"), async () => {
                    if (!window.confirm(label("Permanently remove this scan and its searchable text?", "Alisin nang permanente ang scan at kopya nito sa search?"))) return;
                    const path = isManager ? unitPath(unit) + "/file/" + doc.id : "documents/" + doc.id;
                    await request(path, "DELETE");
                    await reload();
                    feedback(label("Document removed.", "Naalis na ang dokumento."));
                }, "secondary danger"));
            }
            box.append(row);
        }
    }

    function chat(box, units, provider) {
        box.append(node("h3", "Ask about tenant documents"));
        const scope = document.createElement("select");
        scope.append(option("", "All units"), ...units.map(u => option(u, "Unit " + u)));
        const status = document.createElement("select");
        status.append(option("all", "All tenancies"), option("active", "Current tenants"), option("moved_out", "Moved-out tenants"));
        const question = document.createElement("textarea");
        question.rows = 2;
        question.maxLength = 500;
        question.placeholder = "When does the lease for Unit 1A expire?";
        const filters = node("div", undefined, "filters");
        filters.append(field("Search units", scope), field("Tenancy status", status));
        box.append(filters, field("Question", question));
        const generate = document.createElement("input");
        generate.type = "checkbox";
        if (provider) box.append(field("Send the question and selected excerpts to " + provider + " for a cited summary", generate));
        const answer = document.createElement("div");
        answer.setAttribute("aria-live", "polite");
        const ask = button("Ask", () => search(), "primary");
        const list = button("List documents", () => {
            question.value = "What documents do I have?";
            generate.checked = false;
            return search();
        });
        const controls = node("div", undefined, "actions");
        controls.append(ask, list);
        box.append(node("p", "Ask about a clause or type a filename, such as “What is lease.jpg about?” Each question starts a new search.", "fine"), controls, answer);

        let revision = 0;
        function invalidate() {
            revision++;
            answer.replaceChildren();
            generate.checked = false;
        }
        scope.onchange = status.onchange = question.oninput = invalidate;

        async function summarize(doc) {
            scope.value = doc.unit;
            status.value = doc.status;
            question.value = "What is " + doc.title + " about?";
            generate.checked = false;
            box.scrollIntoView({block: "start"});
            // Select by ID even when several uploads have the same filename.
            await search(doc.id);
        }

        async function search(documentId) {
            const current = ++revision;
            answer.replaceChildren();
            if (question.value.trim().length < 3) {
                question.focus();
                answer.append(node("p", "Enter a question or select List documents.", "fine"));
                return;
            }
            const payload = {
                question: documentId ? "Summarize this document" : question.value.trim(),
                document_id: documentId, unit: scope.value || null, status: status.value, generate: generate.checked
            };
            generate.checked = false;
            answer.append(node("p", "Searching documents…", "fine"));
            let result;
            try {
                result = await json("manage/documents/ask", payload);
            } catch (error) {
                if (current === revision && error.name !== "AbortError") {
                    answer.replaceChildren(node("p", error.message, "message error"));
                }
                return;
            }
            if (revision !== current || !answer.isConnected) return;
            answer.replaceChildren();
            if (result.mode !== "extractive") answer.append(node("p", result.answer));
            if (result.mode === "inventory") {
                for (const doc of result.documents) {
                    const row = node("div", undefined, "update");
                    const tenancy = doc.status === "moved_out" ? "Moved out" : "Current tenant";
                    row.append(node("strong", doc.title), node("p", "Unit " + doc.unit + " · " + tenancy + " · " + date(doc.uploaded_at)),
                        button("Summarize", () => summarize(doc)), button("Download", () => download(doc)));
                    answer.append(row);
                }
                return;
            }
            if (result.documents_in_scope) {
                const checked = result.documents_checked;
                const scopeNote = checked < result.documents_in_scope ? " Narrow the unit or enter an exact filename to focus the search." : "";
                answer.append(node("p", "Read " + checked + " of " + result.documents_in_scope + " files in scope." + scopeNote, "fine"));
            }
            if (result.generation_notice) answer.append(node("small", result.generation_notice));
            for (const [index, source] of result.sources.entries()) {
                const title = "[" + (index + 1) + "] " + source.title + " · Unit " + source.unit + " · p. " + source.page
                    + (source.status === "moved_out" ? " · Moved out" : " · Current tenant");
                const citation = node("div", undefined, "update");
                citation.append(node("blockquote", source.quote), button(title, () => download(source)));
                answer.append(citation);
            }
        }
        return summarize;
    }

    async function open() {
        close();
        root.hidden = false;
        toggle.setAttribute("aria-expanded", "true");
        const heading = node(isManager ? "h2" : "h3", isManager ? "Tenant documents" : label("Document library", "Mga naka-save na dokumento"));
        const notice = document.createElement("p");
        notice.setAttribute("role", "status");
        const bar = node("div", undefined, "section-head");
        heading.tabIndex = -1;
        bar.append(heading, button(label("Close", "Isara"), () => {
            if (isManager) returnToQueue();
            else close();
            toggle.focus();
        }));
        root.append(bar, notice);
        if (!isManager) tenantTool("openTenantDocuments");
        heading.focus({preventScroll: true});
        root.scrollIntoView({block: "start"});
        feedback(label("Loading documents…", "Kinukuha ang mga dokumento…"));
        const library = document.createElement("section");
        root.append(library);
        if (!isManager) {
            async function loadTenant() {
                const data = await request("documents");
                feedback("");
                library.replaceChildren();
                filePanel(library, data.documents, tenantSession.tenant.unit, true, loadTenant);
            }
            await loadTenant();
            return;
        }
        const directory = await request("manage/documents");
        const unit = document.createElement("select");
        unit.id = "documentUnit";
        unit.append(...directory.units.map(u => option(u, "Unit " + u)));
        const picker = node("div", undefined, "document-picker");
        picker.append(field("Tenant unit", unit), button("Search documents", () => {
            assistant.scrollIntoView({block: "start"});
            assistant.querySelector("textarea")?.focus({preventScroll: true});
        }));
        root.insertBefore(picker, library);
        const assistant = node("section", undefined, "document-search");
        const endTenancy = node("div");
        root.append(assistant, endTenancy);
        let selection = 0;
        async function loadManager() {
            const n = ++selection;
            const selected = unit.value;
            library.replaceChildren();
            assistant.replaceChildren();
            endTenancy.replaceChildren();
            const data = await request(unitPath(selected));
            if (n !== selection) return;
            feedback("");
            const occupied = data.occupancies.find(o => o.occupancy_id === data.registered_id && o.status === "active");
            const summarize = chat(assistant, directory.units, directory.generation);
            filePanel(library, data.documents, selected, data.login_active && occupied?.occupancy_id, loadManager, summarize);
            if (data.may_archive) {
                const day = document.createElement("input");
                day.type = "date";
                const archive = node("div", undefined, "move-out");
                archive.append(node("h3", "End tenancy"), node("p", "Recording a move-out ends this tenant’s access. Their files remain manager-only until the retention period ends.", "fine"));
                archive.append(field("Actual move-out date", day), button("Record move-out", async () => {
                    if (!day.value) throw new Error("Choose the move-out date.");
                    if (!window.confirm("End access for the current tenant of Unit " + selected + " and start document retention?")) return;
                    await json(unitPath(selected) + "/" + encodeURIComponent(data.registered_id) + "/move-out", {moved_out_on: day.value});
                    await loadManager();
                    feedback("Move-out recorded. Former tenant files are now manager-only.");
                }, "secondary danger"));
                endTenancy.append(archive);
            }
        }
        unit.onchange = () => run(unit, loadManager);
        await loadManager();
    }
    toggle.onclick = () => {
        if (isManager) {
            if (!ownerToken) return;
            if (!root.hidden) return returnToQueue();
            showWorkspace("managerDocuments");
        }
        if (root.hidden) run(toggle, open);
        else close();
    };
    $("language").addEventListener("change", () => { if (!root.hidden) run(toggle, open); });
})();
