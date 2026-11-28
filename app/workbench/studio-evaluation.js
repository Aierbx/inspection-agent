"use strict";

let evalRunRequest = 0;
let evalJobActive = false;
let evalCasesRequest = 0;
let evalRunsRequest = 0;
let evalCasesReady = false;

function selectedStudioCases() {
    return [...$("studio-eval-cases").querySelectorAll("input:checked")].map(input => input.value);
}

function updateEvalButtons() {
    const retrieval = $("eval-dataset-select").value === "retrieval";
    const comparison = $("eval-dataset-select").value === 'report_compare' || experimentRun?.mode === 'report_compare';
    const selected = selectedStudioCases();
    $("btn-run-pipeline").disabled = evalJobActive || (!retrieval && (!evalCasesReady || !selected.length));
    const localRun = $("studio-eval-run-selected");
    if (localRun) localRun.disabled = evalJobActive || retrieval || !evalCasesReady || !selected.length;
    const swap = $("studio-swap-runs");
    if (swap) swap.disabled = evalJobActive || !$("studio-eval-baseline").value
        || $("studio-eval-baseline").value === $("studio-run-select").value;
    $("studio-eval-replay").disabled = comparison || evalJobActive || !$("studio-eval-source").value
        || ($("studio-eval-selected").checked && !selected.length);
    $("studio-eval-retry").disabled = comparison || evalJobActive || !$("studio-eval-source").value;
    $("studio-eval-case-count").textContent = evalCasesReady ? `已选 ${selected.length} 条用例` : "正在读取用例…";
}

async function loadStudioCases() {
    const load = ++evalCasesRequest;
    const dataset = $("eval-dataset-select").value;
    const target = $("studio-eval-cases");
    if (dataset === "retrieval") $("studio-eval-operations").classList.add("hidden");
    if (dataset === "retrieval") {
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
            const label = node("label");
            const input = node("input");
            input.type = "checkbox";
            input.value = item.case_id;
            input.checked = true;
            label.append(input, `${item.case_id} · ${item.title || item.case_type || "报告"}`);
            return label;
        }));
        evalCasesReady = true;
        refreshExperimentDataset();
        updateEvalButtons();
    } catch (error) {
        if (load === evalCasesRequest) $("studio-eval-case-count").textContent = error.message;
    }
}

function onDatasetChange(value) {
    $("studio-report-judge-option").hidden = value !== 'report_compare';
    currentEvalSubTab = value === "retrieval" ? "rag" : "prompt";
    void loadEvaluationRuns();
    void loadStudioCases();
}

function automaticResultSummary(rows) {
    return {total: rows.length, passed: rows.filter(row => {
        const checks = (row.checks || []).filter(check => check.name !== 'semantic_review');
        return row.result !== 'error' && checks.length && checks.every(check => check.result === 'pass');
    }).length};
}

function evaluationDatasetLabel(run) {
    const dataset = String(run.metadata?.dataset || '').split(/[\\/]/).pop();
    return ({'cases.json':'默认评测集', 'cases.jsonl':'JSONL 回归集', 'canvas_chat_cases.jsonl':'报告对话与修改',
        'report_refine_cases.jsonl':'报告修改评测', 'trace-regression':'追踪回归集', retrieval:'四路检索对比',
        'report_architecture_cases.jsonl':'单 / 多 Agent 报告对比'})[dataset]
        || (run.kind === 'retrieval' ? '四路检索对比' : '历史用例集');
}

function evaluationOperationLabel(run) {
    return ({live:'实时执行', replay:'历史答案重判', rerun_failed:'失败题重跑', manual_review:'人工复核',
        retrieval:'检索对比', report_compare:'单 / 多 Agent 对比', fixture:'导入样本'})[run.metadata?.operation || run.mode] || '历史记录';
}

function evaluationRunLabel(run) {
    const date = run.created_at && new Date(run.created_at);
    const time = date && !Number.isNaN(date.getTime())
        ? new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', month:'2-digit', day:'2-digit',
            hour:'2-digit', minute:'2-digit', hour12:false}).format(date) : '历史记录';
    return [run.metadata?.run_name, time, evaluationDatasetLabel(run), evaluationOperationLabel(run),
        run.summary?.total != null ? `${run.summary.total}题` : '题数未记录', run.id.slice(-8)].filter(Boolean).join(' · ');
}

function renderEvaluationDescription(run, baseline) {
    const target = $("studio-run-description");
    target.replaceChildren();
    for (const [label, item] of [["本次结果", run], ["对比基准", baseline]]) {
        if (!item) continue;
        const meta = item.metadata || {};
        target.append(node('p', `${label}：${evaluationRunLabel(item)}`),
            node('p', `修改说明：${meta.change_notes || '未记录（无法从结果推断实际修改）'}`),
            node('p', `用例范围：${(meta.case_ids || item.results?.map(row=>row.case_id) || []).join('、') || '未记录'}`, 'trace-text'));
        if (meta.source_id) target.append(node('p', `来源记录：${meta.source_id}`));
    }
    if (baseline) {
        const current = run.metadata || {}, old = baseline.metadata || {};
        const differences = [['数据集文件',current.dataset_sha256,old.dataset_sha256],
            ...[...new Set(['prompts.py','runner.py','assertions.py',...Object.keys(current.code_sha256||{}),...Object.keys(old.code_sha256||{})])]
                .map(key=>[key,current.code_sha256?.[key],old.code_sha256?.[key]])];
        target.append(node('p', '快照对照：' + differences.map(([name,a,b])=>`${name} ${!a || !b ? '未记录' : a===b ? '相同' : '已变化'}`).join('；')));
    }
}

function fillRunOptions(id, runs, blank) {
    const selector = $(id);
    const previous = selector.value;
    const options = runs.map(run => {
        const option = new Option(evaluationRunLabel(run), run.id);
        option.title = run.metadata?.change_notes || run.id;
        return option;
    });
    if (blank) options.unshift(new Option(blank, ""));
    selector.replaceChildren(...options);
    if (runs.some(run => run.id === previous)) selector.value = previous;
}

async function loadEvaluationRuns(preferred) {
    if (currentLfTab !== "experiments") return;
    const request = ++evalRunsRequest;
    const selector = $("studio-run-select");
    const target = $("studio-eval-details");
    const desired = preferred || selector.value;
    try {
        const runs = await studioRequest(`${evaluationRoot}/runs`);
        if (request !== evalRunsRequest) return;
        const comparison = $("eval-dataset-select").value === 'report_compare';
        const agent = runs.filter(row => row.kind === "agent" && (comparison ? row.mode === 'report_compare' : row.mode !== 'report_compare'));
        const group = currentEvalSubTab === 'rag' ? runs.filter(row=>row.kind === 'retrieval') : agent;
        fillRunOptions("studio-run-select", group);
        fillRunOptions("studio-eval-source", agent);
        fillRunOptions("studio-eval-baseline", agent, "无需对比");
        $("studio-eval-comparison").classList.toggle("hidden", currentEvalSubTab === "rag");
        updateEvalButtons();
        if (group.some(row => row.id === desired)) selector.value = desired;
        if (selector.value) await openEvaluationRun(selector.value);
        else {
            const empty = {id:'',results:[],summary:{total:0}};
            renderExperimentResults(empty,null);
            renderReportComparison(empty);
            $("studio-run-description").textContent = "当前模式暂无历史评测，请勾选题目后开始新一轮评测。";
            $("studio-eval-status").textContent = "暂无历史评测，请开始新一轮评测。";
        }
    } catch (error) {
        if (request === evalRunsRequest) $("studio-eval-status").textContent = error.message;
    }
}

async function openEvaluationRun(id) {
    if (!id) return;
    const request = ++evalRunRequest;
    const details = $("studio-eval-details");
    details.textContent = "正在读取评测报告…";
    try {
        const baselineId = $("studio-eval-baseline").value;
        const [run, baseline] = await Promise.all([
            studioRequest(`${evaluationRoot}/runs/${encodeURIComponent(id)}`),
            baselineId && baselineId !== id && currentEvalSubTab !== "rag"
                ? studioRequest(`${evaluationRoot}/runs/${encodeURIComponent(baselineId)}`) : null,
        ]);
        if (request !== evalRunRequest) return;
        details.replaceChildren();
        renderEvaluationDescription(run, baseline);
        renderReportComparison(run);
        $("eval-panel-rag").classList.toggle("hidden", run.kind !== "retrieval");
        if (run.kind === "retrieval") {
            renderRetrievalRun(run.tables);
            return;
        }
        renderExperimentResults(run, baseline);
    } catch (error) {
        if (request === evalRunRequest) $("studio-eval-status").textContent = error.message;
    }
}

function studioTraceId(actual) {
    return /^[\da-f]{32}$/i.test(actual?.trace_id || "") ? actual.trace_id
        : actual?.trace_url?.match(/\/traces\/([\da-f]{32})(?=$|[/?#])/i)?.[1];
}

function runSummary(label, run) {
    const summary = run.summary;
    const titles = {total: "用例", pass: "通过", fail: "失败", error: "错误"};
    const counts = summary ? Object.entries(titles).map(([key, title]) => `${title} ${summary[key] ?? "—"}`)
        : [`用例 ${run.results.length}`];
    if (Number.isFinite(summary?.pass_rate)) counts.push(`通过率 ${(summary.pass_rate * 100).toFixed(1)}%`);
    if (Number.isFinite(summary?.total_duration_ms)) counts.push(`调用耗时 ${(summary.total_duration_ms / 1000).toFixed(1)} 秒`);
    if (summary?.token_coverage) counts.push(`${summary.known_total_tokens} tokens（${summary.token_coverage}/${summary.total} 条）`);
    return node("p", `${label} · ${counts.join(" · ")}`, "p-2 text-xs");
}

function compareRuns(rows, baseline) {
    const detail = node("details", null, "trace-panel table-scroll");
    const table = node("table", null, "w-full text-xs");
    table.append(tableRow(["用例", "基线状态", "当前状态", "实际输出"]));
    for (const row of rows) {
        const old = baseline.get(row.case_id);
        const comparable = old && JSON.stringify(old.input) === JSON.stringify(row.input);
        const difference = comparable ? (old.actual?.text === row.actual?.text ? "相同" : "有变化") : "输入不同或无基线";
        table.append(tableRow([row.case_id, statusLabels[old?.result] || old?.result,
            statusLabels[row.result] || row.result || "历史样本", difference]));
    }
    detail.open = true;
    detail.append(node("summary", "基线逐项对比"), table);
    return detail;
}

function renderStudioReview(runId, row, check) {
    const form = node("form", null, "studio-form space-y-2 p-2");
    const label = node("label", "复核结论");
    const decision = node("select");
    decision.append(new Option("通过", "pass"), new Option("失败", "fail"));
    decision.value = check.result === "fail" ? "fail" : "pass";
    label.append(decision);
    const reason = node("textarea");
    reason.setAttribute("aria-label", "复核依据");
    reason.placeholder = "填写复核依据";
    reason.rows = 2;
    reason.required = true;
    reason.maxLength = 2000;
    reason.value = check.reason || "";
    const button = node("button", "保存人工复核", "rounded-lg p-2 border border-zinc-500/30");
    const status = node("p");
    status.setAttribute("role", "status");
    form.append(label, reason, button, status);
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (!reason.value.trim()) {
            status.textContent = "请填写复核依据。";
            return;
        }
        button.disabled = true;
        try {
            const saved = await studioRequest(`${evaluationRoot}/runs/${encodeURIComponent(runId)}/reviews`, {
                case_id: row.case_id, criterion_index: check.criterion_index,
                answer_sha256: row.answer_sha256, result: decision.value, reason: reason.value.trim(),
            });
            await loadEvaluationRuns(saved.run_id);
            openExperimentDetail(row.case_id);
            $("studio-eval-status").textContent = "已保存人工复核，生成新的回放结果。";
        } catch (error) {
            status.textContent = error.message;
        } finally { button.disabled = false; }
    });
    return form;
}

function renderRetrievalRun(tables) {
    const [overview, ...remaining] = tables;
    const summary = $("eval-rag-tbody");
    const head = summary.closest("table").querySelector("thead tr");
    if (!overview?.length) {
        summary.replaceChildren(emptyRow("暂无检索指标。", head.children.length));
        $("evalRagChart").replaceChildren();
        return;
    }
    head.replaceChildren(...overview[0].map(label => node("th", label, "py-3 px-4")));
    summary.replaceChildren(...overview.slice(1).map(tableRow));
    $("evalRagChart").replaceChildren(...remaining.map((rows, index) => {
        const panel = node("details", null, "trace-panel");
        const table = node("table", null, "w-full text-xs");
        table.append(...rows.map(tableRow));
        panel.append(node("summary", `检索明细 ${index + 1}`), table);
        return panel;
    }));
}

function showJobProgress(job) {
    const percentage = job.total ? Math.round(job.completed * 100 / job.total) : 0;
    const busy = ["queued", "running", "submitting"].includes(job.status);
    $("eval-pipeline-spinner").hidden = !busy;
    $("eval-pipeline-progress").setAttribute("aria-busy", String(busy));
    const label = job.status === "complete" ? "评测已完成"
        : job.status === "error" ? "评测失败" : job.status === "queued" ? "评测排队中" : "正在评测";
    $("eval-pipeline-status").textContent = `${label} ${job.completed}/${job.total}${job.error ? " · " + job.error : ""}`;
    $("eval-pipeline-pct").textContent = `${percentage}%`;
    $("eval-pipeline-bar").style.width = `${percentage}%`;
    $("studio-eval-job-items").replaceChildren(...(job.items || []).map(item => node("li",
        `${item.label} · ${statusLabels[item.result] || (item.ranks ? Object.values(item.ranks).map(v => v ?? "—").join(" / ") : "—")}`)));
}

async function runStudioEvaluation(mode, existing) {
    if (evalJobActive) return;
    const dataset = $("eval-dataset-select").value;
    mode ||= dataset === "retrieval" ? "retrieval" : dataset === 'report_compare' ? 'report_compare' : "live";
    const payload = {mode, run_name: $("studio-run-name").value.trim(), change_notes: $("studio-run-notes").value.trim()};
    const selected = selectedStudioCases();
    if ((mode === "live" || mode === 'report_compare') && !existing) {
        if (!evalCasesReady || !selected.length) return;
        Object.assign(payload, {dataset, case_ids: selected});
        if (mode === 'report_compare') payload.quality_judge = $("studio-report-judge").checked;
    } else if (mode === "replay" || mode === "rerun_failed") {
        payload.source_id = $("studio-eval-source").value;
        if (mode === "replay") {
            if ($("studio-eval-current").checked) payload.dataset = dataset;
            if ($("studio-eval-selected").checked) payload.case_ids = selected;
        }
    }
    evalJobActive = true;
    updateEvalButtons();
    $("eval-pipeline-progress").classList.remove("hidden");
    showJobProgress({status: "submitting", completed: 0, total: 0, error: "正在提交评测…"});
    try {
        let job = existing;
        if (!job) {
            try { job = await studioRequest(`${evaluationRoot}/jobs`, payload); }
            catch (error) {
                if (!error.detail?.job_id) throw error;
                job = await studioRequest(`${evaluationRoot}/jobs/${error.detail.job_id}`);
            }
        }
        showJobProgress(job);
        while (job.status === "queued" || job.status === "running") {
            await new Promise(resolve => setTimeout(resolve, 1500));
            job = await studioRequest(`${evaluationRoot}/jobs/${job.id}`);
            showJobProgress(job);
        }
        if (job.run_id && currentLfTab === "experiments") {
            currentEvalSubTab = job.mode === "retrieval" ? "rag" : currentEvalSubTab === "stream" ? "stream" : "prompt";
            void loadEvaluationRuns(job.run_id);
        }
    } catch (error) {
        $("eval-pipeline-status").textContent = error.message;
    } finally {
        evalJobActive = false;
        $("eval-pipeline-spinner").hidden = true;
        $("eval-pipeline-progress").setAttribute("aria-busy", "false");
        updateEvalButtons();
    }
}

async function enterStudioEvaluation() {
    void loadEvaluationRuns();
    if (!evalCasesReady) void loadStudioCases();
    if (evalJobActive) return;
    try {
        const jobs = await studioRequest(`${evaluationRoot}/jobs`);
        const active = jobs.find(job => job.status === "queued" || job.status === "running");
        if (active) void runStudioEvaluation(active.mode, active);
    } catch (error) { $("studio-eval-status").textContent = error.message; }
}

document.addEventListener("DOMContentLoaded", () => {
    $("btn-run-pipeline").addEventListener("click", () => runStudioEvaluation());
    $("studio-eval-cases").addEventListener("change", updateEvalButtons);
    $("studio-eval-source").addEventListener("change", updateEvalButtons);
    $("studio-eval-selected").addEventListener("change", updateEvalButtons);
    for (const [id, checked] of [["studio-eval-all", true], ["studio-eval-none", false]]) {
        $(id).addEventListener("click", () => {
            for (const input of $("studio-eval-cases").querySelectorAll("input")) input.checked = checked;
            updateEvalButtons();
        });
    }
    $("studio-eval-replay").addEventListener("click", () => runStudioEvaluation("replay"));
    $("studio-eval-retry").addEventListener("click", () => runStudioEvaluation("rerun_failed"));
    for (const id of ["studio-eval-baseline", "studio-eval-result-filter"]) {
        $(id).addEventListener("change", () => openEvaluationRun($("studio-run-select").value));
    }
    updateEvalButtons();
});

