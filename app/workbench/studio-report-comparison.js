"use strict";
let reportComparisonRun = null;

function renderReportComparison(run) {
    reportComparisonRun = run;
    const target = $('studio-report-comparison');
    target.hidden = !run.report_comparison;
    target.replaceChildren();
    if (!run.report_comparison) return;
    const data = run.report_comparison;
    target.append(node('h3','单 / 多 Agent 报告生成对比','font-semibold text-sm'),node('p',data.metrics_note,'my-3'));
    const table = node('table',null,'w-full text-xs');
    table.append(tableRow(['方案','通过 / 总数','缺陷遗漏率','数值声明篡改率','模板合规率','平均生成耗时','端到端P95','错误率','Tokens','LLM调用','盲测获胜']));
    const percent = value => typeof value === 'number' ? (value*100).toFixed(1)+'%' : '未测';
    for (const [name, row] of Object.entries(data.strategies)) {
        table.append(tableRow([name==='single'?'单 Agent':'多 Agent',`${row.pass}/${row.total}`,
            percent(row.defect_omission_rate),percent(row.numeric_tamper_rate),percent(row.template_compliance_rate),
            row.duration_ms_mean==null?'—':(row.duration_ms_mean/1000).toFixed(1)+'s',
            row.end_to_end_ms_p95==null?'—':(row.end_to_end_ms_p95/1000).toFixed(1)+'s',percent(row.error_rate),row.total_tokens,row.llm_calls,
            data.quality_judge_enabled?`${row.blind_wins}/${data.blind_judged_pairs}`:'未启用']));
    }
    const scroll = node('div',null,'overflow-x-auto');
    scroll.append(table); target.append(scroll);
    if (data.quality_judge_enabled) target.append(node('p',`盲评额外消耗 ${data.judge_total_tokens || 0} tokens；评分范围 1–5，已判 ${data.blind_judged_pairs} 对（包含平局）。`,'my-3'));
    const pairs = node('table',null,'w-full text-xs mt-3');
    pairs.append(tableRow(['用例','单 Agent','多 Agent','LLM盲评','操作']));
    for (const pair of data.pairs) {
        const rows = run.results.filter(row=>row.pair_id===pair.case_id);
        const judge = pair.judge;
        const button = node('button','并排查看报告','text-indigo-400');
        button.onclick = ()=>openReportPair(pair.case_id);
        pairs.append(tableRow([pair.title,...['single','multi'].map(strategy=>{
            const row=rows.find(item=>item.strategy===strategy);return statusLabels[row?.result]||'无结果';
        }),judge?`胜出：${judge.winner} · ${JSON.stringify(judge.scores)}`:pair.judge_error||'未启用',button]));
    }
    const pairScroll = node('div',null,'overflow-x-auto');pairScroll.append(pairs);target.append(pairScroll);
}

function openReportPair(id) {
    const run=reportComparisonRun;
    const single=run.results.find(row=>row.pair_id===id && row.strategy==='single');
    const multi=run.results.find(row=>row.pair_id===id && row.strategy==='multi');
    if (!multi || !single) return;
    openExperimentDetail(multi.case_id);
    $('drawer-case-id').textContent=id;
    $('drawer-case-title').textContent='同一检测输入的报告对比';
    $('drawer-trend-badge').textContent='单 Agent / 多 Agent';
    $('drawer-base-ver').textContent='单 Agent';$('drawer-curr-ver').textContent='多 Agent';
    $('drawer-base-status').textContent=statusLabels[single.result];$('drawer-curr-status').textContent=statusLabels[multi.result];
    for (const [prefix,row] of [['base',single],['curr',multi]]) {
        const target=$('drawer-'+prefix+'-output');
        showMarkdown(target,row.actual?.text||row.error||'无报告');
        if (row.actual?.trace_id) target.append(traceButton(row.actual.trace_id));
        target.append(detailPanel('代码检查与工程指标',{quality:row.actual?.quality_checks,metrics:row.actual?.metrics}));
    }
    const pair=run.report_comparison.pairs.find(pair=>pair.case_id===id);
    $('drawer-judge-reason').replaceChildren(detailPanel('单 Agent 检查',single.checks),detailPanel('多 Agent 检查',multi.checks));
    if (pair.judge) $('drawer-judge-reason').append(detailPanel('盲测判定依据',pair.judge));
}
