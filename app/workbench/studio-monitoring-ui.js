"use strict";

/* ==================== 1. DASHBOARD 10-DAY INTERACTIVE BRUSH ==================== */
let overviewAllDays = [];
let overviewStartIdx = 0;
let overviewEndIdx = 9;
let overviewInitialized = false;
let overviewTraces = [];
let overviewLoadRequest = 0;
let overviewComplete = false;
let overviewBounds = null;

function buildLastNDays(n = 10) {
    const days = [];
    const now = new Date();
    for (let i = n - 1; i >= 0; i--) {
        const d = new Date(now);
        d.setDate(now.getDate() - i);
        days.push(d.toLocaleDateString("sv-SE"));
    }
    return days;
}

function updateBrushVisuals() {
    const maxIdx = Math.max(1, overviewAllDays.length - 1);
    const sEl = $("overview-range-start");
    const eEl = $("overview-range-end");
    const fill = $("overview-range-fill");
    const label = $("overview-range-label");
    const badge = $("overview-range-badge");
    const ticks = $("overview-range-ticks");
    if (!sEl || !eEl) return;

    sEl.max = String(maxIdx);
    eEl.max = String(maxIdx);
    sEl.value = String(overviewStartIdx);
    eEl.value = String(overviewEndIdx);

    const leftPct = (overviewStartIdx / maxIdx) * 100;
    const rightPct = (overviewEndIdx / maxIdx) * 100;
    if (fill) {
        fill.style.left = leftPct + "%";
        fill.style.width = Math.max(2, rightPct - leftPct) + "%";
    }
    const startDay = overviewAllDays[overviewStartIdx] || "—";
    const endDay = overviewAllDays[overviewEndIdx] || "—";
    const spanDays = overviewEndIdx - overviewStartIdx + 1;
    if (label) label.textContent = `${startDay} ~ ${endDay}（共 ${spanDays} 天）`;
    if (badge) badge.textContent = `${startDay.slice(5)} ~ ${endDay.slice(5)} · ${spanDays}天`;

    if (ticks && overviewAllDays.length) {
        ticks.replaceChildren(...overviewAllDays.map((d, idx) => {
            const sp = node("span", d.slice(5), idx >= overviewStartIdx && idx <= overviewEndIdx ? "text-indigo-300 font-semibold" : "text-slate-500");
            return sp;
        }));
    }

    document.querySelectorAll("#overview-presets button").forEach(btn => {
        const p = Number(btn.getAttribute("data-preset"));
        const active = overviewEndIdx === overviewAllDays.length - 1 && spanDays === p;
        btn.classList.toggle("lf-btn-active", active);
    });
}

function onOverviewRangeInput(which) {
    const sEl = $("overview-range-start");
    const eEl = $("overview-range-end");
    let s = Number(sEl.value);
    let e = Number(eEl.value);
    if (s > e) {
        if (which === "start") { e = s; eEl.value = String(e); }
        else { s = e; sEl.value = String(s); }
    }
    overviewStartIdx = s;
    overviewEndIdx = e;
    renderTraceOverview();
}

function setOverviewPreset(daysCount) {
    if (!overviewAllDays.length) overviewAllDays = buildLastNDays(10);
    overviewEndIdx = overviewAllDays.length - 1;
    overviewStartIdx = Math.max(0, overviewEndIdx - daysCount + 1);
    renderTraceOverview();
}

// Override renderTraceOverview to support 10-day axis + brush-filtered KPIs & Scenario Chart
renderTraceOverview = function() {
    if (!overviewAllDays.length) {
        overviewAllDays = buildLastNDays(10);
        overviewStartIdx = 0;
        overviewEndIdx = overviewAllDays.length - 1;
    }
    const startDay = overviewAllDays[overviewStartIdx];
    const endDay = overviewAllDays[overviewEndIdx];

    // Group all loaded traces by day
    const dayCounts = new Map(overviewAllDays.map(d => [d, 0]));
    const inRangeTraces = [];

    for (const trace of overviewTraces) {
        const time = new Date(trace.startTime || trace.timestamp);
        if (Number.isNaN(time.valueOf())) continue;
        const day = time.toLocaleDateString("sv-SE");
        if (dayCounts.has(day)) dayCounts.set(day, dayCounts.get(day) + 1);
        if (day >= startDay && day <= endDay) {
            inRangeTraces.push(trace);
        }
    }

    // Update 4 KPI cards strictly from the selected date range
    const total = inRangeTraces.length;
    $("lf-kpi-total").textContent = String(total);
    const totalSub = $("lf-kpi-total-sub");
    if (totalSub) totalSub.textContent = `区间 ${startDay.slice(5)} ~ ${endDay.slice(5)} 合计（${overviewComplete ? '完整区间' : '部分数据'}，已加载 ${overviewTraces.length} 条）`;

    const durations = inRangeTraces.map(traceDuration).filter(Number.isFinite);
    $("lf-kpi-ttft").textContent = durations.length
        ? milliseconds(Math.round(durations.reduce((sum, v) => sum + v, 0) / durations.length)) : "—";

    const chatCount = inRangeTraces.filter(t => /^chat/.test(t.name)).length;
    const reportCount = inRangeTraces.filter(t => /^report/.test(t.name)).length;
    $("lf-kpi-tokens").textContent = String(chatCount);
    $("lf-kpi-update-rate").textContent = String(reportCount);
    if ($("lf-kpi-chat-sub")) $("lf-kpi-chat-sub").textContent = total ? `占选中区间 ${(chatCount / total * 100).toFixed(1)}%` : "暂无对话记录";
    if ($("lf-kpi-report-sub")) $("lf-kpi-report-sub").textContent = total ? `占选中区间 ${(reportCount / total * 100).toFixed(1)}%` : "暂无报告任务记录";

    const groups = new Map();
    for (const trace of inRangeTraces) {
        const name = trace.name || "未命名";
        groups.set(name, (groups.get(name) || 0) + 1);
    }

    updateBrushVisuals();
    renderOverviewCharts(
        overviewAllDays.map(d => [d, dayCounts.get(d) || 0]),
        [...groups].sort((a, b) => b[1] - a[1])
    );
};

// Override renderOverviewCharts to highlight selected date range and support click-to-select on chart
renderOverviewCharts = function(days, groups) {
    overviewCharts.forEach(chart => chart.destroy());
    overviewCharts = [];
    const trend = $("lfTrendChart");
    const scenarios = $("lfScenarioChart");
    const legend = $("lf-scenario-legend");
    const colors = ["#6366f1", "#38bdf8", "#10b981", "#f59e0b", "#e879f9", "#f43f5e", "#94a3b8"];
    const describe = (items) => items.map(([label, count]) => `${label} ${count} 条`).join("，");
    trend.setAttribute("aria-label", `每日请求量：${describe(days) || "暂无数据"}`);
    scenarios.setAttribute("aria-label", `场景分布：${describe(groups) || "暂无数据"}`);

    if (groups.length) {
        const total = groups.reduce((s, [, c]) => s + c, 0);
        legend.replaceChildren(...groups.map(([label, count], index) => {
            const entry = node("li", null, "flex items-center justify-between gap-2");
            const left = node("span", null, "flex items-center gap-2 min-w-0");
            const swatch = node("span", null, "w-2.5 h-2.5 rounded-full shrink-0");
            swatch.style.backgroundColor = colors[index % colors.length];
            left.append(swatch, node("span", label, "truncate font-mono text-slate-200"));
            const right = node("span", `${count} 条 (${total ? (count / total * 100).toFixed(0) : 0}%)`, "font-mono text-slate-400 shrink-0");
            entry.append(left, right);
            return entry;
        }));
    } else {
        legend.replaceChildren(node("li", "选中日期区间暂无调用记录", "text-slate-500"));
    }

    if (!window.Chart) return;
    const dark = document.documentElement.classList.contains("dark");
    const tickColor = dark ? "#94a3b8" : "#475569";
    const gridColor = dark ? "#1e2636" : "#e2e8f0";

    const pointColors = days.map((_, i) => (i >= overviewStartIdx && i <= overviewEndIdx) ? "#6366f1" : "#475569");
    const pointRadii = days.map((_, i) => (i >= overviewStartIdx && i <= overviewEndIdx) ? 5 : 3);

    overviewCharts.push(new Chart(trend, {
        type: "line",
        data: {
            labels: days.map(([day]) => day.slice(5)),
            datasets: [{
                label: "请求量",
                data: days.map(([, count]) => count),
                borderColor: "#6366f1",
                backgroundColor: "rgba(99, 102, 241, 0.14)",
                pointBackgroundColor: pointColors,
                pointBorderColor: pointColors,
                pointRadius: pointRadii,
                pointHoverRadius: 7,
                tension: 0.28,
                fill: true,
                segment: {
                    borderColor: ctx => (ctx.p0DataIndex >= overviewStartIdx && ctx.p1DataIndex <= overviewEndIdx) ? "#6366f1" : "#334155",
                    backgroundColor: ctx => (ctx.p0DataIndex >= overviewStartIdx && ctx.p1DataIndex <= overviewEndIdx) ? "rgba(99, 102, 241, 0.2)" : "rgba(51, 65, 85, 0.06)"
                }
            }]
        },
        options: {
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            onClick: (evt, elements) => {
                if (!elements.length) return;
                const idx = elements[0].index;
                // Click sets single day if already range, or resets to 10 days if clicking same single day
                if (overviewStartIdx === idx && overviewEndIdx === idx) {
                    setOverviewPreset(10);
                } else {
                    overviewStartIdx = idx;
                    overviewEndIdx = idx;
                    renderTraceOverview();
                }
            },
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        title: items => days[items[0].dataIndex]?.[0] || "",
                        afterLabel: () => "点击节点可聚焦单日；拖动下方滑块可框选区间"
                    }
                }
            },
            scales: {
                x: { ticks: { color: tickColor }, grid: { display: false } },
                y: { beginAtZero: true, ticks: { color: tickColor, precision: 0 }, grid: { color: gridColor } }
            }
        }
    }));

    if (groups.length) {
        overviewCharts.push(new Chart(scenarios, {
            type: "doughnut",
            data: {
                labels: groups.map(([name]) => name),
                datasets: [{
                    data: groups.map(([, count]) => count),
                    borderWidth: 0,
                    backgroundColor: groups.map((_, index) => colors[index % colors.length]),
                }]
            },
            options: { maintainAspectRatio: false, cutout: "62%", plugins: { legend: { display: false } } }
        }));
    }
};

// Overview has its own population and pagination, independent of trace table filters.
const _origLoadLfTraces = loadLfTraces;
loadLfTraces = async function(next = false, forceTenDays = false) {
    if (currentLfTab === "dashboard" || forceTenDays) return loadOverviewTraces();
    return _origLoadLfTraces(next);
};

async function loadOverviewTraces() {
    const request = ++overviewLoadRequest;
    const status = $("studio-overview-status");
    const refresh = $("overview-refresh");
    refresh.disabled = true;
    overviewAllDays = buildLastNDays(10);
    const start = new Date(overviewAllDays[0] + "T00:00:00");
    const end = new Date();
    overviewBounds = {from_time: start.toISOString(), to_time: end.toISOString()};
    overviewComplete = false;
    const collected = new Map();
    const seenPages = new Set();
    let cursor = null;
    try {
        do {
            const params = new URLSearchParams({...overviewBounds, limit: "50"});
            if (cursor) params.set(cursor[0], cursor[1]);
            const pageKey = params.toString();
            if (seenPages.has(pageKey)) throw new Error("分页游标重复，请刷新重试");
            seenPages.add(pageKey);
            const response = await studioRequest(`${tracesRoot}?${params}`);
            if (request !== overviewLoadRequest) return;
            for (const trace of response.traces || []) {
                const id = trace.traceId || trace.id;
                if (id) collected.set(id, trace);
            }
            overviewTraces = [...collected.values()];
            cursor = response.next_cursor ? ["cursor", response.next_cursor]
                : response.next_page ? ["page", String(response.next_page)] : null;
            status.textContent = `正在加载近 10 天数据，已读取 ${overviewTraces.length} 条…`;
            renderTraceOverview();
        } while (cursor);
        overviewComplete = true;
        status.textContent = `近 10 天区间完整加载，共 ${overviewTraces.length} 条追踪；按浏览器本地日期统计。`;
        renderTraceOverview();
    } catch (error) {
        if (request === overviewLoadRequest) {
            overviewTraces = [...collected.values()];
            status.textContent = `区间未完整加载，已读取 ${overviewTraces.length} 条：${error.message}。可点击刷新重试。`;
            renderTraceOverview();
        }
    } finally {
        if (request === overviewLoadRequest) refresh.disabled = false;
    }
}

/* ==================== 2. TRACES RADAR & TABLE ENHANCEMENT ==================== */
const _origSetTraceQuick = setTraceQuick;
setTraceQuick = function(value) {
    for (const key of ["all", "error", "slow", "update"]) {
        const btn = $("radar-btn-" + key);
        if (btn) btn.classList.toggle("is-active", key === value);
    }
    return _origSetTraceQuick(value);
};

renderLfTracesTable = function() {
    const query = $("lf-search").value.trim().toLowerCase();
    const entry = $("lf-filter-entry").value;
    const source = $("studio-trace-source").value;
    const population = listedTraces.filter(t => source === "all" || t.execution_source === source);
    const isErr = t => t.level === "ERROR" || t.execution?.actual?.http_status >= 400;
    const isUpd = t => traceMeta(t).report_updated || t.execution?.actual?.body?.report_updated;

    $("trace-count").textContent = population.length;
    $("trace-errors").textContent = population.filter(isErr).length;
    $("trace-slow").textContent = population.filter(t => traceDuration(t) > 15000).length;
    $("trace-updates").textContent = population.filter(isUpd).length;

    const rows = population.filter(t => {
        const meta = traceMeta(t);
        return [t.name, t.traceId, t.sessionId, meta.report_id, t.input_summary].join(" ").toLowerCase().includes(query)
            && (entry === "all" || (entry === "chat_api" ? /^chat/.test(t.name) : /^report/.test(t.name)))
            && (!traceFilters.hasReport || meta.report_id)
            && (!traceFilters.updatedReport || isUpd(t))
            && (traceQuick === "all" || traceQuick === "error" && isErr(t) || traceQuick === "slow" && traceDuration(t) > 15000 || traceQuick === "update" && isUpd(t));
    });
    $("studio-trace-status").textContent = traceListStatus(listedTraces, source, rows.length);

    $("lf-traces-tbody").replaceChildren(...(rows.length ? rows.map(t => {
        const id = t.traceId || t.id;
        const dur = traceDuration(t);
        const err = isErr(t);

        // Col 1: Status & Latency Pill
        const statusWrap = node("div", null, "flex items-center gap-2 flex-wrap");
        const statusBadge = node("span",
            t.execution?.cancelled ? "已取消" : err ? "失败" : "已完成",
            `px-2 py-0.5 rounded-md text-[11px] font-semibold ${
                err ? "bg-rose-500/15 text-rose-300 border border-rose-500/30"
                : t.execution?.cancelled ? "bg-slate-700/60 text-slate-300"
                : "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
            }`);
        const durCls = dur > 15000 ? "text-rose-400 font-bold" : dur > 5000 ? "text-amber-300 font-semibold" : "text-slate-400";
        statusWrap.append(statusBadge, node("span", milliseconds(dur), `font-mono text-xs ${durCls}`));

        // Col 2: Entry & Tool Badges
        const entryWrap = node("div", null, "space-y-1");
        const titleBtn = node("button", t.name, `font-mono text-xs font-semibold px-2 py-0.5 rounded cursor-pointer ${
            /^report/.test(t.name) ? "bg-sky-500/15 text-sky-300 border border-sky-500/30" : "bg-indigo-500/15 text-indigo-300 border border-indigo-500/30"
        }`);
        titleBtn.type = "button";
        titleBtn.onclick = () => openLfDrawer(id);
        entryWrap.append(titleBtn);
        const tools = t.execution?.tools || [];
        if (tools.length) {
            const toolRow = node("div", null, "flex flex-wrap gap-1");
            tools.forEach(tool => toolRow.append(node("span", tool, "px-1.5 py-0.5 rounded text-[10px] font-mono bg-[#1a2130] text-slate-300 border border-[#2c3548]")));
            entryWrap.append(toolRow);
        }

        // Col 3: Input Summary & Short ID + Copy
        const info = node("div", null, "space-y-1 max-w-xl");
        info.append(node("p", t.input_summary || "点击查看本轮输入详情", "text-xs text-slate-200 line-clamp-2"));
        const idRow = node("div", null, "flex items-center gap-2 text-[11px] font-mono text-slate-500");
        idRow.append(node("span", (t.sessionId || id || "").slice(0, 16) + "…"));
        const copy = node("button", "复制 ID", "text-indigo-400 hover:text-indigo-300 underline cursor-pointer");
        copy.type = "button";
        copy.onclick = () => navigator.clipboard.writeText(id).then(() => showToast("已复制 Trace ID")).catch(() => showToast(id));
        idRow.append(copy);
        info.append(idRow);

        // Col 5: Actions
        const actions = node("div", null, "flex items-center justify-end gap-2");
        const viewBtn = node("button", "追踪", "lf-btn py-1 px-2.5 text-[11px]");
        viewBtn.type = "button";
        viewBtn.onclick = () => openLfDrawer(id);
        const addBtn = node("button", t.in_dataset ? "已收录" : "+ 测试集",
            t.in_dataset ? "lf-btn py-1 px-2.5 text-[11px] border-emerald-500/40 text-emerald-300 bg-emerald-500/10"
            : "lf-btn py-1 px-2.5 text-[11px] border-indigo-500/40 text-indigo-300 bg-indigo-500/10 hover:bg-indigo-500/20");
        addBtn.type = "button";
        addBtn.onclick = () => editTraceSample(id);
        actions.append(viewBtn, addBtn);

        return tableRow([statusWrap, entryWrap, info, node("span", dateText(t.startTime || t.timestamp), "font-mono text-slate-400"), actions]);
    }) : [emptyRow(listedTraces.length && !population.length
        ? `已加载 ${listedTraces.length} 条追踪，但没有当前来源的记录。请将“追踪来源筛选”切换为“全部来源”。`
        : "没有符合条件的追踪，请检查搜索条件或点击刷新。", 5)]));
};

/* ==================== 3. EXPERIMENTS & DATASETS ENHANCEMENTS ==================== */
// High-contrast view switcher
switchExperimentView = function(view) {
    for (const name of ["eval", "dataset"]) {
        const active = view === name;
        $("view-" + name).classList.toggle("hidden", !active);
        const btn = $("tab-btn-" + name);
        btn.setAttribute("aria-pressed", String(active));
        btn.classList.toggle("is-active", active);
    }
    if (view === "dataset") void refreshExperimentDataset();
};

// Rotate chevron on advanced options toggle
toggleExperimentAdvanced = function() {
    const panel = $("studio-eval-operations");
    const closed = panel.classList.toggle("hidden");
    const chevron = $("advanced-chevron");
    if (chevron) chevron.style.transform = closed ? "rotate(0deg)" : "rotate(180deg)";
};

// Swap current run and baseline run
function swapEvaluationRuns() {
    const currEl = $("studio-run-select");
    const baseEl = $("studio-eval-baseline");
    if (!baseEl.value || baseEl.value === currEl.value) {
        return showToast("请先选择一个不同的对比基准版本");
    }
    const prevCurr = currEl.value;
    const prevBase = baseEl.value;
    currEl.value = prevBase;
    baseEl.value = prevCurr;
    openEvaluationRun(currEl.value);
}

// Local sampling case search
function filterEvalCaseList(keyword) {
    const q = (keyword || "").trim().toLowerCase();
    for (const label of $("studio-eval-cases").querySelectorAll("label.eval-case-item")) {
        const text = (label.dataset.search || label.textContent || "").toLowerCase();
        label.style.display = (!q || text.includes(q)) ? "flex" : "none";
    }
}

// Override loadStudioCases so each case in Local Sampling is a clean, distinct card
loadStudioCases = async function() {
    const load = ++evalCasesRequest;
    const dataset = $("eval-dataset-select").value;
    const target = $("studio-eval-cases");
    if (dataset === "retrieval") {
        $("studio-eval-operations").classList.add("hidden");
        updateEvalButtons();
        return;
    }
    evalCasesReady = false;
    target.replaceChildren();
    updateEvalButtons();
    try {
        const cases = await studioRequest(`${evaluationRoot}/cases?dataset=${encodeURIComponent(dataset)}`);
        if (load !== evalCasesRequest) return;
        target.replaceChildren(...cases.map(item => {
            const label = node("label", null, "eval-case-item");
            const titleText = item.title || item.case_type || "默认场景";
            label.dataset.search = `${item.case_id} ${titleText}`;
            const input = node("input");
            input.type = "checkbox";
            input.value = item.case_id;
            input.checked = true;
            const idBadge = node("span", item.case_id, "eval-case-id-badge");
            const titleSpan = node("span", titleText, "eval-case-title-text");
            titleSpan.title = `${item.case_id} · ${titleText}`;
            label.append(input, idBadge, titleSpan);
            return label;
        }));
        evalCasesReady = true;
        filterEvalCaseList($("eval-case-search").value);
        refreshExperimentDataset();
        updateEvalButtons();
    } catch (error) {
        if (load === evalCasesRequest) $("studio-eval-case-count").textContent = error.message;
    }
};

/* ==================== 4. SIDE-BY-SIDE ASSERTIONS, FAILURES & MANUAL REVIEWS IN DRAWER ==================== */
function renderStatusPill(result) {
    const text = result === "not_applied" ? "仅参考" : (statusLabels[result] || result || "—");
    const cls = result === "pass"
        ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
        : (result === "fail" || result === "error")
        ? "bg-rose-500/15 text-rose-300 border border-rose-500/30"
        : "bg-amber-500/15 text-amber-300 border border-amber-500/30";
    return node("span", text, `px-2 py-0.5 rounded-md text-[11px] font-semibold shrink-0 ${cls}`);
}

function buildCheckCard(check, peerCheck, interactiveConfig = null) {
    const isPass = check.result === "pass";
    const isFail = check.result === "fail" || check.result === "error";
    const changed = peerCheck && peerCheck.result !== check.result;
    const card = node("details", null, `cmp-check-card ${isPass ? "is-pass" : isFail ? "is-fail" : "is-ref"} ${changed ? "is-changed" : ""}`);
    if (isFail || check.name === "semantic_review" || changed) card.open = true;

    const summary = node("summary");
    const left = node("span", null, "flex items-center gap-2 min-w-0");
    left.append(renderStatusPill(check.result), node("span", check.name, "font-mono truncate"));
    if (changed) {
        left.append(node("span", "状态变化", "px-1.5 py-0.5 rounded text-[10px] bg-indigo-500/20 text-indigo-300 border border-indigo-500/35 shrink-0"));
    }
    summary.append(left, node("span", "▾", "text-slate-500 text-xs"));
    card.append(summary);

    const body = node("div", null, "cmp-check-body space-y-2");
    if (check.detail != null) {
        appendTraceValue(body, check.detail, 0);
    }
    // Show manual review result/reason explicitly for baseline (read-only) or current (interactive form)
    if (check.name === "semantic_review") {
        if (interactiveConfig) {
            body.append(renderStudioReview(interactiveConfig.runId, interactiveConfig.row, check));
        } else {
            const revBox = node("div", null, "p-2.5 rounded-lg bg-[#131720] border border-[#263044] space-y-1");
            revBox.append(node("div", `基准人工复核结论：${statusLabels[check.result] || (check.result === "not_applied" ? "未提交人工复核" : check.result)}`, "font-semibold text-slate-200"));
            if (check.reason) revBox.append(node("p", `复核依据：${check.reason}`, "text-slate-300 whitespace-pre-wrap"));
            body.append(revBox);
        }
    }
    card.append(body);
    return card;
}

openExperimentDetail = function(id) {
    const row = experimentRun?.results?.find(r => r.case_id === id);
    if (!row) return;
    const old = experimentBaseline?.results?.find(r => r.case_id === id);

    $("detail-drawer").classList.remove("hidden");
    $("detail-drawer").classList.add("flex");
    $("drawer-backdrop").classList.remove("hidden");

    const trend = experimentTrend(row, old);
    $("drawer-case-id").textContent = id;
    $("drawer-case-title").textContent = row.title || id;
    const trendBadge = $("drawer-trend-badge");
    trendBadge.textContent = trend === "修复转绿" ? "🟢 修复转绿" : trend === "退化变红" ? "🔴 退化变红" : trend;
    trendBadge.className = "px-2.5 py-0.5 rounded-full text-xs font-semibold " + (
        trend === "修复转绿" ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/35"
        : trend === "退化变红" ? "bg-rose-500/15 text-rose-300 border border-rose-500/35"
        : "bg-slate-800 text-slate-300 border border-slate-700"
    );

    // 0. Render Top 4 Comparison Summary Cards
    const currChecks = row.checks || [];
    const oldChecks = old?.checks || [];
    const countAutoPass = (list) => list.filter(c => c.name !== "semantic_review" && c.result === "pass").length;
    const countAutoTotal = (list) => list.filter(c => c.name !== "semantic_review").length;
    const countFail = (list) => list.filter(c => c.result === "fail" || c.result === "error").length;
    const manualOf = (list) => list.find(c => c.name === "semantic_review");

    const summaryEl = $("drawer-compare-summary");
    if (summaryEl) {
        const cards = [
            ["最终判卷对比", `${statusLabels[old?.result] || "无基线"} → ${statusLabels[row.result] || "历史样本"}`, trend === "修复转绿" ? "text-emerald-400" : trend === "退化变红" ? "text-rose-400" : "text-slate-100"],
            ["自动断言通过", `${old ? countAutoPass(oldChecks) + "/" + countAutoTotal(oldChecks) : "—"} → ${countAutoPass(currChecks)}/${countAutoTotal(currChecks)}`, "text-indigo-300"],
            ["失败断言数量", `${old ? countFail(oldChecks) : "—"} → ${countFail(currChecks)}`, countFail(currChecks) > 0 ? "text-rose-400" : "text-emerald-400"],
            ["人工复核状态", `${manualOf(oldChecks)?.reason ? (statusLabels[manualOf(oldChecks).result] || "已复核") : "未复核"} → ${manualOf(currChecks)?.reason ? (statusLabels[manualOf(currChecks).result] || "已复核") : "未提交，按自动断言"}`, "text-amber-300"]
        ];
        summaryEl.replaceChildren(...cards.map(([label, val, colorCls]) => {
            const c = node("div", null, "lf-card p-3 space-y-1");
            c.append(node("p", label, "text-[11px] text-slate-400"), node("p", val, `text-sm font-bold font-mono ${colorCls}`));
            return c;
        }));
    }

    // 1. Input & Expected Assertions
    $("drawer-query").textContent = JSON.stringify(row.input, null, 2);
    $("drawer-assertions").replaceChildren(
        detailPanel("基准预期断言 (Baseline Expect)", old ? old.expect : "未选择对比基准"),
        detailPanel("本次预期断言 (Current Expect)", row.expect)
    );

    // 2. Side-by-Side Assertions, Failure Reasons & Manual Reviews
    $("drawer-base-judge-ver").textContent = experimentBaseline?.id ? experimentBaseline.id.slice(-12) : "未选择基线";
    $("drawer-curr-judge-ver").textContent = experimentRun?.id ? experimentRun.id.slice(-12) : "—";
    $("drawer-base-judge-score").textContent = old ? (statusLabels[old.result] || "历史样本") : "无基线";
    $("drawer-judge-score").textContent = statusLabels[row.result] || "历史样本";

    const baseReason = $("drawer-base-judge-reason");
    const currReason = $("drawer-judge-reason");
    baseReason.replaceChildren();
    currReason.replaceChildren();

    const oldIndexed = indexedChecks(oldChecks), currIndexed = indexedChecks(currChecks);
    const oldCheckMap = new Map(oldIndexed.map(({key, check}) => [key, check]));
    const currCheckMap = new Map(currIndexed.map(({key, check}) => [key, check]));

    // Left column (Baseline)
    if (!old) {
        baseReason.append(node("div", "未选择对比基准，或基准版本不包含此题。请在版本对照区选择一个基准运行以开启双栏对比。", "p-4 rounded-xl bg-[#0b0e14] border border-dashed border-slate-700 text-slate-400 text-center"));
    } else {
        if (old.error) {
            const errBox = node("div", null, "p-3 rounded-lg bg-rose-500/15 border border-rose-500/35 text-rose-200 font-mono text-xs mb-2");
            errBox.append(node("strong", "基准执行报错："), node("span", old.error));
            baseReason.append(errBox);
        }
        if (oldChecks.length) {
            for (const {key, check} of oldIndexed) {
                const peer = currCheckMap.get(key);
                baseReason.append(buildCheckCard(check, peer, null));
            }
        } else {
            baseReason.append(node("p", "基准版未记录断言明细。", "text-slate-500 p-2"));
        }
    }

    // Right column (Current)
    if (row.error) {
        const errBox = node("div", null, "p-3 rounded-lg bg-rose-500/15 border border-rose-500/35 text-rose-200 font-mono text-xs mb-2");
        errBox.append(node("strong", "本次执行报错："), node("span", row.error));
        currReason.append(errBox);
    }
    if (currChecks.length) {
        for (const {key, check} of currIndexed) {
            const peer = oldCheckMap.get(key);
            const interactive = (check.name === "semantic_review" && row.answer_sha256)
                ? { runId: experimentRun.id, row } : null;
            currReason.append(buildCheckCard(check, peer, interactive));
        }
    } else {
        currReason.append(node("p", "本次运行未记录断言明细。", "text-slate-500 p-2"));
    }

    // 3. Side-by-Side Output Text
    $("drawer-base-ver").textContent = experimentBaseline?.id ? experimentBaseline.id.slice(-12) : "未选择";
    $("drawer-curr-ver").textContent = experimentRun?.id ? experimentRun.id.slice(-12) : "—";
    $("drawer-base-status").textContent = statusLabels[old?.result] || "—";
    $("drawer-curr-status").textContent = statusLabels[row.result] || "—";
    showMarkdown($("drawer-base-output"), old?.actual?.text || "暂无对应基线回答。");
    showMarkdown($("drawer-curr-output"), row.actual?.text || "本次没有回答正文。");

    const baseTrace = studioTraceId(old?.actual);
    if (baseTrace) {
        const btn = traceButton(baseTrace);
        btn.textContent = "查看基准 Trace";
        btn.className = "lf-btn mt-3 text-xs";
        btn.onclick = () => { closeExperimentDetail(); void openLfDrawer(baseTrace); };
        $("drawer-base-output").append(btn);
    }

    const trace = studioTraceId(row.actual);
    if (trace) {
        const button = traceButton(trace);
        button.textContent = "查看本次 Trace";
        button.className = "lf-btn lf-btn-primary mt-3 text-xs";
        button.onclick = () => { closeExperimentDetail(); void openLfDrawer(trace); };
        $("drawer-curr-output").append(button);
    }
    for (const turn of row.actual?.canvas_turns || []) {
        $("drawer-curr-output").append(detailPanel(`最新版 v${turn.before} → v${turn.after} · ${turn.message}`, turn.reply, true));
    }
    for (const version of row.actual?.versions || []) {
        $("drawer-curr-output").append(detailPanel(`报告 v${version.version}`, version.draft, true));
    }
    if (row.actual?.retrieved_sources || row.actual?.citations) {
        $("drawer-curr-output").append(detailPanel("证据与引用", row.actual.retrieved_sources || row.actual.citations));
    }
    refreshIcons();
};

/* ==================== 5. PROMPTS & TOOLS MULTI-VERSION CENTER ==================== */
let promptCatalog = [];
let activePromptKey = null;
let promptDiffMode = false;

function indexedChecks(checks) {
    const counts = new Map();
    return checks.map(check => {
        const occurrence = counts.get(check.name) || 0;
        counts.set(check.name, occurrence + 1);
        return {key: `${check.name}:${check.criterion_index ?? occurrence}`, check};
    });
}

function simpleLineDiffHtml(oldText, newText) {
    const a = String(oldText || "").split("\n"), b = String(newText || "").split("\n");
    const escape = text => String(text).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
    // LCS handles repeated/reordered lines; cap work for unusually large prompts.
    if (a.length * b.length > 1000000) {
        return a.map(line=>`<span class="diff-line-del">- ${escape(line)}</span>`).join("")
            + b.map(line=>`<span class="diff-line-add">+ ${escape(line)}</span>`).join("");
    }
    const dp = Array.from({length:a.length+1},()=>new Uint32Array(b.length+1));
    for (let i=a.length-1;i>=0;i--) for (let j=b.length-1;j>=0;j--)
        dp[i][j] = a[i]===b[j] ? dp[i+1][j+1]+1 : Math.max(dp[i+1][j],dp[i][j+1]);
    const lines=[]; let i=0,j=0;
    while (i<a.length || j<b.length) {
        if (i<a.length && j<b.length && a[i]===b[j]) {lines.push(["ctx","  ",a[i]]);i++;j++;}
        else if (i<a.length && (j===b.length || dp[i+1][j]>=dp[i][j+1])) lines.push(["del","- ",a[i++]]);
        else lines.push(["add","+ ",b[j++]]);
    }
    return lines.map(([kind,prefix,line])=>`<span class="diff-line-${kind}">${prefix}${escape(line)}</span>`).join("");
}

function selectPromptItem(key) {
    activePromptKey = key;
    const item = promptCatalog.find(p => p.key === key);
    if (!item) return;
    document.querySelectorAll("#prompt-nav-list .prompt-nav-item").forEach(btn => {
        btn.classList.toggle("is-active", btn.dataset.key === key);
    });
    $("prompt-active-name").textContent = item.name;
    $("prompt-active-desc").textContent = item.desc;
    const verSelect = $("prompt-version-select");
    verSelect.replaceChildren(...item.versions.map((v, idx) => new Option(v.label, String(idx))));
    promptDiffMode = false;
    const diff = $("btn-prompt-diff");
    diff.disabled = item.versions.length < 2;
    diff.title = diff.disabled ? "尚无不同内容的历史快照" : "与相邻历史快照比较";
    diff.classList.remove("lf-btn-active");
    renderSelectedPrompt();
}

function renderSelectedPrompt() {
    const item = promptCatalog.find(p => p.key === activePromptKey);
    const preview = $("lf-system-prompt-preview");
    if (!item) return;
    const idx = Number($("prompt-version-select").value) || 0;
    const ver = item.versions[idx] || item.versions[0];
    $("prompt-env-badge").textContent = ver.tag || "Production";
    if (promptDiffMode && item.versions.length > 1) {
        const prev = item.versions[idx + 1] || item.versions[idx - 1];
        preview.innerHTML = simpleLineDiffHtml(prev.content, ver.content);
    } else {
        preview.textContent = ver.content || "（空）";
    }
}

function togglePromptDiff() {
    promptDiffMode = !promptDiffMode;
    const btn = $("btn-prompt-diff");
    btn.classList.toggle("lf-btn-active", promptDiffMode);
    renderSelectedPrompt();
}

function copyActivePrompt() {
    const text = $("lf-system-prompt-preview").textContent || "";
    const item = promptCatalog.find(p=>p.key===activePromptKey);
    const content = item?.versions[Number($("prompt-version-select").value) || 0]?.content || "";
    navigator.clipboard.writeText(content).then(() => showToast("已复制当前提示词")).catch(() => showToast("复制失败"));
}

let promptLoadRequest = 0;
loadAgentDefinition = async function() {
    const request = ++promptLoadRequest;
    const preview = $("lf-system-prompt-preview");
    preview.textContent = "正在读取实际运行提示词和工具定义…";
    try {
        const catalog = await studioRequest("/workbench/prompts");
        if (request !== promptLoadRequest) return;
        promptCatalog = catalog.prompts || [];
        $("prompt-count-badge").textContent = String(promptCatalog.length);
        $("prompt-history-note").textContent = catalog.history_note;
        $("prompt-nav-list").replaceChildren(...promptCatalog.map(item => {
            const btn = node("button", null, "prompt-nav-item");
            btn.type = "button"; btn.dataset.key = item.key;
            btn.onclick = () => selectPromptItem(item.key);
            btn.append(node("div", item.name, "text-xs font-semibold"),
                node("div", item.desc, "text-xs text-slate-400 mt-0.5"));
            return btn;
        }));
        if (promptCatalog.length) selectPromptItem(promptCatalog.some(p=>p.key===activePromptKey) ? activePromptKey : promptCatalog[0].key);
        else preview.textContent = "暂无运行提示词。";
        $("lf-tool-schema-preview").textContent = JSON.stringify({tools:catalog.tools || [],
            availability:catalog.tool_availability || {}}, null, 2);
    } catch (error) {
        if (request === promptLoadRequest) preview.textContent = error.message;
    }
};

// Ensure segmented button initial highlight is synced
document.addEventListener("DOMContentLoaded", () => {
    switchExperimentView("eval");
});
