"use strict";

let listedTraces = [];
let nextTracePage = null;
let traceListRequest = 0;
let traceDetailRequest = 0;
let overviewCharts = [];
let traceNodes = [];
let selectedSpan = null;
let drawerMode = "pretty";
const traceFilters = {hasReport: false, updatedReport: false};
const statusLabels = {pass: "通过", fail: "失败", review: "待复核", pending_review: "待复核", needs_review: "待复核", error: "错误"};

function traceButton(id) {
    const button = node("button", "查看追踪", "text-indigo-500 underline");
    button.type = "button";
    button.addEventListener("click", () => openLfDrawer(id));
    return button;
}

function tableRow(values) {
    const row = node("tr", null, "border-b border-zinc-500/15");
    for (const value of values) {
        const cell = node("td", null, "py-3 px-4");
        cell.append(value instanceof Node ? value : String(value ?? "—"));
        row.append(cell);
    }
    return row;
}

function emptyRow(message, columns) {
    const row = tableRow([message]);
    row.firstElementChild.colSpan = columns;
    return row;
}

function detailPanel(title, data, markdown = false) {
    const detail = node("details", null, "trace-panel");
    detail.append(node("summary", title));
    if (markdown) detail.append(showMarkdown(node("div", null, "md-prose"), data || ""));
    else appendTraceValue(detail, data, 0);
    return detail;
}

function toggleLfQuickFilter(key) {
    traceFilters[key] = !traceFilters[key];
    $(key === "hasReport" ? "lf-btn-has-report" : "lf-btn-updated-report")
        .setAttribute("aria-pressed", String(traceFilters[key]));
    renderLfTracesTable();
}

function traceMeta(trace) {
    return decodeTraceValue(trace.metadata) || {};
}

function traceDuration(trace) {
    if (trace.endTime && trace.startTime) return Math.max(0, Date.parse(trace.endTime) - Date.parse(trace.startTime));
    if (typeof trace.latency === "number") return Math.round(trace.latency * 1000);
    return null;
}

const milliseconds = value => Number.isFinite(value) ? `${value} ms` : "—";

function traceListStatus(traces, source, shown) {
    const labels = {all:'全部来源',user:'用户操作',evaluation:'评测调用',historical:'历史记录'};
    const matching = traces.filter(trace => source === 'all' || trace.execution_source === source).length;
    return `已加载 ${traces.length} 条追踪；${labels[source] || source} ${matching} 条；当前筛选显示 ${shown} 条。`;
}

function renderLfTracesTable() {
    const query = $("lf-search").value.trim().toLowerCase();
    const entry = $("lf-filter-entry").value;
    const source = $("studio-trace-source").value;
    const population = listedTraces.filter(t => source === "all" || t.execution_source === source);
        const error = t => t.level === "ERROR" || t.execution?.actual?.http_status >= 400;
    const updated = t => traceMeta(t).report_updated || t.execution?.actual?.body?.report_updated;
    $("trace-count").textContent = population.length;
    $("trace-errors").textContent = population.filter(error).length;
    $("trace-slow").textContent = population.filter(t => traceDuration(t) > 15000).length;
    $("trace-updates").textContent = population.filter(updated).length;
    const rows = population.filter(t => {
        const meta = traceMeta(t);
        return [t.name, t.traceId, t.sessionId, meta.report_id, t.input_summary].join(" ").toLowerCase().includes(query)
            && (entry === "all" || (entry === "chat_api" ? /^chat/.test(t.name) : /^report/.test(t.name)))
            && (!traceFilters.hasReport || meta.report_id)
            && (!traceFilters.updatedReport || updated(t))
            && (traceQuick === "all" || traceQuick === "error" && error(t) || traceQuick === "slow" && traceDuration(t) > 15000 || traceQuick === "update" && updated(t));
    });
    $("studio-trace-status").textContent = traceListStatus(listedTraces,source,rows.length);
    $("lf-traces-tbody").replaceChildren(...(rows.length ? rows.map(t => {
        const id = t.traceId || t.id;
        const title = node("button", t.name, "font-semibold text-indigo-500");
        title.onclick = () => openLfDrawer(id);
        const entry = node("div");
        entry.append(title, node("p", (t.execution?.tools || []).join(" · "), "text-xs text-zinc-500"));
        const info = node("div");
        info.append(node("p", t.input_summary || "展开查看本轮输入"), node("p", t.sessionId || id, "text-xs text-zinc-500"));
        const add = node("button", t.in_dataset ? "已加入 · 查看用例" : "加入测试集", "text-indigo-500");
        add.onclick = () => editTraceSample(id);
        const copy = node("button", "复制 ID", "text-xs text-indigo-500");
        copy.onclick = () => navigator.clipboard.writeText(id).then(() => showToast("已复制 Trace ID")).catch(() => showToast(id));
        info.append(copy);
        return tableRow([(t.execution?.cancelled ? "已取消" : error(t) ? "失败" : t.execution?.actual?.text ? "已完成" : "查看详情") + " · " + milliseconds(traceDuration(t)), entry, info, dateText(t.startTime || t.timestamp), add]);
    }) : [emptyRow(listedTraces.length && !population.length
        ? `已加载 ${listedTraces.length} 条追踪，但没有当前来源的记录。将“来源”切换为“全部”或“评测调用”，或加载更早记录。`
        : "没有符合条件的追踪，请检查搜索、入口或快捷筛选，也可加载更多。", 5)]));
}

function renderTraceOverview() {
    $("lf-kpi-total").textContent = String(listedTraces.length);
    const durations = listedTraces.map(traceDuration).filter(Number.isFinite);
    $("lf-kpi-ttft").textContent = durations.length
        ? milliseconds(Math.round(durations.reduce((sum, value) => sum + value, 0) / durations.length)) : "—";
    $("lf-kpi-tokens").textContent = String(listedTraces.filter(trace => /^chat/.test(trace.name)).length);
    $("lf-kpi-update-rate").textContent = String(listedTraces.filter(trace => /^report/.test(trace.name)).length);
    const groups = new Map();
    const dates = new Map();
    for (const trace of listedTraces) {
        const name = trace.name || "未命名";
        groups.set(name, (groups.get(name) || 0) + 1);
        const time = new Date(trace.startTime || trace.timestamp);
        if (!Number.isNaN(time.valueOf())) {
            const day = time.toLocaleDateString("sv-SE");
            dates.set(day, (dates.get(day) || 0) + 1);
        }
    }
    renderOverviewCharts([...dates].sort(([a], [b]) => a.localeCompare(b)), [...groups].sort((a, b) => b[1] - a[1]));
}

function renderOverviewCharts(days, groups) {
    overviewCharts.forEach(chart => chart.destroy());
    overviewCharts = [];
    const trend = $("lfTrendChart");
    const scenarios = $("lfScenarioChart");
    const legend = $("lf-scenario-legend");
    const colors = ["#6366f1", "#0ea5e9", "#10b981", "#f59e0b", "#e879f9", "#f43f5e", "#94a3b8"];
    const describe = (items) => items.map(([label, count]) => `${label} ${count} 条`).join("，");
    trend.setAttribute("aria-label", `每日请求量：${describe(days) || "暂无数据"}`);
    scenarios.setAttribute("aria-label", `场景分布：${describe(groups) || "暂无数据"}`);
    legend.replaceChildren(...groups.map(([label, count], index) => {
        const entry = node("li", null, "flex items-center gap-2");
        const swatch = node("span", null, "w-2 h-2 rounded-full");
        swatch.style.backgroundColor = colors[index % colors.length];
        swatch.setAttribute("aria-hidden", "true");
        entry.append(swatch, node("span", `${label} · ${count} 条`));
        return entry;
    }));
    if (!window.Chart) return;

    const dark = document.documentElement.classList.contains("dark");
    const tickColor = dark ? "#a1a1aa" : "#52525b";
    const ticks = {color: tickColor};
    const options = {maintainAspectRatio: false, plugins: {legend: {display: false}}};
    if (days.length) {
        overviewCharts.push(new Chart(trend, {
            type: "line",
            data: {labels: days.map(([day]) => day), datasets: [{
                label: "请求量", data: days.map(([, count]) => count), borderColor: colors[0],
                backgroundColor: "#6366f126", pointBackgroundColor: colors[0], pointRadius: 4, fill: true,
            }]},
            options: {...options, scales: {x: {ticks, grid: {display: false}}, y: {
                beginAtZero: true, ticks: {...ticks, precision: 0}, grid: {color: dark ? "#27272a" : "#e4e4e7"},
            }}},
        }));
    }
    if (groups.length) {
        overviewCharts.push(new Chart(scenarios, {
            type: "doughnut",
            data: {labels: groups.map(([name]) => name), datasets: [{
                data: groups.map(([, count]) => count), borderWidth: 0,
                backgroundColor: groups.map((_, index) => colors[index % colors.length]),
            }]},
            options,
        }));
    }
}

async function loadLfTraces(next = false) {
    const id = ++traceListRequest;
    const status = $("studio-trace-status");
    const overviewStatus = $("studio-overview-status");
    const more = $("studio-overview-more");
    const params = new URLSearchParams(next && nextTracePage ? [nextTracePage] : []);
    if (currentLfTab === "traces") {
        for (const [control, key] of [["studio-trace-name", "name"], ["studio-trace-session", "session_id"]]) {
            if ($(control).value.trim()) params.set(key, $(control).value.trim());
        }
        for (const [control, key] of [["studio-trace-from", "from_time"], ["studio-trace-to", "to_time"]]) {
            if ($(control).value) params.set(key, new Date($(control).value).toISOString());
        }
    }
    status.textContent = "正在读取 Langfuse 追踪…";
    overviewStatus.textContent = status.textContent;
    more.disabled = true;
    try {
        const response = await studioRequest(`${tracesRoot}?${params}`);
        if (id !== traceListRequest) return;
        listedTraces = next ? [...listedTraces, ...response.traces] : response.traces;
        nextTracePage = response.next_cursor ? ["cursor", response.next_cursor] : response.next_page ? ["page", response.next_page] : null;
        $("studio-trace-more").classList.toggle("hidden", !nextTracePage);
        more.classList.toggle("hidden", !nextTracePage);
        $("live-trace-badge").hidden = !listedTraces.length;
        $("live-trace-badge").textContent = String(listedTraces.length);
        status.textContent = `已加载 ${listedTraces.length} 条追踪。`;
        overviewStatus.textContent = listedTraces.length
            ? `按已加载的 ${listedTraces.length} 条追踪统计。` : "暂无可用于统计的追踪。";
        renderLfTracesTable();
        renderTraceOverview();
    } catch (error) {
        if (id !== traceListRequest) return;
        status.textContent = error.message;
        overviewStatus.textContent = error.message;
    } finally {
        if (id === traceListRequest) more.disabled = false;
    }
}

function closeLfDrawer() {
    traceDetailRequest++;
    $("lf-drawer-backdrop").classList.add("hidden");
    $("lf-drawer").classList.add("hidden");
    $("lf-drawer").classList.remove("flex");
}

async function openLfDrawer(id) {
    if (!/^[a-f0-9]{32}$/i.test(id?.trim() || "")) return showToast("请输入有效的 Trace ID。");
    id = id.trim();
    activeDrawerTrace = id;
    const request = ++traceDetailRequest;
    $("lf-drawer-backdrop").classList.remove("hidden");
    $("lf-drawer").classList.remove("hidden");
    $("lf-drawer").classList.add("flex");
    traceNodes = [];
    selectedSpan = null;
    $("drawer-trace-name").textContent = id;
    for (const key of ["drawer-session-id", "drawer-latency", "drawer-ttft", "drawer-tokens"]) {
        $(key).textContent = "—";
    }
    renderDrawerNode();
    const waterfall = $("drawer-waterfall");
    waterfall.textContent = "正在读取调用树…";
    try {
        const result = await studioRequest(`${tracesRoot}/${id}`);
        if (request !== traceDetailRequest) return;
        traceNodes = result.observations || [];
        const root = result.trace || traceNodes.find(span => !span.parentObservationId) || {};
        $("drawer-trace-name").textContent = root.name || id;
        $("drawer-session-id").textContent = root.sessionId || "—";
        $("drawer-latency").textContent = milliseconds(traceDuration(root));
        const generations = traceNodes.filter(span => span.type === "GENERATION");
        const first = generations.find(span => span.completionStartTime);
        $("drawer-ttft").textContent = milliseconds(first && Date.parse(first.completionStartTime) - Date.parse(root.startTime));
        const usage = generations.map(span => span.usageDetails?.total ?? span.totalUsage ?? span.usage?.total).filter(Number.isFinite);
        $("drawer-tokens").textContent = usage.length ? usage.reduce((total, value) => total + value, 0) : "—";
        const snapshot = await studioRequest("/workbench/samples/" + id).catch(() => null);
        if (request !== traceDetailRequest) return;
        $("studio-execution-result").replaceChildren();
        if (snapshot) {
            $("studio-execution-result").append(node("h3", "本轮最终结果"));
            showMarkdown($("studio-execution-result"), snapshot.execution.actual.text || "本轮没有正文输出。");
            if (snapshot.execution.final_report) {
                $("studio-execution-result").append(detailPanel(
                    "已保存 v" + snapshot.execution.final_report.version, snapshot.execution.final_report.draft, true));
            }
        }
        const chunks = traceNodes.filter(n => n.name === "search_knowledge_base_tool").flatMap(n => decodeTraceValue(n.output)?.top_k_chunks || []);
        $("studio-rag-evidence").replaceChildren(...chunks.map(c => detailPanel(c.chunk_id || "检索证据", c.text || c, typeof c.text === "string")));
        selectDrawerSpan(traceNodes[0]?.id);
    } catch (error) {
        if (request === traceDetailRequest) waterfall.textContent = error.message;
    }
}

function selectDrawerSpan(id) {
    selectedSpan = traceNodes.find(span => span.id === id);
    const spans = [...traceNodes].sort((a, b) => String(a.startTime).localeCompare(String(b.startTime)));
    const parentIds = new Set(spans.map(span => span.id));
    const seen = new Set();
    const tree = $("drawer-waterfall");
    tree.replaceChildren();
    function add(span, depth) {
        if (seen.has(span.id)) return;
        seen.add(span.id);
        const button = node("button", null, `block text-left p-2 rounded-lg border border-zinc-500/30 ${span.id === id ? "bg-indigo-500/15" : ""}`);
        button.style.marginLeft = `${Math.min(depth, 8) * 12}px`;
        button.append(node("strong", `${span.name || span.type} · ${milliseconds(traceDuration(span))}`),
            node("div", traceSummary(span.input, span.output), "text-xs text-zinc-500 break-words"));
        button.addEventListener("click", () => selectDrawerSpan(span.id));
        const track = node("div", null, "h-1.5 mt-1 rounded-full bg-zinc-800 relative");
        const bar = node("div", null, "h-1.5 rounded-full bg-indigo-500");
        const start = Math.min(...spans.map(n => Date.parse(n.startTime)).filter(Number.isFinite));
        const end = Math.max(...spans.map(n => Date.parse(n.endTime || n.startTime)).filter(Number.isFinite));
        bar.style.marginLeft = Math.max(0, (Date.parse(span.startTime) - start) / Math.max(1, end - start) * 100) + "%";
        bar.style.width = Math.min(100, Math.max(1, (traceDuration(span) || 0) / Math.max(1, end - start) * 100)) + "%";
        track.append(bar);
        button.append(track);
        tree.append(button);
        for (const child of spans) if (child.parentObservationId === span.id) add(child, depth + 1);
    }
    for (const span of spans) if (!parentIds.has(span.parentObservationId)) add(span, 0);
    for (const span of spans) add(span, 0);
    if (!spans.length) tree.textContent = "暂无调用节点。";
    renderDrawerNode();
}

function setDrawerViewMode(mode) {
    drawerMode = mode;
    renderDrawerNode();
}

function renderDrawerNode() {
    const span = selectedSpan;
    $("drawer-node-type").textContent = span?.type || "—";
    $("drawer-node-name").textContent = span?.name || "—";
    $("drawer-node-timing").textContent = milliseconds(span && traceDuration(span));
    for (const mode of ["pretty", "raw"]) $("btn-mode-" + mode).setAttribute("aria-pressed", String(drawerMode === mode));
    for (const [key, field] of [["meta", "metadata"], ["input", "input"], ["output", "output"]]) {
        const target = $("drawer-node-" + key);
        target.replaceChildren();
        const value = span?.[field];
        if (drawerMode === "raw") target.append(node("pre", JSON.stringify(value, null, 2) ?? "未记录内容", "trace-text"));
        else if (value == null) target.textContent = "未记录内容";
        else appendTraceValue(target, value, 0, key !== "meta");
    }
}

async function loadAgentDefinition() {
    const prompt = $("lf-system-prompt-preview");
    prompt.textContent = "正在读取运行配置…";
    try {
        const definition = await studioRequest("/workbench/agent-definition");
        prompt.textContent = definition.system_prompt;
        $("lf-tool-schema-preview").textContent = JSON.stringify({update_report:definition.update_report,
            report_agents:definition.report_agents}, null, 2);
    } catch (error) {
        prompt.textContent = error.message;
    }
}

document.addEventListener("DOMContentLoaded", () => {
    $("studio-trace-filters").addEventListener("submit", event => {
        event.preventDefault();
        void loadLfTraces();
    });
    const route = ({tasks: "upstream", evaluation: "langfuse", traces: "langfuse"})[location.hash.slice(1)];
    if (location.hash === "#traces") currentLfTab = "traces";
    switchTopView(route || "workspace");
    updateChatLayout();
    renderChatMessages();
    cycleSampleDetectionJson();

    $("studio-detection-file").addEventListener("change", async event => {
        const selected = event.target.files[0];
        if (!selected) return;
        try {
            const data = JSON.parse(await selected.text());
            $("report-json-input").value = JSON.stringify(data, null, 2);
        } catch (error) { showToast(`读取检测 JSON 失败：${error.message}`); }
        finally { event.target.value = ""; }
    });
    document.addEventListener("keydown", event => {
        if (event.key !== "Escape") return;
        closeReportModal();
        closeLfDrawer();
    });
});
