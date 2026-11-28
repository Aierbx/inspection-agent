"""Reproducible capacity/steering tests. Fake-provider profile is isolated."""
import argparse
import asyncio
from collections import Counter
from datetime import datetime,timezone
import json
import math
from pathlib import Path
from time import perf_counter
from uuid import uuid4
import httpx


def stats(values):
    values=sorted(values)
    return {'n':len(values),'p50_ms':round(values[math.ceil(len(values)*.5)-1],2) if values else None,
            'p95_ms':round(values[math.ceil(len(values)*.95)-1],2) if values else None,
            'max_ms':round(max(values),2) if values else None}


async def main(args):
    result={'created_at':datetime.now(timezone.utc).isoformat(),'profile':args.profile,'base_url':args.base_url,
            'phases':[],'resources':[],'note':'fake profile measures application admission/cancellation, not model quality or real RAG throughput'}
    async with httpx.AsyncClient(base_url=args.base_url,timeout=150,limits=httpx.Limits(max_connections=180,max_keepalive_connections=32),
                                 trust_env=False,headers={'X-Execution-Source':'evaluation'}) as client:
        monitor_done=asyncio.Event()
        async def monitor():
            while not monitor_done.is_set():
                started=perf_counter()
                try:
                    response=await client.get('/workbench/runtime',timeout=3)
                    data=response.json();data.update(at=perf_counter(),health_ms=(perf_counter()-started)*1000)
                    result['resources'].append(data)
                except Exception as error:
                    result['resources'].append({'at':perf_counter(),'error':type(error).__name__})
                await asyncio.sleep(.2)
        watching=asyncio.create_task(monitor())

        async def chat(index=0,retrieval=False,steer=False,cancel=False):
            request_id=uuid4().hex
            prompt='不用工具。用一句话解释复检和置信度的区别。' if not retrieval else '请实际检索知识库，用 W-21 编号查询检验记录中的处置结果，简短引用来源。'
            started=perf_counter()
            pending=asyncio.create_task(client.post('/chat',json={'request_id':request_id,'messages':[{'role':'user','content':prompt}]}))
            control=None
            if steer or cancel:
                await asyncio.sleep(.3)
                path=f'/chat/turns/{request_id}/'+('cancel' if cancel else 'instructions')
                before=perf_counter()
                r=await client.post(path,json={} if cancel else {'content':'最终答复必须包含“先复检再决定处置”。','scope':'wording','instruction_id':uuid4().hex})
                control={'status':r.status_code,'latency_ms':round((perf_counter()-before)*1000,2)}
            try:
                response=await pending
                body=response.json()
                return {'status':response.status_code,'latency_ms':round((perf_counter()-started)*1000,2),
                        'valid_reply':bool(body.get('reply')),'control':control,
                        'steering_applied':('先复检再决定处置' in body.get('reply','')) if steer else None,
                        'stopped':('停止' in body.get('reply','')) if cancel else None}
            except Exception as error:
                return {'status':'exception','error':type(error).__name__,'latency_ms':round((perf_counter()-started)*1000,2),'control':control}

        async def phase(name,work):
            print('START '+name,flush=True)
            started=perf_counter()
            rows=await work()
            entry={'name':name,'seconds':round(perf_counter()-started,2),'counts':dict(Counter(str(row.get('status')) for row in rows)),
                   'latency':stats([row['latency_ms'] for row in rows if 'latency_ms' in row]),'samples':rows}
            result['phases'].append(entry)
            print('DONE '+name+' '+json.dumps({k:v for k,v in entry.items() if k!='samples'},ensure_ascii=False),flush=True)

        levels=[1,8,16,32,64,128] if args.profile=='fake' else [1,4,8,16]
        for level in levels:
            await phase('chat_concurrency_'+str(level),lambda level=level:asyncio.gather(*(chat(i) for i in range(level))))
        if args.profile=='real':
            await phase('real_rag_concurrency_4',lambda:asyncio.gather(*(chat(i,retrieval=True) for i in range(4))))
        await phase('steering_'+('8' if args.profile=='fake' else '2'),lambda:asyncio.gather(*(chat(i,steer=True) for i in range(8 if args.profile=='fake' else 2))))
        await phase('cancel_8' if args.profile=='fake' else 'cancel_2',lambda:asyncio.gather(*(chat(i,cancel=True) for i in range(8 if args.profile=='fake' else 2))))

        case=json.loads((Path(__file__).resolve().parents[1]/'eval/report_architecture_cases.jsonl').read_text(encoding='utf-8').splitlines()[0])
        async def submit(strategy):
            started=perf_counter()
            detection={**case['input'],'event_id':'PRESSURE-'+strategy+'-'+uuid4().hex[:8]}
            response=await client.post('/report/jobs',json={'detection':detection,'strategy':strategy})
            body=response.json()
            return {'status':response.status_code,'latency_ms':round((perf_counter()-started)*1000,2),'job_id':body.get('id'),'strategy':strategy}
        async def complete_report(strategy):
            entry=await submit(strategy)
            if entry['status']!=202: return entry
            started=perf_counter()
            control=await client.post('/report/jobs/'+entry['job_id']+'/instructions',json={
                'content':'措辞保持保守，先复检再决定处置，不改动原始检测数值。','scope':'wording','instruction_id':uuid4().hex})
            entry['instruction_status']=control.status_code
            try:
                async with asyncio.timeout(360):
                    while True:
                        r=await client.get('/report/jobs/'+entry['job_id'])
                        job=r.json()
                        if job['status'] not in {'queued','running'}: break
                        await asyncio.sleep(.5)
                entry.update(status=job['status'],completion_ms=round((perf_counter()-started)*1000,2),
                    applied_revision=(job.get('result') or {}).get('engineering_metrics',{}).get('applied_instruction_revision'),
                    metrics=(job.get('result') or {}).get('engineering_metrics'),error=job.get('error'))
            except TimeoutError:
                await client.post('/report/jobs/'+entry['job_id']+'/cancel',json={})
                entry.update(status='test_deadline')
            return entry
        await phase('mixed_8_chat_and_2_reports',lambda:asyncio.gather(*(chat(i) for i in range(8)),complete_report('single'),complete_report('multi')))
        if args.profile=='fake':
            submitted=[]
            async def burst():
                rows=await asyncio.gather(*(submit('multi') for _ in range(128)))
                submitted.extend(row['job_id'] for row in rows if row['status']==202)
                return rows
            await phase('report_submission_burst_128',burst)
            async def cancellations():
                async def one(job_id):
                    started=perf_counter();response=await client.post('/report/jobs/'+job_id+'/cancel',json={})
                    return {'status':response.status_code,'job_status':response.json().get('status'),
                            'latency_ms':round((perf_counter()-started)*1000,2)}
                return await asyncio.gather(*(one(job_id) for job_id in submitted))
            await phase('cancel_burst_reports',cancellations)
        await asyncio.sleep(.5)
        result['final_runtime']=(await client.get('/workbench/runtime')).json()
        monitor_done.set();await watching
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('SAVED '+str(args.output),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--base-url',default='http://127.0.0.1:18001')
    parser.add_argument('--profile',choices=['fake','real'],default='fake')
    parser.add_argument('--output',type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
