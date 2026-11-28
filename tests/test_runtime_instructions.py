import asyncio
import importlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from tests.test_agent_tracing import response


class InstructionTests(IsolatedAsyncioTestCase):
    async def test_stream_heartbeats_preserve_generator_context(self):
        from app.routers.chat import heartbeat_events
        from contextvars import ContextVar
        marker=ContextVar('test_marker',default=None)
        async def events():
            token=marker.set('inside')
            try:
                yield {'type':'step'}
                await asyncio.sleep(.03)
                self.assertEqual(marker.get(),'inside')
                yield {'type':'done'}
            finally: marker.reset(token)
        output=[event async for event in heartbeat_events(events(),.01)]
        self.assertTrue(any(e['type']=='heartbeat' for e in output))
        self.assertEqual(output[-1]['type'],'done')

    async def test_multi_wording_reuses_evidence_but_scope_change_invalidates_it(self):
        from app.runtime_instructions import current_instructions
        from app.report_agents import generate_with_strategy
        from app.report_store import ReportStore
        from app.routers.report_jobs import ReportJobStore
        from app.schemas import DetectionResult, GenerateResponse, ReportModelOutput
        from eval.runner import load_cases
        from datetime import datetime,timezone
        for scope in ('wording','replan'):
            with TemporaryDirectory() as folder:
                path=Path(folder)/'sessions.db'
                reports=ReportStore(path);reports.init()
                jobs=ReportJobStore(path);jobs.init();jobs.create('a',{'strategy':'multi'});jobs.update('a',status='running')
                detection=DetectionResult.model_validate(load_cases(Path('eval/cases.json'))[0]['input'])
                calls=0
                async def generate(request,detection,**kwargs):
                    nonlocal calls
                    calls+=1;inbox=current_instructions.get();state=kwargs['runtime_context'].setdefault('workflow',{})
                    if calls==1:
                        state.update(plan={'queries':['旧证据']},evidence=[],analyze_and_plan=True,retrieve_evidence=True,
                                     write_report=True,audit_report=True)
                        inbox.store.add('report','a','补充',scope,'one')
                        inbox.seen_by_role.update(analyze_and_plan=0,retrieve_evidence=0,write_report=0,audit_report=1)
                    else:
                        self.assertEqual('plan' in state,scope=='wording')
                        inbox.seen_by_role.update(analyze_and_plan=1,retrieve_evidence=1,write_report=1,audit_report=1)
                    report=GenerateResponse(session_id='report-a',version=1,event_id=detection.event_id,
                        created_at=datetime.now(timezone.utc),draft='报告',citations=[],defect_judgments=[],status='draft',
                        engineering_metrics={'duration_ms':1})
                    report._generation_model=ReportModelOutput(draft='报告',citations=[],defect_judgments=[])
                    return report
                request=NS(headers={},app=NS(state=NS(settings=NS(SESSION_DB_PATH=path,REPORT_JOB_TIMEOUT_SECONDS=5))))
                with patch('app.report_agents.generate_report_multi',generate):
                    report=await generate_with_strategy(request,detection,'multi',job_id='a')
                self.assertEqual(calls,2)
                self.assertEqual(report.engineering_metrics['applied_instruction_revision'],1)

    async def test_tool_batch_finishes_before_a_supplement_is_inserted(self):
        from app.runtime_instructions import InstructionStore, InstructionSession, current_instructions
        loops=importlib.import_module('app.agent.loop')
        with TemporaryDirectory() as folder:
            store=InstructionStore(Path(folder)/'sessions.db');store.init()
            with store.connect() as conn,conn:
                conn.execute('CREATE TABLE chat_turns(request_id TEXT PRIMARY KEY,status TEXT,new_version INTEGER)')
                conn.execute("INSERT INTO chat_turns VALUES ('a','running',NULL)")
            tools=[{'id':str(i),'type':'function','function':{'name':'test_tool','arguments':'{}'}} for i in range(2)]
            message=NS(content=None,tool_calls=[NS(id=t['id'],function=NS(**t['function'])) for t in tools],
                       model_dump=lambda **_: {'role':'assistant','tool_calls':tools})
            first=NS(choices=[NS(message=message)],usage=None)
            model=AsyncMock(side_effect=[first,response('完成')])
            count=0
            async def tool(*args):
                nonlocal count
                count+=1
                if count==1: store.add('chat','a','补充要求','auto','one')
                return {'success':True}
            token=current_instructions.set(InstructionSession(store,'chat','a'))
            try:
                with patch.object(loops,'execute_tool',tool):
                    await loops.agent_loop(NS(chat=NS(completions=NS(create=model))),'fake',[],4,'chat')
            finally: current_instructions.reset(token)
            messages=model.call_args_list[1].kwargs['messages']
            self.assertEqual([m['role'] for m in messages[1:5]],['assistant','tool','tool','user'])

    async def test_stream_restarts_answer_after_late_instruction(self):
        from app.runtime_instructions import InstructionStore, InstructionSession, current_instructions
        from tests.test_agent_tracing import Stream
        loops=importlib.import_module('app.agent.loop')
        with TemporaryDirectory() as folder:
            store=InstructionStore(Path(folder)/'sessions.db');store.init()
            with store.connect() as conn,conn:
                conn.execute('CREATE TABLE chat_turns(request_id TEXT PRIMARY KEY,status TEXT,new_version INTEGER)')
                conn.execute("INSERT INTO chat_turns VALUES ('a','running',NULL)")
            first=Stream()
            async def close(): store.add('chat','a','先复检','wording','one')
            first.close=close
            model=AsyncMock(side_effect=[first,Stream()])
            token=current_instructions.set(InstructionSession(store,'chat','a'))
            try:
                events=[event async for event in loops.agent_loop_stream(NS(chat=NS(completions=NS(create=model))),
                    'fake',[],4,'all_stream')]
            finally: current_instructions.reset(token)
            self.assertEqual(sum(e['type']=='done' for e in events),1)
            self.assertTrue(any(e['type']=='instructions_applied' for e in events))
            self.assertEqual(model.await_count,2)

    async def test_commit_checks_revision_and_limit_is_bounded(self):
        from app.runtime_instructions import InstructionStore, InstructionRejected, InstructionPending
        from app.report_store import ReportStore
        with TemporaryDirectory() as folder:
            path=Path(folder)/'sessions.db'
            reports=ReportStore(path);reports.init();reports.start_turn('a','session',None,None)
            store=InstructionStore(path);store.init()
            for i in range(8): store.add('chat','a','补充'+str(i),'auto',str(i))
            with self.assertRaises(InstructionRejected): store.add('chat','a','过多','auto','nine')
            with self.assertRaises(InstructionPending): reports.finish_turn('a',0)
            self.assertEqual(reports.turn('a')['status'],'running')
            reports.finish_turn('a',8)
            self.assertEqual(reports.turn('a')['status'],'complete')

    async def test_late_user_message_is_applied_before_final_answer(self):
        from app.runtime_instructions import InstructionStore, InstructionSession, current_instructions
        loops=importlib.import_module('app.agent.loop')
        with TemporaryDirectory() as folder:
            store=InstructionStore(Path(folder)/'sessions.db');store.init()
            with store.connect() as connection, connection:
                connection.execute('CREATE TABLE chat_turns (request_id TEXT PRIMARY KEY,status TEXT,new_version INTEGER)')
                connection.execute("INSERT INTO chat_turns VALUES ('a','running',NULL)")
            session=InstructionSession(store,'chat','a')
            calls=[]
            async def model(**kwargs):
                calls.append(list(kwargs['messages']))
                if len(calls)==1:
                    store.add('chat','a','请先复检','wording','one')
                    return response('旧答复')
                return response('已加入先复检要求')
            client=NS(chat=NS(completions=NS(create=model)))
            token=current_instructions.set(session)
            try:
                answer,_,_=await loops.agent_loop(client,'fake',[{'role':'user','content':'生成建议'}],4,'chat')
            finally:
                current_instructions.reset(token)
            self.assertEqual(answer,'已加入先复检要求')
            self.assertEqual(calls[1][-1]['role'],'user')
            self.assertIn('请先复检',calls[1][-1]['content'])

    async def test_terminal_tasks_reject_instructions_and_requests_are_idempotent(self):
        from app.runtime_instructions import InstructionStore, InstructionRejected
        with TemporaryDirectory() as folder:
            store=InstructionStore(Path(folder)/'sessions.db');store.init()
            with store.connect() as connection, connection:
                connection.execute('CREATE TABLE chat_turns (request_id TEXT PRIMARY KEY,status TEXT,new_version INTEGER)')
                connection.execute("INSERT INTO chat_turns VALUES ('a','running',NULL)")
            first=store.add('chat','a','补充','auto','same')
            again=store.add('chat','a','补充','auto','same')
            self.assertEqual(first['revision'],again['revision'])
            with store.connect() as connection, connection:
                connection.execute("UPDATE chat_turns SET status='complete'")
            with self.assertRaises(InstructionRejected):
                store.add('chat','a','新要求','auto','other')
