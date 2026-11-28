import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from fastapi import FastAPI
from fastapi.testclient import TestClient


class ReportJobTests(IsolatedAsyncioTestCase):
    async def test_queued_task_deadline_does_not_start_model(self):
        from app.routers.report_jobs import report_slot
        acquired=False
        with self.assertRaises(TimeoutError):
            async with report_slot(asyncio.Semaphore(0),.01):
                acquired=True
        self.assertFalse(acquired)

    async def test_cancel_and_report_commit_are_atomic(self):
        from app.routers.report_jobs import ReportJobStore
        from app.report_store import ReportStore
        from app.routers.report import finalize_report
        from app.schemas import DetectionResult, ReportModelOutput
        from eval.runner import load_cases
        detection = DetectionResult.model_validate(load_cases(Path('eval/cases.json'))[0]['input'])
        model = ReportModelOutput(draft='草稿',citations=[],defect_judgments=[])
        with TemporaryDirectory() as directory:
            path = Path(directory)/'sessions.db'
            jobs=ReportJobStore(path);jobs.init()
            reports=ReportStore(path);reports.init()
            for name in ('cancel-first','save-first'):
                jobs.create(name,{'strategy':'single','detection':{}});jobs.update(name,status='running')
            report=finalize_report(detection,model,[],NS(REINSPECTION_CONFIDENCE_THRESHOLD=.8),'report-a',1,None,None)
            jobs.cancel('cancel-first')
            self.assertFalse(reports.create(detection,report,model,job_id='cancel-first'))
            self.assertEqual(reports.list(),[])
            self.assertTrue(reports.create(detection,report,model,job_id='save-first'))
            self.assertEqual(jobs.cancel('save-first')['status'],'complete')
            self.assertEqual(len(reports.list()),1)

    async def test_jobs_are_persistent_and_cancelled_job_cannot_complete(self):
        from app.routers.report_jobs import ReportJobStore
        with TemporaryDirectory() as directory:
            path = Path(directory)/'sessions.db'
            store = ReportJobStore(path)
            store.init()
            store.create('a', {'strategy':'multi','detection':{}})
            store.update('a', status='running', stage='write_report')
            store.cancel('a')
            store.update('a', status='complete')
            self.assertEqual(ReportJobStore(path).get('a')['status'], 'cancelled')
            store.create('b', {'strategy':'single','detection':{}})
            store.recover()
            self.assertEqual(store.get('b')['status'], 'error')

    async def test_job_api_returns_before_generation_and_can_cancel(self):
        import httpx
        from app.routers import report_jobs
        from app.schemas import DetectionResult
        from eval.runner import load_cases
        payload = load_cases(Path('eval/cases.json'))[0]['input']
        started = asyncio.Event()
        async def slow(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()
        with TemporaryDirectory() as directory:
            app = FastAPI()
            app.state.settings = NS(SESSION_DB_PATH=Path(directory)/'sessions.db', REPORT_JOB_CONCURRENCY=2)
            app.include_router(report_jobs.router)
            with patch('app.routers.report_jobs.generate_with_strategy', slow):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test') as client:
                    response = await client.post('/report/jobs',json={'detection':payload,'strategy':'multi'})
                    self.assertEqual(response.status_code, 202)
                    await asyncio.wait_for(started.wait(),1)
                    job_id = response.json()['id']
                    task = app.state.report_job_tasks[job_id]
                    result = await client.post(f'/report/jobs/{job_id}/cancel')
                    self.assertEqual(result.json()['status'],'cancelled')
                    self.assertIsNone(result.json().get('result'))
                    await task

