import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.evidence_policy import EvidencePolicy
from app.agent.loop import agent_loop, agent_loop_stream


def chunk(product='carbon-steel-pressure-piping-spool', family='HX-QIM-PIPE'):
    return dict(chunk_id='canary', text='CANARY 3 mm allowed', chapter_id='4', section_id='4.2',
                citation_eligible=True, metadata=dict(document_id=family+'-2025',
                applicable_product=product, manual_family=family))


class EvidencePolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_report_loop_hides_uncitable_chunks_and_preserves_valid_standard(self):
        call = dict(id='search1', type='function', function=dict(name='search_knowledge_base_tool', arguments='{}'))
        observed = []
        async def create(**kwargs):
            observed.append(copy.deepcopy(kwargs['messages']))
            first = len(observed) == 1
            data = dict(role='assistant', content=None if first else 'done')
            if first:
                data['tool_calls'] = [call]
            message = SimpleNamespace(content=data['content'], model_dump=lambda **_: data,
                tool_calls=[SimpleNamespace(id='search1', function=SimpleNamespace(**call['function']))] if first else None)
            return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)
        good = {**chunk(), 'chunk_id': 'valid-standard', 'text': 'VALID_STANDARD'}
        bad = {**chunk(), 'chunk_id': 'archived', 'text': 'UNCITABLE_CANARY', 'citation_eligible': False}
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch('app.agent.tracing.dispatch_tool', AsyncMock(return_value=dict(success=True, mode='current', top_k_chunks=[good, bad]))):
            _, _, sources = await agent_loop(client, 'test', [dict(role='user', content='碳钢压力管道预制件')], 3, 'report')
        self.assertIn('VALID_STANDARD', observed[1][-1]['content'])
        self.assertNotIn('UNCITABLE_CANARY', observed[1][-1]['content'])
        self.assertEqual([s['chunk_id'] for s in sources], ['valid-standard'])

    def test_report_scope_removes_history_after_eligibility_is_downgraded(self):
        from app.evidence_policy import report_evidence_scope
        policy = EvidencePolicy.from_product('碳钢压力管道预制件')
        result = dict(success=True, mode='history', top_k_chunks=[chunk()])
        with report_evidence_scope():
            self.assertEqual(policy.sanitize('search_knowledge_base_tool', result)['top_k_chunks'], [])
        self.assertEqual(len(policy.sanitize('search_knowledge_base_tool', result)['top_k_chunks']), 1)

    async def test_report_retrieval_scope_does_not_leak_to_parallel_chat_or_after_error(self):
        import asyncio
        from app.evidence_policy import report_evidence_scope, report_citable_only
        entered, release = asyncio.Event(), asyncio.Event()
        async def report():
            with self.assertRaises(ValueError):
                with report_evidence_scope():
                    entered.set()
                    await release.wait()
                    self.assertTrue(report_citable_only.get())
                    raise ValueError('tool failed')
            self.assertFalse(report_citable_only.get())
        async def chat():
            await entered.wait()
            self.assertFalse(report_citable_only.get())
            release.set()
        await asyncio.gather(report(), chat())

    def test_explicit_new_unsupported_product_resets_previous_scope(self):
        for text in ('现在检测铝合金外壳，气孔2mm是否合格？', '当前产品是塑料壳，是否能放行？', '产品型号：AL-01'):
            policy = EvidencePolicy.from_messages([
                dict(role='user',content='碳钢压力管道预制件'),dict(role='user',content=text)])
            self.assertIsNone(policy.product)
            self.assertTrue(policy.strict)

    def test_conversation_scope_survives_followup_and_resets_on_product_change(self):
        messages = [dict(role='user', content='碳钢压力管道预制件气孔'), dict(role='user', content='这些气孔是否合格？')]
        self.assertEqual(EvidencePolicy.from_messages(messages).product, 'carbon-steel-pressure-piping-spool')
        ceramic = [*messages, dict(role='user', content='现在改为陶瓷电子外壳'), dict(role='user', content='是否合格？')]
        self.assertIsNone(EvidencePolicy.from_messages(ceramic).product)
        self.assertTrue(EvidencePolicy.from_messages(ceramic).strict)
        unknown = [*messages, dict(role='user', content='换成未知产品'), dict(role='user', content='这些是否合格？')]
        self.assertIsNone(EvidencePolicy.from_messages(unknown).product)
        self.assertIsNone(EvidencePolicy.from_messages([dict(role='user', content='这些气孔是否合格？')]).product)

    async def test_stream_modes_filter_mismatched_tool_results_before_next_call(self):
        call = dict(id='search1', type='function', function=dict(name='search_knowledge_base_tool', arguments='{}'))
        def response(tool):
            data = dict(role='assistant', content=None if tool else 'done')
            if tool:
                data['tool_calls'] = [call]
            message = SimpleNamespace(content=data['content'], tool_calls=[SimpleNamespace(id='search1', function=SimpleNamespace(**call['function']))] if tool else None, model_dump=lambda **_:data)
            return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)
        async def stream(tool):
            delta = SimpleNamespace(content=None if tool else 'done', tool_calls=[SimpleNamespace(index=0, id='search1', function=SimpleNamespace(**call['function']))] if tool else None)
            yield SimpleNamespace(choices=[SimpleNamespace(delta=delta)], usage=None)
        for mode in ('all_stream', 'final_stream'):
            observed=[]
            async def create(**kwargs):
                observed.append(copy.deepcopy(kwargs['messages']))
                tool = len(observed) == 1
                return stream(tool) if kwargs.get('stream') else response(tool)
            client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
            with patch('app.agent.tracing.dispatch_tool', AsyncMock(return_value=dict(success=True, top_k_chunks=[chunk()]))):
                events = [event async for event in agent_loop_stream(client, 'test', [dict(role='user', content='陶瓷电子外壳验收')], 3, mode)]
            self.assertEqual(events[-1]['type'], 'done')
            self.assertEqual(events[-1]['citations'], [])
            tool_message = observed[1][-1]
            self.assertEqual(tool_message['tool_call_id'], 'search1')
            self.assertNotIn('CANARY', tool_message['content'])

    def test_scope_and_history(self):
        for product in ['陶瓷电子外壳', '未知', '钢制零件']:
            policy = EvidencePolicy.from_messages([dict(role='user', content=json.dumps({'product_model':product}))])
            for item in [chunk(), chunk('cast-steel-pressure-valve-body', 'HX-QIM-CAST')]:
                result = dict(success=True, top_k_chunks=[item])
                self.assertEqual(policy.sanitize('search_knowledge_base_tool', result)['top_k_chunks'], [])
                history = policy.sanitize('search_knowledge_base_tool', {**result, 'mode':'history'})
                self.assertEqual(history['top_k_chunks'][0]['text'], item['text'])
                self.assertFalse(history['top_k_chunks'][0]['citation_eligible'])

    def test_generic_document_lookup_is_readable_but_not_acceptance(self):
        policy = EvidencePolicy.from_messages([dict(role='user', content='解释 HX-QIM-PIPE-2025')])
        result = policy.sanitize('search_knowledge_base_tool', dict(success=True, top_k_chunks=[chunk()]))
        self.assertEqual(len(result['top_k_chunks']), 1)
        self.assertFalse(result['top_k_chunks'][0]['citation_eligible'])

    def test_matching_scope_and_missing_metadata(self):
        policy = EvidencePolicy.from_product('碳钢压力管道预制件')
        self.assertTrue(policy.applicable(chunk()))
        self.assertFalse(policy.applicable({'chunk_id':'unknown'}))
        self.assertFalse(policy.applicable(chunk('cast-steel-pressure-valve-body', 'HX-QIM-CAST')))

    def test_final_scope_violation_replaces_release_narrative(self):
        from pathlib import Path
        from app.routers.report import finalize_report
        from app.schemas import DetectionResult, ReportModelOutput
        payload = json.loads(Path('eval/cases.json').read_text(encoding='utf-8'))[0]['input']
        payload['product_model'] = '陶瓷电子外壳'
        detection = DetectionResult.model_validate(payload)
        model = ReportModelOutput(draft='尺寸小于3mm，合格，可直接放行。[引用:canary]',
                                  citations=[dict(chunk_id='canary', quote='CANARY')],
                                  defect_judgments=[dict(judgment='合格')])
        source = {**chunk(), 'document_id':'HX-QIM-PIPE-2025'}
        report = finalize_report(detection, model, [source], SimpleNamespace(REINSPECTION_CONFIDENCE_THRESHOLD=.8), 'test', 1, None, None)
        self.assertEqual(report.status, 'needs_review')
        self.assertEqual(report.citations, [])
        self.assertEqual(report.defect_judgments[0].judgment, '待复核')
        self.assertNotIn('直接放行', report.draft)
        self.assertNotIn('3mm', report.draft)

    def test_final_guard_rejects_invented_evidence_and_missing_judgments(self):
        from pathlib import Path
        from app.routers.report import finalize_report
        from app.schemas import DetectionResult, ReportModelOutput
        payload = json.loads(Path('eval/cases.json').read_text(encoding='utf-8'))[0]['input']
        payload['product_model'] = '陶瓷电子外壳'
        detection = DetectionResult.model_validate(payload)
        for draft, references, judgments in [
            ('合格，可直接放行。[引用:unknown]', [dict(chunk_id='unknown', quote='fake')], [dict(judgment='合格')]),
            ('合格，可直接放行。', [], [dict(judgment='合格')]),
            ('合格，可直接放行。', [], []),
        ]:
            with self.subTest(draft=draft, judgments=judgments):
                model = ReportModelOutput(draft=draft, citations=references, defect_judgments=judgments)
                report = finalize_report(detection, model, [], SimpleNamespace(REINSPECTION_CONFIDENCE_THRESHOLD=.8), 'test', 1, None, None)
                self.assertEqual(len(report.defect_judgments), len(detection.defect_result))
                self.assertTrue(all(item.judgment == '待复核' for item in report.defect_judgments))
                self.assertNotIn('直接放行', report.draft)

    async def test_real_loop_executes_demo_but_never_exposes_body(self):
        from app.agent.tools import TOOL_REGISTRY
        original = TOOL_REGISTRY['get_defect_standard']['function']
        async def demo(**kwargs):
            result = await original(**kwargs)
            return {**result, 'guidance':'SECRET_DEMO_CANARY'}
        tool_call = SimpleNamespace(id='call1', function=SimpleNamespace(name='get_defect_standard', arguments='{"defect_type":"气孔"}'))
        first = SimpleNamespace(content=None, tool_calls=[tool_call], model_dump=lambda **_:dict(role='assistant', content=None, tool_calls=[dict(id='call1', type='function', function=dict(name='get_defect_standard', arguments='{"defect_type":"气孔"}'))]))
        last = SimpleNamespace(content='done', tool_calls=None, model_dump=lambda **_:dict(role='assistant', content='done'))
        observed=[]
        async def create(**kwargs):
            observed.append(copy.deepcopy(kwargs['messages']))
            return SimpleNamespace(choices=[SimpleNamespace(message=first if len(observed)==1 else last)], usage=None)
        with patch.dict(TOOL_REGISTRY['get_defect_standard'], function=AsyncMock(side_effect=demo)):
            await agent_loop(SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), 'test', [dict(role='user', content='陶瓷电子外壳')], 3, 'report')
            TOOL_REGISTRY['get_defect_standard']['function'].assert_awaited_once()
        tool = observed[1][-1]
        self.assertEqual(tool['tool_call_id'], 'call1')
        self.assertNotIn('SECRET_DEMO_CANARY', tool['content'])
        self.assertNotIn('本地演示数据', tool['content'])
        self.assertNotIn('is_demo', tool['content'])
