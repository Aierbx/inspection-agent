"use strict";

const traceRoles = {system: "系统指令", user: "用户消息", assistant: "模型消息", tool: "工具返回", developer: "开发者指令"};
const traceFields = {
    content: "正文", reasoning_content: "模型附带推理", tool_calls: "请求调用的工具",
    function: "工具", arguments: "调用参数", draft: "报告草稿", citations: "引用",
    defect_judgments: "缺陷判定", instruction: "修改意见", detection: "原始检测结果",
    previous_report: "上一版报告", previous_evidence: "参考证据", top_k_chunks: "检索片段",
    query: "检索问题", text: "片段正文", event_id: "检测事件", status: "状态",
    version: "版本", verified_citations: "已核验引用数", metadata: "元数据",
};

function decodeTraceValue(value) {
    for (let pass = 0; pass < 4 && typeof value === "string"; pass++) {
        const trimmed = value.trim();
        if (!/^[\[{\"]/.test(trimmed)) break;
        try { value = JSON.parse(trimmed); }
        catch { break; }
    }
    // Some older records contain escaped text without a surrounding JSON string.
    if (typeof value === "string" && /(?<!\\)\\u[0-9a-f]{4}/i.test(value)) {
        const escapes = {n: "\n", r: "\r", t: "\t"};
        return value.replace(/(?<!\\)\\(?:u([0-9a-fA-F]{4})|([nrt]))/g,
            (_, hex, kind) => hex ? String.fromCharCode(parseInt(hex, 16)) : escapes[kind]);
    }
    return value;
}

function summarizeTraceValue(value) {
    value = decodeTraceValue(value);
    if (typeof value === "string") {
        const line = value.replace(/\s+/g, " ").trim();
        return line.length > 110 ? `${line.slice(0, 110)}…` : line;
    }
    if (Array.isArray(value)) {
        const user = value.findLast((item) => item?.role === "user");
        return user ? summarizeTraceValue(user.content) : (value.length ? `${value.length} 项` : "");
    }
    if (value && typeof value === "object") {
        if (Array.isArray(value.top_k_chunks)) return `检索到 ${value.top_k_chunks.length} 条片段`;
        if (value.error || value.message) return summarizeTraceValue(value.error || value.message);
        if (value.instruction || value.query || value.draft || value.content || value.text) {
            return summarizeTraceValue(value.instruction || value.query || value.draft || value.content || value.text);
        }
        if (value.event_id) return `检测事件 ${value.event_id}${value.version ? ` · v${value.version}` : ""}`;
        if (value.status) return ({needs_review: "待复核", draft: "草稿"})[value.status] || String(value.status);
        if (value.tool_calls?.length) return `请求调用 ${value.tool_calls.map((tool) => tool.function?.name || tool.name || "工具").join("、")}`;
        if (typeof value.success === "boolean") return value.success ? "执行成功" : "执行失败";
    }
    return "";
}

function traceSummary(input, output) {
    return [summarizeTraceValue(input), summarizeTraceValue(output)].filter(Boolean).join(" → ")
        || (input == null && output == null ? "此节点没有记录输入或输出" : "展开查看输入和输出");
}

function tracePanel(title, value, open = false, depth = 0, renderValue = appendTraceValue) {
    const panel = node("details", undefined, "trace-panel");
    panel.open = open;
    panel.append(node("summary", title));
    const render = () => renderValue(panel, value, depth);
    if (panel.open) render();
    else panel.addEventListener("toggle", render, {once: true});
    return panel;
}

function traceItemLabel(item, index) {
    if (item?.role) return traceRoles[item.role] || item.role;
    const document = item?.metadata?.document_id || item?.doc_id;
    const section = item?.section_id || item?.chapter_id || item?.section;
    if (document) return `${index + 1}. ${document}${section ? ` · ${section}` : ""}`;
    return item?.function?.name || item?.name || `第 ${index + 1} 项`;
}

function appendTraceValue(parent, raw, depth, markdown = false) {
    const value = decodeTraceValue(raw);
    if (value == null || value === "" || (Array.isArray(value) && !value.length)) {
        parent.append(node("p", "未记录内容", "muted"));
    } else if (typeof value === "string" && markdown) {
        parent.append(showMarkdown(node("div"), value));
    } else if (typeof value !== "object" || depth >= 7) {
        const text = typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
        parent.append(node("pre", text, "trace-text"));
    } else if (Array.isArray(value)) {
        for (const [index, item] of value.entries()) {
            parent.append(tracePanel(traceItemLabel(item, index), item, item?.role === "user", depth + 1));
        }
    } else {
        const entries = Object.entries(value).filter(([key, field]) => key !== "role" && field != null && field !== "");
        for (const [key, field] of entries) {
            const label = traceFields[key] || key;
            if (["content", "draft", "text", "query", "instruction"].includes(key)) {
                if (key !== "content") parent.append(node("h4", label));
                appendTraceValue(parent, field, depth + 1, ["content", "draft", "text"].includes(key));
            } else if (typeof field === "object" || decodeTraceValue(field) !== field || key === "reasoning_content") {
                parent.append(tracePanel(label, field, false, depth + 1));
            } else {
                parent.append(node("p", `${label} · ${field}`, "trace-field"));
            }
        }
        if (!entries.length) parent.append(node("p", "未记录内容", "muted"));
    }
}

function traceTree(observations) {
    const root = node("div", undefined, "trace-tree");
    const ordered = [...observations].sort((a, b) => String(a.startTime).localeCompare(String(b.startTime)));
    const ids = new Set(ordered.map((item) => item.id));
    const children = new Map();
    const latestModelCall = ordered.findLast((item) => item.type === "GENERATION")?.id;
    for (const item of ordered) {
        const parent = ids.has(item.parentObservationId) ? item.parentObservationId : null;
        if (!children.has(parent)) children.set(parent, []);
        children.get(parent).push(item);
    }
    const names = {"report-generate": "生成报告", "report-refine": "修改报告", "chat-stream": "流式问答",
        "chat": "完整问答", "llm-call": "模型生成", "search_knowledge_base_tool": "检索知识库"};
    const visited = new Set();
    function add(item, parent, level) {
        if (visited.has(item.id)) return;
        visited.add(item.id);
        const input = decodeTraceValue(item.input);
        const output = decodeTraceValue(item.output);
        const latency = item.latency ?? (item.endTime && item.startTime ? (Date.parse(item.endTime) - Date.parse(item.startTime)) / 1000 : null);
        const tokens = item.totalUsage ?? item.usageDetails?.total ?? item.usage?.total;
        const title = names[item.name] || item.name || item.type || "调用节点";
        const label = [title, item.level === "ERROR" ? "失败" : null,
            typeof latency === "number" ? `${(latency * 1000).toFixed(0)} ms` : null,
            tokens > 0 ? `${tokens} tokens` : null].filter(Boolean).join(" · ");
        const latest = item.id === latestModelCall;
        const branch = expand(label, undefined, level === 0 || latest);
        branch.firstElementChild.append(node("span", traceSummary(input, output), "trace-preview"));
        branch.append(tracePanel("输入", input), tracePanel("输出", output, latest, 0,
            (panel, raw, depth) => appendTraceValue(panel, raw, depth, item.type === "GENERATION")),
            tracePanel("运行信息", {记录名: item.name, 类型: item.type, 模型: item.model, 耗时秒: latency,
                用量: item.usageDetails || item.usage, 错误信息: item.statusMessage, 元数据: item.metadata}),
            tracePanel("查看原始数据", {input: item.input, output: item.output}, false, 0,
                (panel, raw) => panel.append(node("pre", JSON.stringify(raw, null, 2)))));
        if (children.has(item.id)) {
            const group = node("div", undefined, "trace-tree");
            for (const child of children.get(item.id)) add(child, group, level + 1);
            branch.append(group);
        }
        parent.append(branch);
    }
    for (const item of children.get(null) || []) add(item, root, 0);
    for (const item of ordered) add(item, root, 0);
    return root;
}

if (typeof module !== "undefined") module.exports = {decodeTraceValue, traceSummary};
