from pathlib import Path
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch, AsyncMock
import json


class PairedReportTests(IsolatedAsyncioTestCase):
    async def test_collected_multi_report_uses_background_strategy_on_live_replay(self):
        import httpx
        from eval.runner import execute_case
        paths=[]
        def transport(request):
            paths.append(request.url.path)
            if request.method=='POST':
                self.assertEqual(json.loads(request.content)['strategy'],'multi')
                return httpx.Response(202,json={'id':'job-a','status':'queued'})
            return httpx.Response(200,json={'status':'complete','result':{
                'session_id':'report-a','version':1,'event_id':'event-a','created_at':'2026-11-27T00:00:00Z',
                'draft':'报告','citations':[],'defect_judgments':[],'status':'draft','engineering_metrics':{'total_tokens':10}}})
        with httpx.Client(base_url='http://test',transport=httpx.MockTransport(transport)) as client:
            with patch('eval.runner.sleep',create=True):
                actual=execute_case(client,{'case_id':'a','case_type':'report','input':{},'generation_strategy':'multi'})
        self.assertEqual(paths,['/report/jobs','/report/jobs/job-a'])
        self.assertTrue(actual['response_valid'])

    async def test_blind_judge_receives_no_architecture_labels_and_records_version(self):
        from eval.report_architecture import judge_pair
        from tests.test_agent_tracing import response
        scores={'faithfulness':4,'professionalism':4,'logic':5}
        model=AsyncMock(return_value=response(json.dumps({'A':scores,'B':scores,'winner':'A','reason':'A引用更充分'})))
        client=NS(chat=NS(completions=NS(create=model)))
        with patch('eval.report_architecture.secrets.randbelow',return_value=1):
            result=await judge_pair(client,'fake',{'event_id':'x'},{
                'single':{'draft':'报告甲','citations':[]},'multi':{'draft':'报告乙','citations':[]}})
        payload=json.loads(model.call_args.kwargs['messages'][1]['content'])
        self.assertEqual(set(payload),{'detection','A','B'})
        self.assertEqual(result['winner'],'single')
        self.assertEqual(result['judge_model'],'fake')
        self.assertEqual(len(result['judge_prompt_sha256']),64)

    async def test_pair_uses_identical_input_and_separate_cost_and_trace(self):
        from eval import report_architecture as module
        from eval.runner import load_cases
        cases = load_cases(module.DATASET)[:1]
        seen = []
        async def fake(client,detection,strategy,timeout):
            seen.append((detection,strategy))
            return {'draft':'检测概况 异常明细 判定依据 复检与待补信息','session_id':strategy,'status':'draft',
                'trace_id':strategy*4,'citations':[],
                'quality_checks':{'passed':True,'defect_omission_rate':0,'numeric_tamper_rate':0,'template_compliance_rate':1},
                'engineering_metrics':{'duration_ms':10,'llm_calls':1,'total_tokens':20}}
        with patch.object(module,'wait_report',fake):
            report = await module.run(cases,NS(EVAL_API_BASE_URL='http://local',REPORT_JOB_TIMEOUT_SECONDS=10))
        self.assertEqual(seen[0][0],seen[1][0])
        self.assertEqual(report['summary']['pass'],2)
        self.assertNotEqual(report['results'][0]['actual']['trace_id'],report['results'][1]['actual']['trace_id'])
        self.assertFalse(report['report_comparison']['quality_judge_enabled'])
        self.assertEqual(report['report_comparison']['strategies']['multi']['total_tokens'],20)
