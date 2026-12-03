import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from openai import APIConnectionError, APITimeoutError, AsyncOpenAI
from langfuse import Langfuse

from app.config import BASE_DIR, Settings
from app.agent.tools import TOOL_REGISTRY
from app.prompts import SYSTEM_PROMPT
from app.session_store import init_db
from app.report_store import ReportStore
from app.routers.chat import router as chat_router
from app.routers.report import router as report_router
from app.routers.report_jobs import router as report_jobs_router, ReportJobStore
from app.routers.evaluation import router as evaluation_router
from app.routers.observability import router as observability_router
from app.routers.documents import router as documents_router
from app.trace_samples import router as samples_router
from app.execution_capture import ExecutionCapture
from app.runtime_instructions import InstructionStore
from app.workload import LimitedModelClient, BoundedGate, WorkloadLimits, CapacityExceeded, gates_for

from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    await asyncio.to_thread(init_db)
    await asyncio.to_thread(ReportStore(settings.SESSION_DB_PATH).init)
    await asyncio.to_thread(InstructionStore(settings.SESSION_DB_PATH).init)
    report_jobs = ReportJobStore(settings.SESSION_DB_PATH)
    await asyncio.to_thread(report_jobs.init)
    await asyncio.to_thread(report_jobs.recover)

    # 服务启动时初始化
    client = AsyncOpenAI(
        api_key=settings.API_KEY,
        base_url=settings.BASE_URL,
    )

    app.state.model_gate=BoundedGate(settings.MODEL_CONCURRENCY,settings.MODEL_QUEUE_LIMIT,settings.MODEL_QUEUE_TIMEOUT_SECONDS)
    app.state.llm_client = LimitedModelClient(client,app.state.model_gate)
    app.state.max_steps = settings.MAX_STEPS
    app.state.model_name = settings.model_name
    app.state.settings = settings
    app.state.langfuse = None
    app.state.langfuse_project_id = settings.LANGFUSE_PROJECT_ID
    langfuse_client = None

    try:
        if settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY:
            langfuse_client = Langfuse(
                public_key=settings.LANGFUSE_PUBLIC_KEY,
                secret_key=settings.LANGFUSE_SECRET_KEY,
                base_url=settings.LANGFUSE_BASE_URL,
            )
            app.state.langfuse = langfuse_client
            try:
                projects = await asyncio.to_thread(langfuse_client.api.projects.get)
                if projects.data:
                    if not app.state.langfuse_project_id and len(projects.data) == 1:
                        app.state.langfuse_project_id = projects.data[0].id
                    logger.info("Langfuse 连接验证通过")
                else:
                    logger.warning("Langfuse 连接验证失败，请检查项目密钥和服务地址")
            except Exception:
                logger.warning("Langfuse 连接验证异常，请检查本地观测服务")
        yield
    finally:
        tasks = list(getattr(app.state, 'report_job_tasks', {}).values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        try:
            if langfuse_client is not None:
                await asyncio.to_thread(langfuse_client.shutdown)
        finally:
            await client.close()

app = FastAPI(lifespan=lifespan, debug=True,)


@app.exception_handler(APIConnectionError)
async def model_connection_error(request: Request, error: APIConnectionError):
    if isinstance(error, APITimeoutError):
        return JSONResponse(status_code=504, content={"detail": "模型服务响应超时，请稍后重试。"})
    logger.warning("Model connection failed for %s", request.url.path)
    return JSONResponse(status_code=502, content={
        "detail": "后端无法连接模型服务，请检查后端的网络连接以及 BASE_URL 配置。"
    })


app.include_router(chat_router)
app.include_router(report_router)
app.include_router(report_jobs_router)
app.include_router(documents_router)
app.include_router(evaluation_router)
app.include_router(observability_router)
app.include_router(samples_router)
app.add_middleware(ExecutionCapture)
app.add_middleware(WorkloadLimits)


@app.exception_handler(CapacityExceeded)
async def model_capacity_error(request:Request,error:CapacityExceeded):
    return JSONResponse({'detail':str(error)},status_code=429,headers={'Retry-After':'2'})


@app.get('/workbench/runtime',include_in_schema=False)
async def runtime_status(request:Request):
    import os
    import time
    from pathlib import Path
    memory=None
    path=Path('/proc/self/status')
    if path.is_file():
        memory={line.split(':',1)[0]:line.split(':',1)[1].strip() for line in path.read_text().splitlines() if line.startswith(('VmRSS:','VmHWM:','Threads:'))}
    return {'pid':os.getpid(),'cpu_seconds':time.process_time(),'admission':{name:gate.snapshot() for name,gate in gates_for(request.app.state).items()},
            'model':request.app.state.model_gate.snapshot() if hasattr(request.app.state,'model_gate') else None,
            'report_jobs_active_or_queued':len(getattr(request.app.state,'report_job_tasks',{})), 'memory':memory,
            'rag':getattr(asyncio.get_running_loop(),'_inspection_rag_gate').snapshot() if hasattr(asyncio.get_running_loop(),'_inspection_rag_gate') else None}

workbench_dir = BASE_DIR / "app" / "workbench"
app.mount("/workbench/assets", StaticFiles(directory=workbench_dir), name="workbench-assets")


@app.get("/", include_in_schema=False)
async def workbench():
    return FileResponse(workbench_dir / "index.html")


@app.get("/workbench/agent-definition", include_in_schema=False)
async def workbench_agent_definition():
    from app.report_agents import CONTROLLER, PLANNER, RETRIEVER, WRITER, AUDITOR
    return {"system_prompt": SYSTEM_PROMPT.strip(), "update_report": TOOL_REGISTRY["update_report"]["schema"],
            'report_agents': {'controller':{'prompt':CONTROLLER,'tools':'all + four subagents'},
                'planner':{'prompt':PLANNER,'tools':[]},'retriever':{'prompt':RETRIEVER,'tools':['search_knowledge_base_tool']},
                'writer':{'prompt':WRITER,'tools':[]},'auditor':{'prompt':AUDITOR,'tools':[]}}}


@app.get('/workbench/prompts', include_in_schema=False)
def workbench_prompts(request: Request):
    from app.prompt_catalog import runtime_prompt_catalog
    return runtime_prompt_catalog(request.app.state.settings.SESSION_DB_PATH)


@app.get("/workbench/config", include_in_schema=False)
async def workbench_config(request: Request):
    settings = request.app.state.settings
    return {
        "langfuse_enabled": request.app.state.langfuse is not None,
        "langfuse_url": getattr(settings, "LANGFUSE_BROWSER_URL", "") or settings.LANGFUSE_BASE_URL,
        "langfuse_project_id": getattr(request.app.state, "langfuse_project_id", settings.LANGFUSE_PROJECT_ID),
    }
