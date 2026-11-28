const {test} = require("node:test");
const assert = require("node:assert/strict");
const {renderMarkdown} = require("../app/workbench/markdown.js");

test("formats the Markdown used in inspection reports", () => {
    const html = renderMarkdown("# 质检报告\n\n| 项目 | 值 |\n| --- | ---: |\n| 焊口 | W-21 |\n\n1. **人工复检**\n2. 核对 \u00601.4 mm\u0060\n\n> 待复核");
    for (const pattern of [/<h1>质检报告<\/h1>/, /<table>/, /<td style="text-align:right">W-21<\/td>/,
        /<ol>/, /<strong>人工复检<\/strong>/, /<code>1.4 mm<\/code>/, /<blockquote>/]) {
        assert.match(html, pattern);
    }
});

test("displays raw HTML as text and does not activate unsafe links or image requests", () => {
    const html = renderMarkdown('<script>alert(1)</script>\n\n[危险](javascript:alert%281%29)\n\n![外部图片](https://example.test/image.png)');
    assert.match(html, /&lt;script&gt;/);
    assert.match(html, /外部图片/);
    assert.doesNotMatch(html, /<script|href="javascript:|<img|https:\/\/example\.test\/image\.png/);
});
