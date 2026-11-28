const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function progressUi() {
    const elements = new Map();
    const $ = id => {
        if (!elements.has(id)) elements.set(id, {
            textContent: '', style: {}, hidden: false,
            classList: {toggle() {}}, replaceChildren() {}, setAttribute() {},
        });
        return elements.get(id);
    };
    const context = vm.createContext({$, document: {addEventListener() {}}, statusLabels: {}, node() {}});
    vm.runInContext(fs.readFileSync('app/workbench/studio-evaluation.js', 'utf8'), context);
    return { $, show: job => context.showJobProgress({...job, items: []}), context };
}

test('completion stops spinner and clearly labels completed cases', () => {
    const ui = progressUi();
    ui.show({status: 'running', completed: 9, total: 9});
    assert.equal(ui.$('eval-pipeline-spinner').hidden, false);
    ui.show({status: 'complete', completed: 9, total: 9});
    assert.equal(ui.$('eval-pipeline-spinner').hidden, true);
    assert.match(ui.$('eval-pipeline-status').textContent, /已完成.*9\/9/);
});

test('failed jobs stop the spinner and preserve error details', () => {
    const ui = progressUi();
    ui.show({status: 'error', completed: 3, total: 9, error: '连接中断'});
    assert.equal(ui.$('eval-pipeline-spinner').hidden, true);
    assert.match(ui.$('eval-pipeline-status').textContent, /失败.*连接中断/);
});

test('run labels identify dataset, operation, scope and user name', () => {
    const {context} = progressUi();
    const label = context.evaluationRunLabel({id:'eval-12345678', mode:'live', created_at:'2026-11-27T11:05:00Z',
        summary:{total:9}, metadata:{dataset:'cases.jsonl', run_name:'调整复检提示词', operation:'live'}});
    assert.match(label, /JSONL 回归集/);
    assert.match(label, /实时执行/);
    assert.match(label, /9题/);
    assert.match(label, /调整复检提示词/);
});

test('automatic checks are separate from pending human decisions', () => {
    const {context} = progressUi();
    const rows = [
        {result:'pending_review',checks:[{name:'http_status',result:'pass'},{name:'semantic_review',result:'pending_review'}]},
        {result:'fail',checks:[{name:'must_contain',result:'fail'}]},
        {result:'pass',checks:[{name:'http_status',result:'pass'}]},
    ];
    const summary = context.automaticResultSummary(rows);
    assert.equal(summary.passed, 2);
    assert.equal(summary.total, 3);
});
