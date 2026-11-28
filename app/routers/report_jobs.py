"""Short HTTP requests around durable, bounded report-generation tasks."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone
import json
import logging
import sqlite3
from typing import Literal
from uuid import uuid4
from contextlib import asynccontextmanager

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.report_agents import generate_with_strategy
from app.schemas import DetectionResult
from app.runtime_instructions import InstructionStore, InstructionInput, InstructionRejected

router = APIRouter(prefix='/report/jobs', tags=['report generation jobs'])
logger = logging.getLogger(__name__)


class ReportJobStore:
    def __init__(self, path):
        self.path = path

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        return closing(connection)

    def init(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn, conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS report_jobs (
                id TEXT PRIMARY KEY, status TEXT NOT NULL, payload TEXT NOT NULL,
                stage TEXT, message TEXT, result TEXT, error TEXT, created_at TEXT NOT NULL)''')

    def recover(self):
        with self.connect() as conn, conn:
            conn.execute("UPDATE report_jobs SET status='error', error='服务重启中断了任务，请重新提交。' WHERE status IN ('queued','running')")

    def create(self, job_id, payload):
        with self.connect() as conn, conn:
            conn.execute("INSERT OR IGNORE INTO report_jobs (id,status,payload,created_at) VALUES (?,'queued',?,?)",
                         (job_id,json.dumps(payload,ensure_ascii=False),datetime.now(timezone.utc).isoformat()))

    def get(self, job_id):
        with self.connect() as conn:
            row = conn.execute('SELECT * FROM report_jobs WHERE id=?',(job_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data['payload'] = json.loads(data['payload'])
        data['result'] = json.loads(data['result']) if data['result'] else None
        return data

    def update(self, job_id, **fields):
        allowed = {'status','stage','message','result','error'}
        if not fields or set(fields)-allowed:
            raise ValueError('invalid job fields')
        if 'result' in fields:
            fields['result'] = json.dumps(fields['result'],ensure_ascii=False)
        with self.connect() as conn, conn:
            conn.execute('UPDATE report_jobs SET '+','.join(f'{key}=?' for key in fields)
                +" WHERE id=? AND status IN ('queued','running')",[*fields.values(),job_id])

    def cancel(self, job_id):
        self.update(job_id,status='cancelled',message='任务已取消')
        return self.get(job_id)


class ReportJobInput(BaseModel):
    detection: DetectionResult
    strategy: Literal['single','multi'] = 'single'
    request_id: str | None = Field(default=None,pattern=r'^[a-fA-F0-9-]{32,36}$')


def runtime(request):
    if not hasattr(request.app.state,'report_job_tasks'):
        request.app.state.report_job_tasks = {}
        request.app.state.report_job_semaphore = asyncio.Semaphore(request.app.state.settings.REPORT_JOB_CONCURRENCY)
    store = ReportJobStore(request.app.state.settings.SESSION_DB_PATH)
    store.init()
    return store, request.app.state.report_job_tasks, request.app.state.report_job_semaphore


def public_job(row):
    return {key:value for key,value in row.items() if key != 'payload'} | {'strategy':row['payload']['strategy']}


@asynccontextmanager
async def report_slot(semaphore,timeout):
    async with asyncio.timeout(timeout):
        await semaphore.acquire()
    try: yield
    finally: semaphore.release()


async def execute_report_job(request, job_id, body, store, semaphore):
    try:
        async with report_slot(semaphore,getattr(request.app.state.settings,'REPORT_JOB_QUEUE_TIMEOUT_SECONDS',120)):
            if store.get(job_id)['status'] == 'cancelled':
                return
            store.update(job_id,status='running')
            result = await generate_with_strategy(request,body.detection,body.strategy,
                progress=lambda stage,message:store.update(job_id,stage=stage,message=message), job_id=job_id)
            # ReportStore commits this result and status atomically with the report version.
            store.update(job_id,status='complete',result=result.model_dump(mode='json'))
    except asyncio.CancelledError:
        store.cancel(job_id)
    except Exception as error:
        logger.exception('Report generation job %s failed',job_id)
        message = '报告排队、总执行或阶段执行达到时间上限，请重试。' if isinstance(error,TimeoutError) else '报告生成失败：'+type(error).__name__
        store.update(job_id,status='error',error=message)


@router.post('',status_code=202)
async def create_report_job(body:ReportJobInput,request:Request):
    store,tasks,semaphore = runtime(request)
    job_id = body.request_id or str(uuid4())
    payload = {'detection':body.detection.model_dump(mode='json'),'strategy':body.strategy}
    if existing := store.get(job_id):
        if existing['payload'] != payload:
            raise HTTPException(409,'该请求 ID 已用于其他检测输入或生成方案')
        return public_job(existing)
    if sum(not task.done() for task in tasks.values()) >= getattr(request.app.state.settings,'REPORT_JOB_MAX_TASKS',20):
        raise HTTPException(429,'报告队列已满，请稍后提交')
    store.create(job_id,payload)
    task = asyncio.create_task(execute_report_job(request,job_id,body,store,semaphore))
    tasks[job_id] = task
    task.add_done_callback(lambda _:tasks.pop(job_id,None))
    return public_job(store.get(job_id))


@router.get('/{job_id}')
async def report_job(job_id:str,request:Request):
    store,_,_ = runtime(request)
    if not (row := store.get(job_id)):
        raise HTTPException(404,'未找到报告生成任务')
    inbox=InstructionStore(request.app.state.settings.SESSION_DB_PATH);inbox.init()
    return public_job(row) | {'instruction_revision':inbox.latest('report',job_id),
        'applied_instruction_revision':((row.get('result') or {}).get('engineering_metrics') or {}).get('applied_instruction_revision')}


@router.post('/{job_id}/instructions',status_code=202)
async def add_report_instruction(job_id:str,body:InstructionInput,request:Request):
    runtime(request)
    inbox=InstructionStore(request.app.state.settings.SESSION_DB_PATH)
    await asyncio.to_thread(inbox.init)
    try:
        row=await asyncio.to_thread(inbox.add,'report',job_id,body.content,body.scope,body.instruction_id)
    except InstructionRejected as error:
        raise HTTPException(error.status,str(error)) from None
    return {'status':'accepted','job_id':job_id,'revision':row['revision'],'scope':row['scope']}


@router.post('/{job_id}/cancel')
async def cancel_report_job(job_id:str,request:Request):
    store,tasks,_ = runtime(request)
    row = store.cancel(job_id)
    if row is None:
        raise HTTPException(404,'未找到报告生成任务')
    if row['status'] == 'cancelled' and (task := tasks.get(job_id)):
        task.cancel()
    return public_job(row)
