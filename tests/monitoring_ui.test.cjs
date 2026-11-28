const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function ui() {
    const elements = new Map();
    const $ = id => {
        if (!elements.has(id)) elements.set(id, {value:'',textContent:'',hidden:false,disabled:false,
            style:{},classList:{toggle(){},add(){},remove(){}},setAttribute(){},replaceChildren(){}});
        return elements.get(id);
    };
    const context = vm.createContext({$,URLSearchParams,Date,Map,Set,console,Option:function(){},
        document:{addEventListener(){},querySelectorAll(){return [];}},
        loadLfTraces:async()=>{},setTraceQuick(){},renderTraceOverview(){},renderOverviewCharts(){},
        renderLfTracesTable(){},loadStudioCases(){},openExperimentDetail(){},loadAgentDefinition(){},
        switchExperimentView(){},toggleExperimentAdvanced(){},traceListRequest:0,currentLfTab:'dashboard',
        listedTraces:[{id:'trace-page-only'}],tracesRoot:'/traces',renderOverviewCharts(){},
        node(){return {classList:{toggle(){}},append(){},setAttribute(){}};},refreshIcons(){},
        showToast(){},studioRequest:async()=>({traces:[]}),statusLabels:{}});
    vm.runInContext(fs.readFileSync('app/workbench/studio-monitoring-ui.js','utf8'),context);
    return {context,$};
}

test('overview fetches all pages without overwriting trace table filters and population',async()=>{
    const {context,$}=ui();let calls=[];
    context.studioRequest=async url=>{calls.push(url);return calls.length===1
        ? {traces:[{id:'one'}],next_page:2} : {traces:[{id:'one'},{id:'two'}]};};
    context.renderTraceOverview=()=>{};
    await context.loadOverviewTraces();
    assert.equal(calls.length,2);
    assert.match(calls[1],/page=2/);
    assert.match(calls[0],/limit=50/);
    assert.deepEqual(Array.from(context.listedTraces,t=>t.id),['trace-page-only']);
    assert.equal(vm.runInContext('overviewTraces.length',context),2);
    assert.match($('studio-overview-status').textContent,/完整/);
});

test('partial overview failures remain explicitly incomplete and retryable',async()=>{
    const {context,$}=ui();let calls=0;
    context.studioRequest=async()=>{if(++calls===1)return {traces:[{id:'one'}],next_page:2};throw Error('network down');};
    context.renderTraceOverview=()=>{};
    await context.loadOverviewTraces();
    assert.match($('studio-overview-status').textContent,/未完整.*network down/);
    assert.equal($('overview-refresh').disabled,false);
});

test('repeated automatic assertions align by occurrence, human criteria by index',()=>{
    const {context}=ui();
    const keys=context.indexedChecks([{name:'must_contain',result:'pass'},{name:'must_contain',result:'fail'},
        {name:'semantic_review',criterion_index:2}]).map(x=>x.key);
    assert.equal(new Set(keys).size,3);
    assert.notEqual(keys[0],keys[1]);
});

test('line diff escapes HTML and preserves duplicate lines',()=>{
    const {context}=ui();
    const diff=context.simpleLineDiffHtml('same\nsame\n<script>','same\nnew\n<script>');
    assert.match(diff,/diff-line-del/);
    assert.match(diff,/&lt;script&gt;/);
    assert.doesNotMatch(diff,/<script>/);
});
