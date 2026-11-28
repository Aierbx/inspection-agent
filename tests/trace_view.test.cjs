const { test } = require("node:test");
const assert = require("node:assert/strict");
const { decodeTraceValue, traceSummary } = require("../app/workbench/trace_view.js");

test("decodes the Langfuse JSON wrapper and nested report JSON", () => {
    const draft = '{"draft":"\\u8349\\u7a3f\\nW-21"}';
    const observation = JSON.stringify(JSON.stringify([{ role: "assistant", content: draft }]));
    const messages = decodeTraceValue(observation);
    assert.equal(messages[0].role, "assistant");
    assert.equal(decodeTraceValue(messages[0].content).draft, "草稿\nW-21");
});

test("keeps plain text paths and intentional double backslashes", () => {
    assert.equal(decodeTraceValue(String.raw`C:\new\trace`), String.raw`C:\new\trace`);
    assert.equal(decodeTraceValue(String.raw`\\u8349`), String.raw`\\u8349`);
    assert.equal(decodeTraceValue(String.raw`\u8349\u7a3f\nW-21`), "草稿\nW-21");
});

test("previews model input and output and summarizes a retrieval tool", () => {
    assert.equal(traceSummary(
        [{role: "system", content: "规则"}, {role: "user", content: '{"instruction":"改得更保守"}'}],
        {content: '{"draft":"建议人工复检"}'},
    ), "改得更保守 → 建议人工复检");
    assert.equal(traceSummary({query: "查 W-21"}, {success: true, top_k_chunks: [{}, {}]}),
                 "查 W-21 → 检索到 2 条片段");
    assert.equal(traceSummary(null, null), "此节点没有记录输入或输出");
});
