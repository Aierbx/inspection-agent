"use strict";

const byId = (id) => document.getElementById(id);
const nav = [...document.querySelectorAll("[data-page]")];
const tasks = new Map();
let currentReport = null;
let reportHistory = null;
let reportRequest = 0;
let activeChat = null;
let retryChat = null;
let sessionId = null;
let observability = {};

function navigate() {
    const route = location.hash.slice(1).split("?")[0];
    const pageId = route === "chat" ? "reports" : route;
    const active = nav.find((link) => link.dataset.page === pageId) || nav[0];
    byId("breadcrumb").textContent = active.textContent;
    for (const link of nav) {
        const selected = link === active;
        byId(link.dataset.page).hidden = !selected;
        if (selected) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
    }
}

window.addEventListener("hashchange", navigate);
navigate();

function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (className) element.className = className;
    return element;
}

function feedback(id, message, error = false) {
    byId(id).textContent = message;
    byId(id).toggleAttribute("data-error", error);
}

function webUrl(value) {
    try {
        const url = new URL(value);
        return ["http:", "https:"].includes(url.protocol) ? url : null;
    } catch {
        return null;
    }
}

function showTrace(container, id) {
    container.replaceChildren();
    if (!id) return;
    const link = node("a", "查看本次 Langfuse 追踪");
    link.href = `#evaluation?trace=${encodeURIComponent(id)}`;
    container.append(link);
}

async function loadObservability() {
    try {
        const response = await fetch("/workbench/config");
        if (!response.ok) throw new Error();
        observability = await response.json();
        const base = webUrl(observability.langfuse_url);
        if (base) {
            for (const id of ["observability-link", "tools-observability-link"]) {
                const link = byId(id);
                link.href = base.href;
                link.hidden = false;
            }
        }
        byId("observability-status").textContent = observability.langfuse_enabled
            ? "服务端已启用调用追踪。"
            : "服务端尚未配置 Langfuse 密钥。";
    } catch {
        byId("observability-status").textContent = "无法读取服务端追踪配置。";
    }
}

loadObservability();

async function post(path, payload, signal) {
    const response = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload), signal
    });
    if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        const detail = Array.isArray(error.detail)
            ? error.detail.map((item) => `${item.loc.join(".")}: ${item.msg}`).join("；")
            : error.detail;
        const failure = new Error(detail || `请求失败 (${response.status})`);
        failure.status = response.status;
        throw failure;
    }
    return response;
}

const example = {
    schema_version: "1.0", event_id: "DEMO-W-21", production_line_id: "LINE-DEMO",
    product_model: "PIPE-DEMO", batch_id: "BATCH-DEMO", inspection_device_id: "UT-DEMO",
    triggered_at: "2026-11-25T09:00:00+08:00",
    quality_metrics: { inspected_count: 12 },
    defect_result: [{
        defect_type: "气孔", defect_description: "焊口 W-21 · 孤立气孔，等效直径 1.4 mm",
        defect_count: 1, affected_product_count: 1,
        min_confidence: 0.78, avg_confidence: 0.81, max_confidence: 0.84, evidence_refs: []
    }]
};

function activeTask() {
    return tasks.get(byId("task-choice").value);
}

function renderTask() {
    const task = activeTask();
    const details = byId("task-details");
    if (!task) return;
    details.classList.remove("empty");
    const facts = node("dl", undefined, "facts");
    for (const [label, value] of [["事件编号", task.event_id], ["批次", task.batch_id],
        ["生产线", task.production_line_id], ["检测设备", task.inspection_device_id], ["产品型号", task.product_model]]) {
        facts.append(node("dt", label), node("dd", value ?? "—"));
    }
    const defects = node("ul", undefined, "defects");
    for (const defect of task.defect_result) {
        const confidence = Number.isFinite(defect.min_confidence)
            ? ` · 最低置信度 ${defect.min_confidence.toFixed(2)}` : "";
        defects.append(node("li", `${defect.defect_type || "缺陷"} · ${defect.defect_description || "无描述"}${confidence}`));
    }
    details.replaceChildren(facts, defects);
    byId("generate-report").disabled = false;
}

function importTask(raw) {
    const data = JSON.parse(raw);
    if (!data || typeof data.event_id !== "string" || !data.event_id.trim()
        || !Array.isArray(data.defect_result) || data.defect_result.some((defect) => !defect || typeof defect !== "object")) {
        throw new Error("请导入包含 event_id 和 defect_result 的检测结果对象。");
    }
    tasks.set(data.event_id, data);
    const select = byId("task-choice");
    select.replaceChildren(...[...tasks.keys()].map((id) => new Option(id, id)));
    select.disabled = false;
    select.value = data.event_id;
    renderTask();
    feedback("task-message", `已导入任务 ${data.event_id}`);
}

byId("task-form").addEventListener("submit", (event) => {
    event.preventDefault();
    try { importTask(byId("task-json").value); }
    catch (error) { feedback("task-message", error.message, true); }
});
byId("task-file").addEventListener("change", async (event) => {
    const file = event.currentTarget.files[0];
    if (!file) return;
    try {
        byId("task-json").value = await file.text();
        importTask(byId("task-json").value);
    } catch (error) { feedback("task-message", error.message, true); }
    finally { byId("task-file").value = ""; }
});
byId("demo-task").addEventListener("click", () => {
    const raw = JSON.stringify(example, null, 2);
    byId("task-json").value = raw;
    importTask(raw);
});
byId("task-choice").addEventListener("change", renderTask);

function renderReport() {
    const draft = byId("report-draft");
    const status = byId("report-status");
    const event = byId("report-event");
    byId("report-empty").hidden = Boolean(currentReport);
    draft.hidden = status.hidden = event.hidden = !currentReport;
    byId("report-evidence").hidden = !currentReport;
    showTrace(byId("report-trace"), currentReport?.trace_id);
    byId("canvas-chat-context").textContent = !currentReport ? "当前为普通对话，可在左侧选择报告。"
        : `已挂载 ${currentReport.event_id} · v${currentReport.version} · ${currentReport.version === reportHistory?.latest_version ? "可问答或修改" : "历史版本，只可问答"}`;
    if (!currentReport) return;
    event.textContent = `检测事件 ${currentReport.event_id} · v${currentReport.version}`
        + (currentReport.instruction ? ` · 修改意见：${currentReport.instruction}` : "");
    const pending = currentReport.status === "needs_review";
    status.textContent = pending ? "待复核" : "草稿";
    status.classList.toggle("pending", pending);
    showMarkdown(draft, currentReport.draft);
    byId("report-citations").replaceChildren(...(currentReport.citations.length
        ? currentReport.citations.map((item) => node("li", `${item.doc_id} · ${item.section}：${item.quote}`))
        : [node("li", "本次报告没有已核验的引用。")]));
}

async function getReportData(path) {
    const response = await fetch(path);
    if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "无法读取报告。");
    return response.json();
}

const reportUrl = (session) => `/report/sessions/${encodeURIComponent(session)}`;

async function showReportVersion(session, version, requestId) {
    const draft = await getReportData(`${reportUrl(session)}/versions/${version}`);
    if (requestId !== reportRequest) return;
    currentReport = draft;
    renderReport();
    feedback("report-load-status", "");
}

async function loadReportHistory(session, preferredVersion) {
    const requestId = ++reportRequest;
    currentReport = null;
    reportHistory = null;
    const versions = byId("report-version");
    versions.replaceChildren(new Option("暂无版本", ""));
    versions.disabled = true;
    renderReport();
    if (!session) {
        feedback("report-load-status", "");
        return;
    }
    feedback("report-load-status", "正在读取报告…");
    try {
        const history = await getReportData(reportUrl(session));
        if (requestId !== reportRequest) return;
        reportHistory = history;
        versions.replaceChildren(...history.versions.map(({ version }) =>
            new Option(`v${version}${version === history.latest_version ? "（最新）" : ""}`, version)));
        versions.value = history.versions.some(({ version }) => version === preferredVersion) ? preferredVersion : history.latest_version;
        versions.disabled = Boolean(activeChat);
        await showReportVersion(session, versions.value, requestId);
    } catch (error) {
        if (requestId === reportRequest) feedback("report-load-status", error.message, true);
    }
}

async function loadReports(preferredSession, preferredVersion) {
    const choice = byId("report-choice");
    const requestId = ++reportRequest;
    const selected = preferredSession || choice.value;
    try {
        const entries = await getReportData("/report/sessions");
        if (requestId !== reportRequest) return;
        choice.replaceChildren(new Option("暂不挂载报告", ""), ...entries.map((entry) => new Option(
            `${entry.event_id} · ${entry.batch_id} · ${new Date(entry.updated_at).toLocaleString()}`, entry.session_id)));
        choice.disabled = !entries.length || Boolean(activeChat);
        if (entries.some((entry) => entry.session_id === selected)) choice.value = selected;
        await loadReportHistory(choice.value, preferredVersion);
    } catch (error) {
        if (requestId === reportRequest) feedback("report-load-status", error.message, true);
    }
}

function enterReports() {
    if (["#reports", "#chat"].includes(location.hash) && !activeChat) loadReports();
}

window.addEventListener("hashchange", enterReports);
enterReports();
byId("report-choice").addEventListener("change", () => {
    loadReportHistory(byId("report-choice").value);
});
byId("report-version").addEventListener("change", async () => {
    const requestId = ++reportRequest;
    currentReport = null;
    renderReport();
    feedback("report-load-status", "正在读取版本…");
    try {
        await showReportVersion(byId("report-choice").value, byId("report-version").value, requestId);
    } catch (error) {
        if (requestId === reportRequest) feedback("report-load-status", error.message, true);
    }
});

byId("generate-report").addEventListener("click", async () => {
    const task = activeTask();
    if (!task) return;
    const controls = ["generate-report", "task-choice", "task-file", "demo-task"].map(byId);
    controls.push(byId("task-form").querySelector("button[type='submit']"));
    controls.forEach((control) => { control.disabled = true; });
    feedback("task-message", "正在生成并核验报告…");
    try {
        const response = await post("/report/generate", task);
        const report = await response.json();
        feedback("task-message", "报告草稿已生成。");
        history.pushState(null, "", "#reports");
        navigate();
        await loadReports(report.session_id, report.version);
    } catch (error) {
        feedback("task-message", error.message, true);
    } finally {
        controls.forEach((control) => { control.disabled = false; });
    }
});

function changeSession(id) {
    sessionId = id;
    byId("chat-session").textContent = id ? `会话 ${id}` : "新会话";
}

function addMessage(who, text) {
    const log = byId("chat-log");
    log.querySelector(".empty")?.remove();
    const entry = node("article", undefined, `message ${who}`);
    const body = node("div", text, "message-body");
    const trace = node("div", undefined, "trace");
    entry.append(node("strong", who === "user" ? "你" : "质检助手"), body, trace);
    log.append(entry);
    log.scrollTop = log.scrollHeight;
    return { body, trace };
}

async function applyReportUpdate(change, turn) {
    if (!change || turn.updated?.version_id === change.version_id) return;
    turn.updated = change;
    await loadReports(change.report_id, change.version_id);
}

async function streamChat(payload, answer, turn) {
    const response = await post("/chat/stream?strategy=A", payload, turn.controller.signal);
    if (!response.body) throw new Error("浏览器未收到流式响应。");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let doneEvent = false;
    let text = "";
    let traceId = null;
    const handle = async (frame) => {
        const data = frame.split(/\r?\n/).filter((line) => line.startsWith("data:"))
            .map((line) => line.slice(5).trimStart()).join("\n");
        if (!data) return;
        const event = JSON.parse(data);
        if (event.type === "session") {
            changeSession(event.session_id);
            traceId = event.trace_id;
        } else if (event.type === "delta") {
            text += event.text;
            answer.body.textContent = text;
            byId("chat-log").scrollTop = byId("chat-log").scrollHeight;
        } else if (event.type === "report_updated") {
            await applyReportUpdate(event, turn);
        } else if (event.type === "error") {
            throw new Error(event.message || "生成回答失败。");
        } else if (event.type === "done") {
            doneEvent = true;
            if (text) showMarkdown(answer.body, text);
            else answer.body.textContent = turn.updated ? `报告已保存为 v${turn.updated.version_id}。`
                : event.status === "cancelled" ? "本轮已停止。" : "本轮已结束。";
        }
    };
    try {
        while (true) {
            const { value, done } = await reader.read();
            buffer += decoder.decode(value, { stream: !done });
            const frames = buffer.split(/\r?\n\r?\n/);
            buffer = frames.pop();
            for (const frame of frames) await handle(frame);
            if (done) break;
        }
        if (buffer.trim()) await handle(buffer);
        if (!doneEvent) throw new Error("流式响应意外中断，请重试。");
    } finally {
        showTrace(answer.trace, traceId);
        await reader.cancel().catch(() => {});
    }
}

byId("new-chat").addEventListener("click", () => {
    changeSession(null);
    retryChat = null;
    byId("chat-log").replaceChildren(node("p", "输入问题开始新会话。", "empty"));
    byId("chat-input").value = "";
    feedback("chat-status", "");
    byId("chat-input").focus();
});

async function stopChat(turn) {
    byId("chat-cancel").disabled = true;
    try {
        const response = await post(`/chat/turns/${encodeURIComponent(turn.id)}/cancel`, {});
        const outcome = await response.json();
        await applyReportUpdate(outcome.report_updated, turn);
        if (outcome.status === "complete") return;
        turn.cancelled = true;
        turn.controller.abort();
        turn.answer.body.textContent = turn.updated ? `已停止回复，报告已保存为 v${turn.updated.version_id}。` : "本轮已停止。";
        feedback("chat-status", turn.answer.body.textContent);
    } catch (error) {
        feedback("chat-status", `停止请求失败：${error.message}`, true);
    } finally {
        byId("chat-cancel").disabled = false;
    }
}

byId("chat-cancel").addEventListener("click", () => {
    if (activeChat) activeChat.stopPromise = stopChat(activeChat);
});

byId("chat-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = byId("chat-input");
    const question = input.value.trim();
    if (!question || activeChat) return;
    if (byId("report-choice").value && !currentReport) {
        feedback("chat-status", "请等待报告版本加载完成。", true);
        return;
    }
    const controls = [input, byId("chat-send"), byId("chat-mode"), byId("new-chat")];
    controls.forEach((control) => { control.disabled = true; });
    const reportId = currentReport?.session_id ?? null;
    const versionId = currentReport?.version ?? null;
    const retry = retryChat && retryChat.question === question && retryChat.reportId === reportId && retryChat.versionId === versionId;
    const turnId = retry ? retryChat.id : crypto.randomUUID();
    retryChat = null;
    const payload = { messages: [{ role: "user", content: question }], session_id: sessionId,
        report_id: reportId, version_id: versionId, request_id: turnId };
    addMessage("user", question);
    const answer = addMessage("assistant", "正在回答…");
    const turn = activeChat = {id: turnId, controller: new AbortController(), answer};
    byId("chat-cancel").hidden = false;
    byId("report-choice").disabled = byId("report-version").disabled = true;
    feedback("chat-status", "正在等待回答…");
    input.value = "";
    try {
        if (byId("chat-mode").value === "stream") {
            await streamChat(payload, answer, turn);
        } else {
            const response = await post("/chat", payload, turn.controller.signal);
            const result = await response.json();
            changeSession(result.session_id);
            showMarkdown(answer.body, result.reply);
            await applyReportUpdate(result.report_updated, turn);
            showTrace(answer.trace, result.trace_id);
        }
        if (!turn.cancelled) feedback("chat-status", turn.updated ? `已保存 v${turn.updated.version_id}。` : "");
    } catch (error) {
        await turn.stopPromise;
        if (!turn.cancelled) {
            answer.body.textContent = error.message;
            if (turn.updated) feedback("chat-status", `回复中断，报告已保存为 v${turn.updated.version_id}。`, true);
            else {
                if (!error.status || error.status === 409) retryChat = {id: turnId, question, reportId, versionId};
                feedback("chat-status", "本轮未完成，可以重新发送。", true);
                input.value = question;
            }
        }
    } finally {
        await turn.stopPromise;
        activeChat = null;
        byId("chat-cancel").hidden = true;
        byId("report-choice").disabled = byId("report-choice").options.length < 2;
        byId("report-version").disabled = !reportHistory;
        controls.forEach((control) => { control.disabled = false; });
    }
});
