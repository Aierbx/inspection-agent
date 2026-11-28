const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');

test('trace filter status distinguishes loaded records from the selected source',()=>{
    const context=vm.createContext({document:{addEventListener(){}}});
    vm.runInContext(fs.readFileSync('app/workbench/studio-observability.js','utf8'),context);
    const text=context.traceListStatus([{execution_source:'evaluation'},{execution_source:'evaluation'}],'user',0);
    assert.match(text,/已加载 2 条/);
    assert.match(text,/用户操作 0 条/);
    assert.match(text,/显示 0 条/);
});

test('the initial source selection includes evaluation and user traces',()=>{
    const html=fs.readFileSync('app/workbench/index.html','utf8');
    const select=html.match(/<select id="studio-trace-source"[^>]*>(.*?)<\/select>/s)[1];
    assert.match(select.trim(),/^<option value="all">/);
});
