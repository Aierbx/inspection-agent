"use strict";
let experimentRun = null;
let experimentBaseline = null;
let experimentFilter = "all";
let experimentCases = [];
let experimentDatasetRequest = 0;

function selectExperimentDataset(value) {
    $("eval-dataset-select").value = value;
    onDatasetChange(value);
    void refreshExperimentDataset();
}

function switchExperimentView(view) {
    for (const name of ["eval", "dataset"]) {
        $("view-" + name).classList.toggle("hidden", view !== name);
        $("tab-btn-" + name).setAttribute("aria-pressed", String(view === name));
    }
    if (view === "dataset") void refreshExperimentDataset();
}

function toggleExperimentAdvanced() {
    $("studio-eval-operations").classList.toggle("hidden");
}

function selectExperimentCases() {
    const inputs = [...$("studio-eval-cases").querySelectorAll("input")];
    const checked = !inputs.every(input => input.checked);
    inputs.forEach(input => { input.checked = checked; });
    updateEvalButtons();
}

function comparableCase(row, baseline) {
    return baseline && JSON.stringify(row.input) === JSON.stringify(baseline.input);
}

function experimentTrend(row, baseline) {
    if (!baseline) return "无基线";
    if (!comparableCase(row, baseline)) return "输入不同";
    if (row.result === "pass" && ["fail", "error"].includes(baseline.result)) return "修复转绿";
    if (["fail", "error"].includes(row.result) && baseline.result === "pass") return "退化变红";
    if (row.result !== baseline.result) return "状态变化";
    return "持平";
}

function setExperimentFilter(filter) {
    experimentFilter = filter;
    if (experimentRun) renderExperimentResults(experimentRun, experimentBaseline);
}

function renderExperimentResults(run, baseline) {
    experimentRun = run;
    experimentBaseline = baseline;
    const rows = run.results || [];
    const old = new Map((baseline?.results || []).map(row => [row.case_id, row]));
    const aligned = rows.filter(row => comparableCase(row, old.get(row.case_id)));
    $("align-hint-text").textContent = baseline
        ? `同输入对齐 ${aligned.length}/${rows.length} 题 · 断言标准见详情` : "选择基准结果后逐题对比";
    const passed = rows.filter(row => row.result === "pass").length;
    $("kpi-pass-rate").textContent = rows.length ? (passed / rows.length * 100).toFixed(1) + "%" : "—";
    $("kpi-pass-fraction").textContent = `(${passed}/${rows.length} 题)`;
    const automatic = automaticResultSummary(rows);
    $("kpi-auto-pass").textContent = `自动检查通过率：${automatic.total ? (automatic.passed / automatic.total * 100).toFixed(1) + '%' : '—'}（${automatic.passed}/${automatic.total}题）`;
    $("kpi-review-coverage").textContent = `失败 ${rows.filter(row=>row.result === 'fail').length} 题；执行错误 ${rows.filter(row=>row.result === 'error').length} 题。无人工结论时按自动断言判定。`;
    const confirmed = aligned.filter(row => old.get(row.case_id).result);
    const delta = confirmed.length ? (confirmed.filter(row => row.result === "pass").length
        - confirmed.filter(row => old.get(row.case_id).result === "pass").length) / confirmed.length * 100 : null;
    $("kpi-pass-diff").textContent = delta == null ? "暂无可比基线" : `${delta >= 0 ? "+" : ""}${delta.toFixed(1)} 个百分点（同输入题）`;
    const routing = rows.flatMap(row => (row.checks || []).filter(check => check.name === "canvas_routing"));
    $("kpi-trigger-rate").textContent = routing.length
        ? (routing.filter(check => check.result === "pass").length / routing.length * 100).toFixed(1) + "%" : "未评测";
    $("kpi-trigger-diff").textContent = `覆盖 ${routing.length} 条画布路由断言`;
    const semanticScores = (run.report_comparison?.pairs || []).flatMap(pair => pair.judge ? Object.values(pair.judge.scores).map(score=>score.faithfulness) : []);
    $("kpi-grounding").textContent = semanticScores.length ? (semanticScores.reduce((a,b)=>a+b,0)/semanticScores.length).toFixed(2)+' / 5' : "未自动评测";
    $("kpi-grounding-diff").textContent = semanticScores.length ? `LLM 盲评，覆盖 ${semanticScores.length} 份报告；分方案见对比表` : "人工标准和复核结论见详情";
    $("kpi-cnt-improved").textContent = rows.filter(row => experimentTrend(row, old.get(row.case_id)) === "修复转绿").length;
    $("kpi-cnt-regressed").textContent = rows.filter(row => experimentTrend(row, old.get(row.case_id)) === "退化变红").length;
    const failed = rows.filter(row => ["fail", "error"].includes(row.result)).length;
    $("adv-fail-count").textContent = failed;
    $("adv-fail-btn-num").textContent = failed;
    const labels = {all: "全部", fail: "失败", error: "错误", pass: "通过",
        improved: "修复转绿", regressed: "退化变红"};
    $("case-filter-pills").replaceChildren(...Object.entries(labels).map(([key, label]) => {
        const button = node("button", label, "px-2.5 py-1 rounded-lg border border-slate-600 text-xs");
        button.setAttribute("aria-pressed", String(experimentFilter === key));
        button.onclick = () => setExperimentFilter(key);
        return button;
    }));
    const filtered = rows.filter(row => experimentFilter === "all" || row.result === experimentFilter
        || experimentFilter === "improved" && experimentTrend(row, old.get(row.case_id)) === "修复转绿"
        || experimentFilter === "regressed" && experimentTrend(row, old.get(row.case_id)) === "退化变红");
    $("eval-cases-tbody").replaceChildren(...(filtered.length ? filtered.map(row => {
        const base = old.get(row.case_id);
        const title = node("button", row.case_id + " · " + (row.title || ""), "text-left text-indigo-400");
        title.onclick = () => openExperimentDetail(row.case_id);
        const details = node("button", "查看对比", "text-indigo-400");
        details.onclick = title.onclick;
        return tableRow([title, statusLabels[base?.result] || "—", statusLabels[row.result] || "历史样本",
            experimentTrend(row, base), (row.checks || []).map(c => c.name + " · " + (c.result === 'not_applied' ? '仅参考' : statusLabels[c.result] || c.result)).join(" / "), details]);
    }) : [emptyRow("暂无符合条件的题目。", 6)]));
    $("studio-eval-source").value = run.id || $("studio-eval-source").value;
    updateEvalButtons();
}

function closeExperimentDetail() {
    $("detail-drawer").classList.add("hidden");
    $("detail-drawer").classList.remove("flex");
    $("drawer-backdrop").classList.add("hidden");
}

function openExperimentDetail(id) {
    const row = experimentRun.results.find(row => row.case_id === id);
    if (!row) return;
    const old = experimentBaseline?.results.find(row => row.case_id === id);
    $("detail-drawer").classList.remove("hidden");
    $("detail-drawer").classList.add("flex");
    $("drawer-backdrop").classList.remove("hidden");
    $("drawer-case-id").textContent = id;
    $("drawer-case-title").textContent = row.title || id;
    $("drawer-trend-badge").textContent = experimentTrend(row, old);
    $("drawer-query").textContent = JSON.stringify(row.input, null, 2);
    $("drawer-assertions").replaceChildren(detailPanel("本次预期与断言", {expect: row.expect, checks: row.checks}));
    if (old) $("drawer-assertions").append(detailPanel("基线预期与断言", {expect: old.expect, checks: old.checks}));
    $("drawer-judge-score").textContent = statusLabels[row.result] || "历史样本";
    const reason = $("drawer-judge-reason");
    reason.replaceChildren();
    if (row.error) reason.append(node("p", row.error));
    for (const check of row.checks || []) {
        const panel = detailPanel((check.result === 'not_applied' ? '参考标准（未提交人工结论）' : statusLabels[check.result] || check.result) + " · " + check.name, check.detail);
        if (check.name === "semantic_review" && row.answer_sha256) {
            panel.open = true;
            panel.append(renderStudioReview(experimentRun.id, row, check));
        }
        reason.append(panel);
    }
    $("drawer-base-ver").textContent = experimentBaseline?.id || "未选择";
    $("drawer-curr-ver").textContent = experimentRun.id;
    $("drawer-base-status").textContent = statusLabels[old?.result] || "—";
    $("drawer-curr-status").textContent = statusLabels[row.result] || "—";
    showMarkdown($("drawer-base-output"), old?.actual?.text || "暂无对应基线回答。");
    showMarkdown($("drawer-curr-output"), row.actual?.text || "本次没有回答正文。");
    const trace = studioTraceId(row.actual);
    if (trace) {
        const button = traceButton(trace);
        button.onclick = () => { closeExperimentDetail(); void openLfDrawer(trace); };
        $("drawer-curr-output").append(button);
    }
    for (const turn of row.actual?.canvas_turns || []) {
        $("drawer-curr-output").append(detailPanel(`最新版 v${turn.before} → v${turn.after} · ${turn.message}`, turn.reply, true));
    }
    for (const version of row.actual?.versions || []) {
        $("drawer-curr-output").append(detailPanel(`报告 v${version.version}`, version.draft, true));
    }
    if (row.actual?.retrieved_sources || row.actual?.citations) $("drawer-curr-output").append(
        detailPanel("证据与引用", row.actual.retrieved_sources || row.actual.citations));
}

async function refreshExperimentDataset() {
    const request = ++experimentDatasetRequest;
    const selector = $("eval-dataset-select");
    const dataset = selector.value;
    $("experiment-dataset-select").replaceChildren(...[...selector.options].map(option => new Option(option.text, option.value)));
    $("experiment-dataset-select").value = dataset;
    $("experiment-dataset-title").textContent = selector.selectedOptions[0].text;
    try {
        storedSamples = await studioRequest("/workbench/samples");
        if (request !== experimentDatasetRequest) return;
        if (dataset === "retrieval") {
            experimentCases = [];
            $("dataset-cases-tbody").replaceChildren(emptyRow("四路检索题集由项目文件维护，结果在评测视图查看。", 4));
            return;
        }
        const rows = dataset === "traces" ? storedSamples
            : (await studioRequest(evaluationRoot + "/cases?dataset=" + dataset)).map(c => ({case: c, state: "enabled"}));
        if (request !== experimentDatasetRequest) return;
        experimentCases = rows;
        $("dataset-cases-tbody").replaceChildren(...(rows.length ? rows.map(row => {
            const toggle = node("button", ({enabled: "已启用", draft: "待确认", disabled: "已停用"})[row.state], "text-emerald-400");
            toggle.disabled = !row.trace_id;
            toggle.onclick = () => toggleExperimentCase(row);
            const actions = node("div", null, "flex flex-wrap gap-3");
            if (row.trace_id) {
                const edit = node("button", "编辑标准", "text-indigo-400");
                edit.onclick = () => editTraceSample(row.trace_id);
                actions.append(edit);
                if (!row.trace_id.startsWith("manual-")) actions.append(traceButton(row.trace_id));
                const replay = node("button", "重判原始结果", "text-amber-400");
                replay.onclick = async () => {
                    try {
                        const result = await studioRequest("/workbench/samples/" + row.trace_id + "/replay", {});
                        switchExperimentView("eval");
                        await loadEvaluationRuns(result.run_id);
                    } catch (error) { showToast(error.message); }
                };
                if (!row.trace_id.startsWith("manual-")) actions.append(replay);
            } else actions.append(node("span", "项目固定评测用例"));
            return tableRow([toggle, row.case.case_id + " · " + row.case.title,
                JSON.stringify(row.case.expect) + " " + (row.case.manual_checks || []).join(" / "), actions]);
        }) : [emptyRow("暂无用例，可从链路追踪收录或新增题目。", 4)]));
    } catch (error) {
        if ($("dataset-cases-tbody")) $("dataset-cases-tbody").replaceChildren(emptyRow(error.message, 4));
    }
}

async function toggleExperimentCase(row) {
    try {
        const response = await fetch("/workbench/samples/" + row.trace_id, {method: "PUT",
            headers: {"Content-Type": "application/json"}, body: JSON.stringify({
                title: row.case.title, expect: row.case.expect, manual_checks: row.case.manual_checks,
                reference_answer: row.case.reference_answer || "", state: row.state === "enabled" ? "disabled" : "enabled",
            })});
        const data = await response.json();
        if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
        await refreshExperimentDataset();
        await loadStudioCases();
    } catch (error) { showToast(error.message); }
}

function newExperimentCase() {
    editingSample = null;
    $("sample-title").value = "";
    $("sample-new-input").hidden = false;
    $("sample-input").value = JSON.stringify({messages: [{role: "user", content: ""}]}, null, 2);
    $("sample-expect").value = "{}";
    $("sample-checks").value = "";
    $("sample-reference").value = "";
    $("sample-state").value = "draft";
    $("sample-actual").textContent = "手动新增题目尚未执行。";
    $("sample-save-status").textContent = "";
    $("sample-missing").textContent = "填写聊天输入和预期标准；首次实时执行后查看结果。";
    $("studio-sample-dialog").showModal();
}

document.addEventListener("keydown", event => { if (event.key === "Escape") closeExperimentDetail(); });
