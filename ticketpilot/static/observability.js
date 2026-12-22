/* Manager telemetry uses the current deployment's private, same-origin API. */
(() => {
    "use strict";

    if (!isManager) return;
    const panel = $("managerObservability");
    const toggle = $("openObservability");
    const range = $("observabilityRange");
    const refresh = $("refreshObservability");
    const source = $("observabilitySource");
    const windowLabel = $("observabilityWindow");
    const status = $("observabilityStatus");
    const charts = $("observabilityMetrics");
    const clock = new Intl.DateTimeFormat("en-PH", {
        timeZone: "Asia/Manila", dateStyle: "medium", timeStyle: "short"
    });
    const shortClock = new Intl.DateTimeFormat("en-PH", {
        timeZone: "Asia/Manila", month: "short", day: "numeric", hour: "numeric", minute: "2-digit"
    });
    const valueFormat = new Intl.NumberFormat("en-PH", {maximumFractionDigits: 2});
    const axisFormat = new Intl.NumberFormat("en-PH", {notation: "compact", maximumFractionDigits: 1});
    const unitLabels = {ms: " ms", percent: "%", MiB: " MiB", instances: " instances", cores: " cores", seconds: " s"};
    let request = null;
    let plotObserver;

    function showStatus(message = "", error = false) {
        status.textContent = message;
        status.hidden = !message;
        status.className = error ? "message error" : "fine";
    }

    function clearCharts() {
        plotObserver?.disconnect();
        charts.replaceChildren();
        windowLabel.textContent = "";
        windowLabel.hidden = true;
    }

    function close() {
        request?.abort();
        request = null;
        clearCharts();
        showStatus();
        source.textContent = "Service metrics for this deployment";
        range.value = "1h";
        range.disabled = false;
        refresh.disabled = false;
        charts.removeAttribute("aria-busy");
        panel.hidden = true;
        toggle.setAttribute("aria-expanded", "false");
    }

    function formattedValue(value, unit) {
        return valueFormat.format(value) + (unitLabels[unit] || "");
    }

    function drawChart(canvas, points, start, end, period, unit) {
        const width = canvas.clientWidth;
        const height = canvas.clientHeight;
        if (!width || !height || end <= start) return;
        const ratio = Math.max(1, Math.min(window.devicePixelRatio || 1, 3));
        canvas.width = Math.round(width * ratio);
        canvas.height = Math.round(height * ratio);
        const context = canvas.getContext("2d");
        if (!context) return;
        context.scale(ratio, ratio);
        context.font = "11px system-ui";
        const ceiling = Math.max(...points.map(point => point[1]));
        const power = ceiling > 0 ? 10 ** Math.floor(Math.log10(ceiling)) : 1;
        const maximum = Math.max(power, Math.ceil(ceiling / power) * power);
        const axisLabel = value => axisFormat.format(value) + (unit === "percent" ? "%" : "");
        const left = context.measureText(axisLabel(maximum)).width + 10;
        const right = width - 4;
        const top = 10;
        const bottom = height - 10;
        const positionX = seconds => left + (seconds - start) / (end - start) * (right - left);
        const positionY = value => bottom - value / maximum * (bottom - top);

        context.lineWidth = 1;
        context.textBaseline = "middle";
        for (const value of [0, maximum / 2, maximum]) {
            const y = positionY(value);
            context.fillStyle = "#696660";
            context.fillText(axisLabel(value), 0, y);
            context.strokeStyle = "#e6e3dc";
            context.beginPath();
            context.moveTo(left, y);
            context.lineTo(right, y);
            context.stroke();
        }

        context.strokeStyle = "#a76002";
        context.lineWidth = 2.4;
        context.lineCap = "round";
        context.lineJoin = "round";
        context.beginPath();
        for (const [index, [timestamp, value]] of points.entries()) {
            const previous = points[index - 1];
            const x = positionX(timestamp);
            const y = positionY(value);
            if (previous && timestamp - previous[0] <= period * 1.15) context.lineTo(x, y);
            else context.moveTo(x, y);
        }
        context.stroke();

        context.fillStyle = "#a76002";
        for (const [index, [timestamp, value]] of points.entries()) {
            const isolated = (!points[index - 1] || timestamp - points[index - 1][0] > period * 1.15)
                && (!points[index + 1] || points[index + 1][0] - timestamp > period * 1.15);
            if (!isolated && index !== points.length - 1) continue;
            context.beginPath();
            context.arc(positionX(timestamp), positionY(value), 2.5, 0, 2 * Math.PI);
            context.fill();
        }
    }

    function dataTable(label, points, unit) {
        const disclosure = node("details");
        disclosure.append(node("summary", "View samples"));
        disclosure.addEventListener("toggle", () => {
            if (!disclosure.open || disclosure.children.length > 1) return;
            const scroll = node("div", undefined, "observability-samples");
            scroll.tabIndex = 0;
            scroll.setAttribute("role", "region");
            scroll.setAttribute("aria-label", label + " samples");
            const table = node("table");
            table.append(node("caption", label + " samples (Philippine time)", "sr-only"));
            const header = table.createTHead().insertRow();
            for (const text of ["Time", "Value"]) {
                const cell = node("th", text);
                cell.scope = "col";
                header.append(cell);
            }
            const body = table.createTBody();
            for (const [timestamp, value] of points) {
                const row = body.insertRow();
                row.append(node("td", clock.format(timestamp * 1000)), node("td", formattedValue(value, unit)));
            }
            scroll.append(table);
            disclosure.append(scroll);
        });
        return disclosure;
    }

    function metricCard(metric, result) {
        const card = node("article", undefined, "observability-chart");
        card.append(node("h3", metric.label));
        const points = metric.points
            .filter(([timestamp, value]) => Number.isFinite(timestamp) && Number.isFinite(value)
                && timestamp >= result.start && timestamp <= result.end && value >= 0)
            .sort((a, b) => a[0] - b[0]);
        if (!points.length) {
            card.append(node("p", "No samples in this period.", "fine"));
            return card;
        }

        const [timestamp, latest] = points.at(-1);
        const cloud = result.provider !== "local";
        let value = latest;
        let description = (cloud ? "Latest sample at " : "Sampled at ") + clock.format(timestamp * 1000);
        if (metric.summary === "sum") {
            value = points.reduce((total, point) => total + point[1], 0);
            description = "Total from reported samples";
        } else if (metric.summary === "peak") {
            value = points.reduce((peak, point) => Math.max(peak, point[1]), 0);
            description = "Peak reported value";
        }
        card.append(node("strong", formattedValue(value, metric.unit), "observability-value"),
            node("p", description, "fine"));
        if (!cloud) return card;

        const canvas = node("canvas", undefined, "observability-plot");
        canvas.setAttribute("aria-hidden", "true");
        const times = node("div", undefined, "observability-axis");
        times.setAttribute("aria-hidden", "true");
        times.append(node("span", shortClock.format(result.start * 1000)),
            node("span", shortClock.format(result.end * 1000)));
        card.append(canvas, times, dataTable(metric.label, points, metric.unit));
        plotObserver ??= new ResizeObserver(entries => {
            for (const entry of entries) entry.target.redraw();
        });
        canvas.redraw = () => drawChart(canvas, points, result.start, result.end, result.period, metric.unit);
        plotObserver.observe(canvas);
        return card;
    }

    function render(result) {
        const local = result.provider === "local";
        source.textContent = result.source;
        range.disabled = local;
        windowLabel.textContent = local
            ? "Current process snapshot. Refresh to take another reading."
            : "Through " + clock.format(result.end * 1000)
                + " (Philippine time). The provider may take a few minutes to report new samples.";
        windowLabel.hidden = false;
        if (!result.series.length || result.series.every(metric => !metric.points.length)) {
            showStatus("No metrics were reported for this period. Try a wider range or check again later.");
        } else {
            showStatus();
        }
        charts.append(...result.series.map(metric => metricCard(metric, result)));
    }

    async function load() {
        if (!ownerToken || panel.hidden) return;
        request?.abort();
        const active = new AbortController();
        request = active;
        clearCharts();
        refresh.disabled = true;
        charts.setAttribute("aria-busy", "true");
        showStatus("Loading metrics...");
        try {
            const response = await fetch("/api/apartments/manage/observability?window=" + encodeURIComponent(range.value), {
                headers: {"X-Admin-Token": ownerToken},
                signal: active.signal,
                credentials: "same-origin",
                cache: "no-store",
                redirect: "error",
                referrerPolicy: "no-referrer"
            });
            if (request !== active) return;
            if (response.status === 401) {
                lockManager();
                return;
            }
            if (response.status === 429) {
                showStatus("Metrics were checked recently. Wait a moment and try again.", true);
                return;
            }
            if (!response.ok) {
                showStatus("Metrics are temporarily unavailable. Try again in a few minutes.", true);
                return;
            }
            const result = await response.json();
            if (request === active) render(result);
        } catch (error) {
            if (request === active && error.name !== "AbortError") {
                showStatus("Could not load metrics. Check your connection and try again.", true);
            }
        } finally {
            if (request === active) {
                request = null;
                refresh.disabled = false;
                charts.removeAttribute("aria-busy");
            }
        }
    }

    toggle.addEventListener("click", () => {
        if (!ownerToken) return;
        showWorkspace("managerObservability");
        if (panel.hidden) {
            panel.hidden = false;
            toggle.setAttribute("aria-expanded", "true");
            void load();
        }
        panel.scrollIntoView({block: "start"});
        $("observabilityHeading").focus({preventScroll: true});
    });
    $("closeObservability").addEventListener("click", () => {
        returnToQueue();
        toggle.focus();
    });
    refresh.addEventListener("click", load);
    range.addEventListener("change", load);
    document.addEventListener("close-observability", close);
    window.addEventListener("pagehide", close);
})();
