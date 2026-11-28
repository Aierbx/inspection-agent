"use strict";

const evaluationApi = "/workbench/evaluation";
const traceApi = "/workbench/observability/traces";
const evaluationLabels = {pass: "通过", fail: "失败", pending_review: "待复核", error: "错误",
    queued: "等待运行", running: "运行中", complete: "完成", live: "实时", replay: "回放", fixture: "历史样本", retrieval: "检索评测"};
const evalTabs = [...document.querySelectorAll("[data-eval-tab]")];
let evaluationLoaded = false;
let activeJob = null;
let pollTimer = null;
let queryPage = null;
let traceRequest = 0;
let resultRequest = 0;

async function getData(path) {
    const response = await fetch(path);
    if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(typeof body.detail === "string" ? body.detail : `请求失败 (${response.status})`);
    }
    return response.json();
}

function evaluationTab(name) {
    for (const tab of evalTabs) {
        const active = tab.dataset.evalTab === name;
        tab.setAttribute("aria-pressed", String(active));
        byId(`eval-${tab.dataset.evalTab}`).hidden = !active;
    }
}

function replaceOptions(id, options) {
    const select = byId(id);
    const value = select.value;
    select.replaceChildren(...options.map(([key, label]) => new Option(label, key)));
    if (options.some(([key]) => key === value)) select.value = value;
}

function selectedCases() {
    return [...byId("eval-cases").querySelectorAll("input:checked")].map((input) => input.value);
}

function refreshRunButtons() {
    const busy = Boolean(activeJob);
    byId("eval-live").disabled = busy || selectedCases().length === 0;
    byId("eval-replay").disabled = byId("eval-retry").disabled = busy || !byId("eval-source").value;
    byId("eval-retrieval-run").disabled = busy;
}

async function loadCases() {
    const dataset = byId("eval-dataset").value;
    try {
        const cases = await getData(`${evaluationApi}/cases?dataset=${dataset}`);
        if (dataset !== byId("eval-dataset").value) return;
        byId("eval-cases").replaceChildren(...cases.map((item) => {
            const label = node("label");
            const checkbox = node("input");
            checkbox.type = "checkbox";
            checkbox.value = item.case_id;
            checkbox.checked = true;
            label.append(checkbox, node("span", `${item.case_id} · ${item.title || item.case_type || "报告"}`));
            return label;
        }));
        refreshRunButtons();
    } catch (error) {
        feedback("eval-job-status", error.message, true);
    }
}

async function loadRunOptions() {
    const runs = await getData(`${evaluationApi}/runs`);
    const agent = runs.filter((run) => run.kind === "agent").map((run) => [run.id,
        `${evaluationLabels[run.mode] || run.mode} · ${run.created_at ? new Date(run.created_at).toLocaleString() + " · " : ""}${run.id}`]);
    const retrieval = runs.filter((run) => run.kind === "retrieval").map((run) => [run.id, run.id]);
    replaceOptions("eval-source", agent);
    replaceOptions("eval-result-select", agent);
    replaceOptions("eval-baseline", [["", "无需对比"], ...agent]);
    replaceOptions("eval-retrieval-select", retrieval);
    refreshRunButtons();
}

function showJob(job) {
    const progress = byId("eval-progress");
    progress.max = job.total;
    progress.value = job.completed;
    const message = `${evaluationLabels[job.status]} · ${job.completed}/${job.total}${job.error ? ` · ${job.error}` : ""}`;
    feedback("eval-job-status", message, job.status === "error");
    if (job.mode === "retrieval") feedback("eval-retrieval-status", message, job.status === "error");
    byId("eval-job-items").replaceChildren(...job.items.map((item) => node("li",
        item.result ? `${item.label} · ${evaluationLabels[item.result]}` : `${item.label} · ${Object.values(item.ranks || {}).map((v) => v ?? "—").join(" / ")}`)));
}

async function pollJob(id) {
    clearTimeout(pollTimer);
    activeJob = id;
    refreshRunButtons();
    try {
        const job = await getData(`${evaluationApi}/jobs/${id}`);
        showJob(job);
        if (job.status === "queued" || job.status === "running") {
            pollTimer = setTimeout(() => pollJob(id), 1000);
            return;
        }
        activeJob = null;
        refreshRunButtons();
        if (job.status === "complete") {
            await loadRunOptions();
            if (job.mode === "retrieval") {
                byId("eval-retrieval-select").value = job.run_id;
                await showRetrieval();
            } else {
                byId("eval-result-select").value = job.run_id;
                evaluationTab("results");
                await showResults();
            }
        }
    } catch (error) {
        activeJob = null;
        refreshRunButtons();
        feedback("eval-job-status", error.message, true);
    }
}

async function startEvaluation(mode) {
    if (activeJob) return;
    activeJob = "starting";
    refreshRunButtons();
    const body = {mode};
    if (mode === "live") {
        body.dataset = byId("eval-dataset").value;
        body.case_ids = selectedCases();
    } else if (mode !== "retrieval") {
        body.source_id = byId("eval-source").value;
        if (mode === "replay") {
            if (byId("eval-current-rules").checked) body.dataset = byId("eval-dataset").value;
            if (byId("eval-replay-selected").checked) body.case_ids = selectedCases();
            if (body.case_ids?.length === 0) {
                activeJob = null;
                refreshRunButtons();
                feedback("eval-job-status", "请勾选至少一条要回放的用例。", true);
                return;
            }
        }
    }
    const status = mode === "retrieval" ? "eval-retrieval-status" : "eval-job-status";
    feedback(status, "正在提交评测…");
    try {
        const result = await fetch(`${evaluationApi}/jobs`, {
            method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
        });
        const data = await result.json();
        if (result.status === 409 && data.detail?.job_id) {
            await pollJob(data.detail.job_id);
            return;
        }
        if (!result.ok) throw new Error(typeof data.detail === "string" ? data.detail : "无法创建评测任务。");
        await pollJob(data.id);
    } catch (error) {
        activeJob = null;
        refreshRunButtons();
        feedback(status, error.message, true);
    }
}

function makeTable(rows) {
    const scroll = node("div", undefined, "table-scroll");
    const table = node("table");
    for (const [index, cells] of rows.entries()) {
        const line = node("tr");
        for (const cell of cells) {
            const element = node(index === 0 ? "th" : "td");
            if (cell instanceof Node) element.append(cell);
            else element.textContent = cell ?? "—";
            line.append(element);
        }
        table.append(line);
    }
    scroll.append(table);
    return scroll;
}

function expand(title, value, open = false) {
    const details = node("details");
    details.open = open;
    details.append(node("summary", title));
    if (value !== undefined && value !== null) {
        details.append(node("pre", typeof value === "string" ? value : JSON.stringify(value, null, 2)));
    }
    return details;
}

function displayTraceId(actual) {
    if (/^[\da-f]{32}$/i.test(actual?.trace_id || "")) return actual.trace_id;
    return actual?.trace_url?.match(/\/traces\/([\da-f]{32})(?=$|[/?#])/i)?.[1];
}

function traceAnchor(id, label = "查看追踪") {
    const anchor = node("a", label);
    anchor.href = `#evaluation?trace=${encodeURIComponent(id)}`;
    anchor.addEventListener("click", (event) => {
        if (location.hash !== anchor.hash) return;
        event.preventDefault();
        openTrace(id);
    });
    return anchor;
}

function renderReviewForm(runId, row, check) {
    const form = node("form", undefined, "review-form");
    const label = node("label", "复核结论");
    const decision = node("select");
    decision.append(new Option("通过", "pass"), new Option("失败", "fail"));
    if (check.result === "fail") decision.value = "fail";
    label.append(decision);
    const reason = node("textarea");
    reason.placeholder = "填写复核依据";
    reason.setAttribute("aria-label", "复核依据");
    reason.rows = 2;
    reason.required = true;
    reason.maxLength = 2000;
    reason.value = check.reason || "";
    const submit = node("button", "保存人工复核");
    const status = node("p", "", "feedback");
    status.setAttribute("role", "status");
    form.append(label, reason, submit, status);
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        submit.disabled = true;
        try {
            const response = await post(`${evaluationApi}/runs/${encodeURIComponent(runId)}/reviews`, {
                case_id: row.case_id, criterion_index: check.criterion_index,
                answer_sha256: row.answer_sha256, result: decision.value, reason: reason.value.trim()
            });
            await loadRunOptions();
            byId("eval-result-select").value = (await response.json()).run_id;
            await showResults();
            feedback("eval-result-status", "已保存复核，生成新的回放结果。");
        } catch (error) {
            status.textContent = error.message;
            status.setAttribute("data-error", "");
        } finally {
            submit.disabled = false;
        }
    });
    return form;
}

function metrics(run) {
    const labels = {total: "总用例", pass: "通过", fail: "失败", pending_review: "待复核", error: "错误"};
    const bar = node("div", undefined, "eval-metrics");
    if (run.summary) {
        for (const [key, title] of Object.entries(labels)) bar.append(node("span", `${title} ${run.summary[key] ?? "—"}`));
        if (Number.isFinite(run.summary.pass_rate)) bar.append(node("span", `通过率 ${(100 * run.summary.pass_rate).toFixed(1)}%`));
        if (Number.isFinite(run.summary.total_duration_ms)) bar.append(node("span", `调用耗时 ${(run.summary.total_duration_ms / 1000).toFixed(1)} 秒`));
        if (run.summary.token_coverage) bar.append(node("span", `已记录 ${run.summary.known_total_tokens} tokens · ${run.summary.token_coverage}/${run.summary.total} 条`));
    } else {
        bar.append(node("span", `历史样本 ${run.results.length} 条`));
    }
    return bar;
}

async function showResults() {
    const request = ++resultRequest;
    const target = byId("eval-result-content");
    const id = byId("eval-result-select").value;
    const baselineId = byId("eval-baseline").value;
    target.replaceChildren();
    if (!id) return;
    feedback("eval-result-status", "正在读取评测结果…");
    try {
        const [run, baseline] = await Promise.all([
            getData(`${evaluationApi}/runs/${encodeURIComponent(id)}`),
            baselineId && baselineId !== id ? getData(`${evaluationApi}/runs/${encodeURIComponent(baselineId)}`) : null
        ]);
        if (request !== resultRequest) return;
        const previousRows = new Map((baseline?.results || []).map((row) => [row.case_id, row]));
        target.append(metrics(run));
        if (baseline) {
            target.append(node("h3", "基线汇总"), metrics(baseline));
            const changes = run.results.map((row) => {
                const old = previousRows.get(row.case_id);
                const comparable = old && JSON.stringify(old.input) === JSON.stringify(row.input);
                const difference = comparable ? (old.actual?.text === row.actual?.text ? "相同" : "有变化") : "输入不同或无基线";
                return [row.case_id, evaluationLabels[old?.result], evaluationLabels[row.result], difference];
            });
            target.append(makeTable([["用例", "基线状态", "当前状态", "实际输出"], ...changes]));
        }
        const filter = byId("eval-result-filter").value;
        const rows = run.results.filter((row) => !filter || row.result === filter);
        if (!rows.length) target.append(node("p", "没有符合条件的结果。", "empty"));
        for (const row of rows) {
            const card = expand(`${row.case_id} · ${row.title || row.case_id} · ${evaluationLabels[row.result] || "原始样本"}`);
            if (row.error) card.append(node("p", row.error, "feedback"));
            card.append(expand("输入", row.input), expand("预期", row.expect), expand("实际回答", row.actual?.text, true));
            const old = previousRows.get(row.case_id);
            if (old) card.append(expand("基线回答", old.actual?.text), expand("基线断言", old.checks));
            if (row.actual?.citations || row.actual?.retrieved_sources) {
                card.append(expand("引用与检索证据", {引用: row.actual.citations, 检索证据: row.actual.retrieved_sources}));
            }
            if (row.actual?.metrics) card.append(expand("调用指标", row.actual.metrics));
            for (const turn of row.actual?.canvas_turns || []) {
                const detail = expand(`${turn.passed ? "通过" : "失败"} · v${turn.before} → v${turn.after} · ${turn.message}`, turn.reply);
                if (turn.trace_id) detail.append(traceAnchor(turn.trace_id));
                card.append(detail);
            }
            for (const version of row.actual?.versions || []) {
                const detail = expand(`v${version.version} · ${version.instruction || "初次生成"}`, version.draft);
                detail.append(expand("核验结果", {状态: version.status, 判定: version.defect_judgments,
                    已核验引用: version.citations, 待核验引用: version.unverified_citations}));
                if (version.trace_id) detail.append(traceAnchor(version.trace_id));
                card.append(detail);
            }
            const traceId = displayTraceId(row.actual);
            if (traceId) card.append(traceAnchor(traceId));
            for (const check of row.checks || []) {
                const detail = expand(`${evaluationLabels[check.result]} · ${check.name}`, check.detail);
                if (check.name === "semantic_review" && row.answer_sha256) {
                    detail.append(renderReviewForm(id, row, check));
                }
                card.append(detail);
            }
            target.append(card);
        }
        feedback("eval-result-status", "");
    } catch (error) {
        if (request === resultRequest) feedback("eval-result-status", error.message, true);
    }
}

async function showRetrieval() {
    const id = byId("eval-retrieval-select").value;
    if (!id) return;
    try {
        const run = await getData(`${evaluationApi}/runs/${encodeURIComponent(id)}`);
        if (byId("eval-retrieval-select").value !== id) return;
        byId("eval-retrieval-content").replaceChildren(...run.tables.map(makeTable));
    } catch (error) {
        feedback("eval-retrieval-status", error.message, true);
    }
}

async function listTraces(next = false) {
    const request = ++traceRequest;
    const target = byId("trace-output");
    const params = new URLSearchParams();
    if (byId("trace-name").value) params.set("name", byId("trace-name").value);
    if (byId("trace-session").value.trim()) params.set("session_id", byId("trace-session").value.trim());
    for (const [id, key] of [["trace-from", "from_time"], ["trace-to", "to_time"]]) {
        const value = byId(id).value;
        if (value) params.set(key, new Date(value).toISOString());
    }
    if (next && queryPage) params.set(queryPage[0], queryPage[1]);
    byId("trace-more").hidden = true;
    feedback("trace-status", "正在读取 Langfuse 追踪…");
    try {
        const data = await getData(`${traceApi}?${params}`);
        if (request !== traceRequest) return;
        queryPage = data.next_cursor ? ["cursor", data.next_cursor] : data.next_page ? ["page", data.next_page] : null;
        const rows = data.traces.map((row) => [new Date(row.startTime).toLocaleString(), row.name,
            row.sessionId, row.level, row.traceId ? traceAnchor(row.traceId, row.traceId) : "—"]);
        target.replaceChildren(rows.length ? makeTable([["时间", "名称", "会话", "级别", "Trace ID"], ...rows])
            : node("p", "所选时间范围内没有追踪。", "empty"));
        byId("trace-more").hidden = !queryPage;
        feedback("trace-status", "");
    } catch (error) {
        if (request === traceRequest) feedback("trace-status", error.message, true);
    }
}

async function openTrace(id) {
    const request = ++traceRequest;
    evaluationTab("traces");
    byId("trace-id").value = id;
    byId("trace-more").hidden = true;
    const target = byId("trace-output");
    target.replaceChildren();
    feedback("trace-status", "正在读取调用树和评分…");
    try {
        const trace = await getData(`${traceApi}/${encodeURIComponent(id)}`);
        if (request !== traceRequest) return;
        target.append(node("h3", "调用树"), traceTree(trace.observations));
        if (trace.truncated) target.append(node("p", "仅展示前 500 条调用明细。", "muted"));
        target.append(node("h3", "Langfuse 评分"));
        const rows = trace.scores.map((score) => [score.name, score.stringValue ?? score.value, score.source, score.comment]);
        target.append(rows.length ? makeTable([["指标", "分值", "来源", "说明"], ...rows])
            : node("p", trace.score_notice || "该追踪暂未记录 Langfuse 评分。", "empty"));
        if (rows.length && trace.score_notice) target.append(node("p", trace.score_notice, "muted"));
        feedback("trace-status", "");
    } catch (error) {
        if (request === traceRequest) feedback("trace-status", error.message, true);
    }
}

async function enterEvaluation() {
    const [page, query] = location.hash.slice(1).split("?");
    if (page !== "evaluation") return;
    const trace = new URLSearchParams(query).get("trace");
    if (trace) openTrace(trace);
    if (evaluationLoaded) return;
    evaluationLoaded = true;
    try {
        const [, , jobs] = await Promise.all([loadCases(), loadRunOptions(), getData(`${evaluationApi}/jobs`)]);
        const active = jobs.find((job) => job.status === "queued" || job.status === "running");
        if (active && !activeJob) pollJob(active.id);
    } catch (error) {
        evaluationLoaded = false;
        feedback("eval-job-status", error.message, true);
    }
}

for (const tab of evalTabs) tab.addEventListener("click", () => {
    const name = tab.dataset.evalTab;
    evaluationTab(name);
    if (name === "results") showResults();
    if (name === "retrieval") showRetrieval();
    if (name === "traces" && !byId("trace-output").hasChildNodes()) listTraces();
});
byId("eval-dataset").addEventListener("change", loadCases);
byId("eval-cases").addEventListener("change", refreshRunButtons);
byId("eval-source").addEventListener("change", refreshRunButtons);
for (const [id, checked] of [["eval-select-all", true], ["eval-clear", false]]) {
    byId(id).addEventListener("click", () => {
        for (const checkbox of byId("eval-cases").querySelectorAll("input")) checkbox.checked = checked;
        refreshRunButtons();
    });
}
for (const [id, mode] of [["eval-live", "live"], ["eval-replay", "replay"], ["eval-retry", "rerun_failed"], ["eval-retrieval-run", "retrieval"]]) {
    byId(id).addEventListener("click", () => startEvaluation(mode));
}
for (const id of ["eval-result-select", "eval-baseline", "eval-result-filter"]) byId(id).addEventListener("change", showResults);
byId("eval-retrieval-select").addEventListener("change", showRetrieval);
byId("trace-query").addEventListener("submit", (event) => { event.preventDefault(); listTraces(); });
byId("trace-more").addEventListener("click", () => listTraces(true));
byId("trace-lookup").addEventListener("submit", (event) => {
    event.preventDefault();
    const id = byId("trace-id").value.trim();
    const hash = `#evaluation?trace=${encodeURIComponent(id)}`;
    if (location.hash === hash) openTrace(id);
    else location.hash = hash;
});
window.addEventListener("hashchange", enterEvaluation);
enterEvaluation();
