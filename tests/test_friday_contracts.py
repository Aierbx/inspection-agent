"""Focused Friday contracts: schema bounds, citation verification and ID protection."""
import copy
import json
from pathlib import Path
import unittest

from pydantic import ValidationError
from app.schemas import DetectionResult, AgentRequest, ReportModelOutput, ModelCitation
from app.routers.report import validate_report_citations
from app.rag.tokenize import tokenize


class FridayContractsTests(unittest.TestCase):
    def setUp(self):
        self.input = json.loads(Path('eval/cases.json').read_text(encoding='utf-8'))[0]['input']

    def test_valid_original_detection_remains_accepted(self):
        self.assertEqual(DetectionResult.model_validate(self.input).event_id,'BC-001')

    def test_confidence_order_and_bounds_rejected(self):
        for values in ((.95,.82,.87),(-.1,.5,.9),(.2,.5,1.1)):
            with self.subTest(values=values):
                value=copy.deepcopy(self.input)
                value['defect_result'][0].update(zip(('min_confidence','avg_confidence','max_confidence'),values))
                with self.assertRaises(ValidationError): DetectionResult.model_validate(value)

    def test_negative_quantities_rejected(self):
        for key in ('defect_count','affected_product_count'):
            value=copy.deepcopy(self.input);value['defect_result'][0][key]=-1
            with self.subTest(key=key), self.assertRaises(ValidationError): DetectionResult.model_validate(value)

    def test_report_selection_must_be_complete(self):
        for fields in ({'report_id':'r'},{'version_id':1},{'report_id':'r','version_id':0}):
            with self.subTest(fields=fields), self.assertRaises(ValidationError):
                AgentRequest(messages=[],**fields)

    def test_unknown_judgment_rejected(self):
        with self.assertRaises(ValidationError):
            ReportModelOutput(draft='草稿',citations=[],defect_judgments=[{'judgment':'可直接放行'}])

    def test_forged_or_duplicate_citation_quote_rejected(self):
        source={'chunk_id':'real','text':'必须人工复检','document_id':'DOC','chapter_id':'1','section_id':'1.1','citation_eligible':True}
        for citations in ([ModelCitation(chunk_id='real',quote='可立即放行')],
                          [ModelCitation(chunk_id='real',quote='人工复检')]*2):
            draft,verified,bad=validate_report_citations('依据[引用:real]',citations,[source])
            self.assertEqual(verified,[]);self.assertEqual(bad,['real'])
            self.assertIn('引用待复核',draft)

    def test_whole_identifiers_in_chinese_context(self):
        tokens=tokenize('焊口W-21对应HX-QIM-PIPE-2025，另查CW-3A-207。')
        for identifier in ('w-21','hx-qim-pipe-2025','cw-3a-207'):
            self.assertIn(identifier,tokens)


if __name__=='__main__': unittest.main()
