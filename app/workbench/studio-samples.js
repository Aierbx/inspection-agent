"use strict";
let editingSample = null;
let traceQuick = "all";
let activeDrawerTrace = null;
let storedSamples = [];

function setTraceQuick(value) {
    traceQuick = value;
    renderLfTracesTable();
}

async function editTraceSample(id) {
    const dialog = $("studio-sample-dialog");
    $("sample-save-status").textContent = "";
    try {
        const data = await studioRequest("/workbench/samples/" + id);
        editingSample = id;
        $("sample-new-input").hidden = true;
        const curated = data.curated;
        $("sample-title").value = curated?.case.title || "追踪回归 " + id.slice(0, 8);
        $("sample-expect").value = JSON.stringify(curated?.case.expect || {}, null, 2);
        $("sample-checks").value = (curated?.case.manual_checks || []).join("\n");
        $("sample-reference").value = curated?.case.reference_answer || "";
        $("sample-state").value = curated?.state || "draft";
        $("sample-missing").textContent = (data.execution.missing || []).join("；") || "确认预期行为后可启用实时复测。";
        $("sample-actual").textContent = JSON.stringify(data.execution, null, 2);
        dialog.showModal();
    } catch (error) { showToast(error.message); }
}

async function loadTraceSamples() {
    try {
        storedSamples = await studioRequest("/workbench/samples");
        $("studio-samples-list").replaceChildren(...storedSamples.map(row => {
            const card = node("div", null, "trace-panel flex flex-wrap gap-3");
            card.append(node("span", row.case.title + " · " + ({draft: "待确认", enabled: "已启用", disabled: "已停用"})[row.state]));
            const edit = node("button", "查看与编辑", "text-indigo-500");
            edit.onclick = () => editTraceSample(row.trace_id);
            const replay = node("button", "评判原始结果", "text-indigo-500");
            replay.onclick = async () => {
                replay.disabled = true;
                try {
                    const result = await studioRequest("/workbench/samples/" + row.trace_id + "/replay", {});
                    await loadEvaluationRuns(result.run_id);
                } catch (error) { showToast(error.message); }
                finally { replay.disabled = false; }
            };
            card.append(edit, replay, traceButton(row.trace_id));
            return card;
        }));
        if (!storedSamples.length) $("studio-samples-list").textContent = "从链路追踪中收录问题和结果，再确认预期行为。";
        if ($("dataset-cases-tbody")) void refreshExperimentDataset();
    } catch (error) { $("studio-samples-list").textContent = error.message; }
}

function exportTraceSamples() {
    const rows = experimentCases;
    if (!rows.length) return showToast("当前题库没有可导出的用例。");
    const blob = new Blob([rows.map(row => JSON.stringify(row.case)).join("\n") + "\n"], {type: "application/jsonl"});
    const url = URL.createObjectURL(blob);
    const link = node("a");
    link.href = url;
    link.download = "trace-regression.jsonl";
    link.click();
    URL.revokeObjectURL(url);
}

document.addEventListener("DOMContentLoaded", () => {
    $("studio-add-sample").onclick = () => activeDrawerTrace && editTraceSample(activeDrawerTrace);
    $("studio-sample-form").onsubmit = async event => {
        event.preventDefault();
        const button = event.submitter;
        button.disabled = true;
        try {
            const response = await fetch(editingSample ? "/workbench/samples/" + editingSample : "/workbench/samples", {
                method: editingSample ? "PUT" : "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({
                    ...(!editingSample ? {input: JSON.parse($("sample-input").value)} : {}),
                    title: $("sample-title").value, expect: JSON.parse($("sample-expect").value),
                    manual_checks: $("sample-checks").value.split("\n").map(s => s.trim()).filter(Boolean),
                    reference_answer: $("sample-reference").value, state: $("sample-state").value,
                }),
            });
            const result = await response.json();
            if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : JSON.stringify(result.detail));
            if (!editingSample) {
                editingSample = result.trace_id;
                $("sample-new-input").hidden = true;
                selectExperimentDataset("traces");
            }
            $("sample-save-status").textContent = "已保存 " + result.case_id;
            await loadTraceSamples();
            if ($("eval-dataset-select").value === "traces") await loadStudioCases();
            for (const trace of listedTraces) if ((trace.traceId || trace.id) === editingSample) trace.in_dataset = true;
            renderLfTracesTable();
        } catch (error) { $("sample-save-status").textContent = error.message; }
        finally { button.disabled = false; }
    };
    void loadTraceSamples();
});
