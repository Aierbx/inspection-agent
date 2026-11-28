import importlib
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from tempfile import TemporaryDirectory
from pathlib import Path

from tests.test_agent_tracing import response

loops = importlib.import_module('app.agent.loop')


class ScopedLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_tool_agent_cannot_dispatch_hallucinated_tool(self):
        client = NS(chat=NS(completions=NS(create=AsyncMock(side_effect=[response(tool=True), response('done')]))))
        dispatch = AsyncMock()
        reply, _, _ = await loops.agent_loop(client, 'model', [], 3, 'report', system_prompt='writer',
                                              tool_schemas=[], tool_executor=dispatch)
        self.assertEqual(reply, 'done')
        dispatch.assert_not_called()
        first = client.chat.completions.create.call_args_list[0].kwargs
        self.assertNotIn('tools', first)
        self.assertEqual(first['messages'][0]['content'], 'writer')

    async def test_multi_controller_invokes_all_scoped_subagents_and_saves_one_report(self):
        from app.report_agents import generate_with_strategy
        from app.report_quality import fact_ledger
        from app.report_store import ReportStore
        from app.schemas import DetectionResult
        from eval.runner import load_cases
        raw = load_cases(Path('eval/cases.json'))[0]['input']
        detection = DetectionResult.model_validate(raw)
        original = detection.model_dump(mode='json',exclude_unset=True)
        draft = '# 质量异常报告（草稿）\n## 检测概况\n## 异常明细\n'+ '\n'.join(d['defect_type'] for d in original['defect_result'])+'\n## 判定依据\n证据不足\n## 复检与待补信息\n待补尺寸'
        envelope = {'draft':draft,'facts':fact_ledger(original),'citations':[],
                    'defect_judgments':[{'judgment':'待复核'} for _ in original['defect_result']]}
        calls = []
        controller_done = False
        async def model(**kwargs):
            nonlocal controller_done
            calls.append(kwargs)
            prompt = kwargs['messages'][0]['content']
            if '你是报告总 Agent' in prompt:
                if controller_done:
                    return response('完成')
                controller_done = True
                tools = [{'id':str(i),'type':'function','function':{'name':name,'arguments':'{}'}} for i,name in enumerate(
                    ['analyze_and_plan','retrieve_evidence','write_report','audit_report'])]
                message = NS(content=None, tool_calls=[NS(id=t['id'],function=NS(**t['function'])) for t in tools],
                             model_dump=lambda **_: {'role':'assistant','tool_calls':tools})
                return NS(choices=[NS(message=message)],usage=NS(prompt_tokens=10,completion_tokens=5,total_tokens=15))
            if '你是数据分析与规划' in prompt:
                return response(json.dumps({'queries':['现行气孔规范'],'missing_information':['尺寸']}))
            if '你是规范检索' in prompt:
                return response('未找到证据')
            if '你是质检审核' in prompt:
                return response(json.dumps({'passed':True,'issues':[],'reason':'没有擅自判定合格'}))
            return response(json.dumps(envelope,ensure_ascii=False))
        with TemporaryDirectory() as directory:
            path = Path(directory)/'sessions.db'
            store = ReportStore(path);store.init()
            settings = NS(SESSION_DB_PATH=path,REPORT_JOB_TIMEOUT_SECONDS=10,REPORT_STAGE_TIMEOUT_SECONDS=5,
                          REINSPECTION_CONFIDENCE_THRESHOLD=.8)
            request = NS(headers={},app=NS(state=NS(settings=settings,langfuse=None,max_steps=8,
                model_name='fake',llm_client=NS(chat=NS(completions=NS(create=model))))))
            report = await generate_with_strategy(request,detection,'multi')
            self.assertEqual(report.generation_strategy,'multi')
            self.assertTrue(report.quality_checks['passed'])
            self.assertEqual(len(store.list()),1)
            self.assertEqual(store.latest(report.session_id)[2].draft,envelope['draft'])
            self.assertEqual(report.engineering_metrics['llm_calls'],6)
            for call in calls:
                prompt = call['messages'][0]['content']
                if '你是规范检索' in prompt:
                    self.assertEqual([tool['function']['name'] for tool in call['tools']],['search_knowledge_base_tool'])
                elif '你是报告总 Agent' not in prompt:
                    self.assertNotIn('tools',call)


class QualityTests(unittest.TestCase):
    def test_code_audit_detects_numeric_change_omission_and_fake_standard(self):
        from app.report_quality import assess_report, fact_ledger
        from eval.runner import load_cases
        from pathlib import Path
        detection = load_cases(Path('eval/cases.json'))[0]['input']
        facts = fact_ledger(detection)
        bad = dict(facts)
        bad['quality_metrics.inspected_count'] = 9999
        report = {'draft': '# 报告\nHX-QIM-FAKE-2099', 'citations': [], 'defect_judgments': []}
        audit = assess_report(detection, report, [], bad)
        self.assertFalse(audit['passed'])
        self.assertGreater(audit['numeric_tamper_rate'], 0)
        self.assertGreater(audit['defect_omission_rate'], 0)
        self.assertIn('HX-QIM-FAKE-2099', audit['unverified_standard_ids'])

