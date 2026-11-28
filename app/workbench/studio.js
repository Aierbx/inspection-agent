"use strict";

const $ = (id) => document.getElementById(id);
const evaluationRoot = "/workbench/evaluation";
const tracesRoot = "/workbench/observability/traces";
let currentLfTab = "experiments";
let currentEvalSubTab = "prompt";
let reportsStore = [];
let modalTempReportId = null;
let activeReportId = null;
let activeVersionId = null;
let activeTurn = null;
let retryTurn = null;
let chatSession = null;
let chatMessages = [];
let generatedReport = null;
const pendingChatQuestions = [];
let reportLoad = 0;
let reportMounting = false;
let restoringReport = false;

function node(tag, value, className) {
    const element = document.createElement(tag);
    if (value != null) element.textContent = value;
    if (className) element.className = className;
    return element;
}

function refreshIcons() {
    window.lucide?.createIcons();
}

async function studioRequest(path, payload, signal) {
    const response = await fetch(path, payload === undefined ? {signal} : {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload), signal,
    });
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        const detail = data.detail;
        const message = Array.isArray(detail) ? detail.map(issue => `${issue.loc.join(".")}：${issue.msg}`).join("；")
            : detail?.message || detail || `请求失败（HTTP ${response.status}）`;
        throw Object.assign(new Error(message), {status: response.status, detail});
    }
    return response.headers.get("content-type")?.includes("text/event-stream") ? response : response.json();
}

const dateText = (date) => date ? new Date(date).toLocaleString("zh-CN") : "—";
const versionNumber = (id) => Number(id?.slice(1));

function reportItem(raw) {
    return {id: raw.session_id, detectionId: raw.event_id, updatedAt: dateText(raw.updated_at || raw.created_at),
        title: raw.batch_id ? `${raw.event_id} · ${raw.batch_id}` : raw.event_id,
        latest: raw.latest_version ?? raw.version, versions: []};
}

async function loadVersions(report) {
    const history = await studioRequest(`/report/sessions/${encodeURIComponent(report.id)}`);
    report.latest = history.latest_version;
    report.versions = [...history.versions].reverse().map(row => ({
        version_id: `v${row.version}`, time: dateText(row.created_at),
        summary: row.restored_from_version ? `恢复自 v${row.restored_from_version}`
            : row.version === history.latest_version ? "最新版本" : "历史版本",
    }));
}

async function mountReport(id, version) {
    const request = ++reportLoad;
    reportMounting = $("chat-send").disabled = true;
    try {
        const current = reportsStore.find(item => item.id === id);
        const report = current ? {...current} : {id};
        await loadVersions(report);
        const selected = version || `v${report.latest}`;
        const detail = await studioRequest(`/report/sessions/${encodeURIComponent(id)}/versions/${versionNumber(selected)}`);
        if (request !== reportLoad) return;
        report.title ||= detail.event_id;
        report.detectionId ||= detail.event_id;
        const target = report.versions.find(item => item.version_id === selected);
        Object.assign(target, {summary: detail.instruction || (detail.version === 1 ? "初始检测报告" : "报告修改"),
            content: detail.draft, evidence: detail.citations.map(c => ({code: `${c.doc_id} · ${c.section}`, snippet: c.quote}))});
        if (current) Object.assign(current, report);
        else reportsStore.push(report);
        activeReportId = id;
        activeVersionId = selected;
        updateChatLayout(true);
    } finally {
        if (request === reportLoad) {
            reportMounting = false;
            $("chat-send").disabled = restoringReport;
        }
    }
}

async function restoreCanvasVersion() {
    if (activeTurn || reportMounting || restoringReport) return;
    const selected = reportsStore.find(item => item.id === activeReportId);
    if (!selected || versionNumber(activeVersionId) === selected.latest) return;
    const version = activeVersionId;
    const button = $("canvas-restore");
    restoringReport = button.disabled = $("chat-send").disabled = $("canvas-version-select").disabled = true;
    button.textContent = "正在恢复…";
    let saved = null;
    try {
        saved = await studioRequest(`/report/sessions/${encodeURIComponent(selected.id)}/restore`, {
            source_version: versionNumber(version), expected_latest_version: selected.latest,
        });
        await mountReport(selected.id, `v${saved.version}`);
        showToast(`已将 ${version} 恢复为最新版 v${saved.version}。`);
    } catch (error) {
        if (error.status === 409) await mountReport(selected.id, version).catch(() => {});
        showToast(saved ? `已保存 v${saved.version}，画布刷新失败：${error.message}` : error.message);
    } finally {
        restoringReport = button.disabled = $("chat-send").disabled = $("canvas-version-select").disabled = false;
        button.textContent = "恢复此版本";
    }
}

function setChatSession(id) {
    chatSession = id || null;
    $("chat-session-badge").textContent = id ? `session: ${id}` : "当前无会话";
}

function resetStudioChat() {
    pendingChatQuestions.length=0;
    if (activeTurn) return;
    retryTurn = null;
    chatMessages = [];
    setChatSession(null);
    renderChatMessages();
}

function lockChat(locked) {
    for (const id of ["chat-new", "canvas-version-select", "canvas-restore", "studio-chat-mode"]) {
        $(id).disabled = locked;
    }
    $("chat-stop").classList.toggle("hidden", !locked);
    $("chat-send").disabled = false;
    $("chat-message-mode").hidden = !locked;
    $("chat-send").querySelector('span').textContent = locked ? '提交' : '发送';
}

async function applyStudioUpdate(turn, update) {
    if (!update || turn.update?.version_id === update.version_id) return;
    turn.update = update;
    turn.answer.tools = [{name: "update_report", detail: `已保存 v${update.version_id}`}];
    try { await mountReport(update.report_id, `v${update.version_id}`); }
    catch (error) { showToast(`已保存 v${update.version_id}，读取画布失败：${error.message}`); }
    renderChatMessages();
}

async function readStudioStream(response, onEvent) {
    if (!response.body) throw new Error("浏览器未收到流式响应。");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let completed = false;
    try {
        while (true) {
            const {value, done} = await reader.read();
            buffer += decoder.decode(value, {stream: !done});
            const frames = buffer.split(/\r?\n\r?\n/);
            buffer = frames.pop();
            if (done && buffer.trim()) frames.push(buffer);
            for (const frame of frames) {
                const data = frame.split(/\r?\n/).filter(line => line.startsWith("data:"))
                    .map(line => line.slice(5).trimStart()).join("\n");
                if (!data) continue;
                const event = JSON.parse(data);
                await onEvent(event);
                if (event.type === "done") completed = true;
            }
            if (done) break;
        }
        if (!completed) throw new Error("流式响应意外中断。");
    } finally {
        await reader.cancel().catch(() => {});
    }
}

let steeringSubmitBusy=false;
async function submitChatSupplement(content) {
    if (steeringSubmitBusy) return;
    const input=$('chat-input');
    const turn=activeTurn;
    if ($('chat-message-mode').value === 'independent') {
        if (pendingChatQuestions.length>=3) return showToast('独立问题队列最多 3 条。');
        pendingChatQuestions.push(content);input.value='';
        return showToast(`已排队 ${pendingChatQuestions.length} 条独立问题，当前轮结束后发送。`);
    }
    steeringSubmitBusy=true;
    $('chat-send').disabled=true;
    try {
        const accepted=await studioRequest(`/chat/turns/${turn.id}/instructions`,{
            content,scope:'auto',instruction_id:crypto.randomUUID()});
        if (input.value.trim()===content) input.value='';
        const position=chatMessages.indexOf(turn.answer);
        chatMessages.splice(position<0?chatMessages.length:position,0,{role:'user',content:'补充要求：'+content});
        renderChatMessages();showToast(`补充要求 #${accepted.revision} 已接收，将在安全边界应用。`);
    } catch (error) { showToast(error.message); }
    finally { steeringSubmitBusy=false; $('chat-send').disabled=false; }
}

async function sendChatMessage(queuedContent = null) {
    const input = $("chat-input");
    const content = typeof queuedContent==='string' ? queuedContent : input.value.trim();
    if (!content || reportMounting || restoringReport) return;
    if (activeTurn) return submitChatSupplement(content);
    const selection = {report_id: activeReportId, version_id: activeVersionId ? versionNumber(activeVersionId) : null};
    const sameTurn = retryTurn?.content === content && retryTurn.report_id === selection.report_id
        && retryTurn.version_id === selection.version_id;
    const id = sameTurn ? retryTurn.id : crypto.randomUUID();
    retryTurn = null;
    const answer = {role: "assistant", content: "", loading: "正在回答…"};
    const turn = activeTurn = {id, answer, controller: new AbortController()};
    $('chat-message-mode').value='supplement';
    const payload = {...selection, request_id: id, session_id: chatSession, messages: [{role: "user", content}]};
    lockChat(true);
    if (typeof queuedContent!=='string') input.value = "";
    chatMessages.push({role: "user", content}, answer);
    renderChatMessages();
    try {
        const mode = $("studio-chat-mode").value;
        if (mode === "complete") {
            const result = await studioRequest("/chat", payload, turn.controller.signal);
            setChatSession(result.session_id);
            answer.traceId = result.trace_id;
            answer.content = result.reply;
            await applyStudioUpdate(turn, result.report_updated);
        } else {
            const response = await studioRequest(`/chat/stream?strategy=${mode}`, payload, turn.controller.signal);
            await readStudioStream(response, async event => {
                if (event.type === "session") {
                    setChatSession(event.session_id);
                    answer.traceId = event.trace_id;
                } else if (event.type === "delta") {
                    answer.loading = null;
                    answer.content += event.text || "";
                    renderChatMessages();
                } else if (event.type === 'instructions_applied') {
                    answer.content='';
                    answer.loading=`正在按补充要求 #${event.revision} 调整回答…`;
                    renderChatMessages();
                } else if (event.type === "step" && mode === "B" && answer.content) {
                    answer.content = "";
                    answer.loading = "正在回答…";
                    renderChatMessages();
                } else if (event.type === "report_updated") {
                    await applyStudioUpdate(turn, event);
                } else if (event.type === "error") {
                    throw new Error(event.message || "生成回答失败。");
                } else if (event.type === "done" && event.status === "cancelled") {
                    answer.content = "本轮已停止。";
                }
            });
        }
        if (!answer.content) answer.content = turn.update ? `已保存 v${turn.update.version_id}。` : "本轮已结束。";
    } catch (error) {
        await turn.stopPromise;
        if (!turn.cancelled) {
            answer.content = turn.update ? `回复中断，报告已保存为 v${turn.update.version_id}。` : error.message;
            if (!turn.update) {
                if (!input.value.trim()) input.value = content;
                if (!error.status || error.status === 409) retryTurn = {...selection, id, content};
            }
        }
    } finally {
        await turn.stopPromise;
        answer.loading = null;
        activeTurn = null;
        lockChat(false);
        renderChatMessages();
        if (pendingChatQuestions.length) void sendChatMessage(pendingChatQuestions.shift());
    }
}

function stopStudioChat() {
    const turn = activeTurn;
    if (!turn || turn.stopPromise) return;
    $("chat-stop").disabled = true;
    turn.stopPromise = (async () => {
        try {
            const result = await studioRequest(`/chat/turns/${turn.id}/cancel`, {});
            if (result.status !== "complete") {
                turn.cancelled = true;
                turn.controller.abort();
            }
            await applyStudioUpdate(turn, result.report_updated);
            if (!turn.cancelled) return;
            turn.answer.loading = null;
            turn.answer.content = turn.update ? `已停止回复，报告已保存为 v${turn.update.version_id}。` : "本轮已停止。";
            renderChatMessages();
        } catch (error) {
            showToast(`停止失败：${error.message}`);
        } finally {
            $("chat-stop").disabled = false;
            turn.stopPromise = null;
        }
    })();
}

const sampleDetection = {
    schema_version: "1.0", event_id: "DEMO-INSPECTION-001", production_line_id: "LINE-01",
    product_model: "MODEL-01", batch_id: "BATCH-001", inspection_device_id: "CAM-01",
    quality_metrics: {inspected_count: 20, qualified_count: 19, unqualified_count: 1, defect_rate: 0.05},
    defect_result: [{defect_type: "scratch", defect_description: "检测到一件产品存在表面划痕",
        defect_count: 1, affected_product_count: 1, avg_confidence: 0.91,
        min_confidence: 0.91, max_confidence: 0.91, evidence_refs: []}],
};

function cycleSampleDetectionJson() {
    $("report-json-input").value = JSON.stringify({...sampleDetection, triggered_at: new Date().toISOString()}, null, 2);
}

async function submitDetection(existingJob = null) {
    const button = $("btn-push-upstream");
    if (button.disabled) return;
    const text = $("upstream-status-text");
    $("upstream-status-card").classList.remove("hidden");
    $("upstream-task-id").textContent = "";
    $("upstream-status-dot").classList.add("animate-pulse");
    text.textContent = "正在生成报告…";
    button.disabled = true;
    try {
        const payload = existingJob ? null : JSON.parse($("report-json-input").value);
        generatedReport = await pollStudioReportJob(payload, existingJob);
        $("report-result").classList.remove("hidden");
        $("report-empty").classList.add("hidden");
        $("gen-report-title").textContent = generatedReport.event_id;
        $("gen-report-markdown").innerHTML = renderMarkdown(generatedReport.draft);
        $("gen-report-evidence").replaceChildren(...generatedReport.citations.map(c =>
            node("p", `${c.doc_id} · ${c.section} · ${c.quote}`, "p-3")));
        if (!generatedReport.citations.length) $("gen-report-evidence").textContent = "暂无已核验引用。";
        $("upstream-task-id").textContent = generatedReport.session_id;
        text.textContent = `已生成 v${generatedReport.version}。`;
        if (generatedReport.trace_id) text.append(" · ", traceButton(generatedReport.trace_id));
        if (generatedReport.quality_checks) {
            $("gen-report-evidence").append(detailPanel('代码质检与生成指标',{
                strategy:generatedReport.generation_strategy,checks:generatedReport.quality_checks,
                metrics:generatedReport.engineering_metrics}));
        }
    } catch (error) {
        text.textContent = `生成失败：${error.message}`;
    } finally {
        button.disabled = false;
        $("upstream-status-dot").classList.remove("animate-pulse");
    }
}

async function openGeneratedReportInChat() {
    if (!generatedReport) return;
    if (restoringReport) return showToast("正在恢复报告版本。");
    if (activeTurn) return showToast("请等待当前对话结束，或先点击停止。");
    try {
        await mountReport(generatedReport.session_id, `v${generatedReport.version}`);
        switchTopView("workspace");
    } catch (error) { showToast(error.message); }
}
