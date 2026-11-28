"use strict";
let activeReportJob = null;
const reportJobStorageKey = 'studio-report-generation-job';

async function pollStudioReportJob(payload, existingId) {
    let job;
    const previous = existingId || localStorage.getItem(reportJobStorageKey);
    if (previous) {
        try { job = await studioRequest('/report/jobs/'+encodeURIComponent(previous)); }
        catch (error) {
            if (error.status !== 404) throw error;
            localStorage.removeItem(reportJobStorageKey);
        }
    }
    if (!job) {
        if (!payload) throw new Error('未找到可恢复的生成任务。');
        const id=crypto.randomUUID();
        localStorage.setItem(reportJobStorageKey,id);
        job=await studioRequest('/report/jobs',{request_id:id,detection:payload,strategy:$('studio-report-strategy').value});
    }
    activeReportJob=job.id;
    $('studio-report-strategy').value=job.strategy;
    $('studio-report-cancel').hidden=false;
    $('studio-report-steering').hidden=false;
    try {
        while (job.status==='queued' || job.status==='running') {
            $('upstream-task-id').textContent='任务 '+job.id;
            $('upstream-status-text').textContent=job.message || (job.status==='queued'?'报告任务排队中…':'正在生成报告…');
            await new Promise(resolve=>setTimeout(resolve,1200));
            job=await studioRequest('/report/jobs/'+encodeURIComponent(job.id));
        }
        localStorage.removeItem(reportJobStorageKey);
        if (job.status!=='complete') throw new Error(job.error || job.message || '报告任务未完成');
        return job.result;
    } finally {
        activeReportJob=null;
        $('studio-report-cancel').hidden=true;
        $('studio-report-steering').hidden=true;
    }
}

document.addEventListener('DOMContentLoaded',()=>{
    $('studio-report-instruction-send').onclick=async()=>{
        if (!activeReportJob) return;
        const field=$('studio-report-instruction');const content=field.value.trim();
        if (!content) return;
        const button=$('studio-report-instruction-send');button.disabled=true;
        try {
            const result=await studioRequest('/report/jobs/'+activeReportJob+'/instructions',{
                content,scope:$('studio-report-instruction-scope').value,instruction_id:crypto.randomUUID()});
            if (field.value.trim()===content) field.value='';
            $('studio-report-instruction-status').textContent=`补充要求 #${result.revision} 已接收，将在后续阶段应用。`;
        } catch (error) { $('studio-report-instruction-status').textContent=error.message; }
        finally { button.disabled=false; }
    };
    $('studio-report-cancel').onclick=async()=>{
        if (!activeReportJob) return;
        const button=$('studio-report-cancel');button.disabled=true;
        try { await studioRequest('/report/jobs/'+activeReportJob+'/cancel',{}); }
        catch (error) { showToast(error.message); }
        finally { button.disabled=false; }
    };
    const id=localStorage.getItem(reportJobStorageKey);
    if (id) void submitDetection(id);
});
