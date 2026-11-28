import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from pydantic import ValidationError
from app.evidence_policy import EvidencePolicy
from app.schemas import DetectionResult
from app.rag.ingest import parse_document

ROOT=Path(__file__).resolve().parents[1]
PROFILES={
    '铝合金压铸壳体':('aluminum-diecast-housing','HX-QIM-ALDIE'),
    'PA66连接器外壳':('pa66-connector-housing','HX-QIM-PA66'),
    '氧化铝绝缘套管':('alumina-insulating-sleeve','HX-QIM-ALUMINA'),
    '低合金承压钢板':('low-alloy-pressure-plate','HX-QIM-PLATE'),
}


class ExpandedCorpusTests(unittest.TestCase):
    def test_alphanumeric_family_still_checks_invented_standards(self):
        from app.report_quality import assess_report
        result=assess_report({'defect_result':[]}, {'draft':'依据HX-QIM-PA66-2099','citations':[],'defect_judgments':[]}, [])
        self.assertIn('HX-QIM-PA66-2099',result['unverified_standard_ids'])

    def test_new_product_scope_and_cross_product_exclusion(self):
        for name,(slug,family) in PROFILES.items():
            policy=EvidencePolicy.from_product(name)
            self.assertEqual(policy.product,slug)
            source={'metadata':{'applicable_product':slug,'manual_family':family}}
            self.assertTrue(policy.applicable(source))
            self.assertFalse(EvidencePolicy.from_product('陶瓷电子外壳').applicable(source))
        self.assertEqual(EvidencePolicy.from_messages([{'role':'user','content':'氧化铝绝缘套管陶瓷表面有气孔'}]).product,'alumina-insulating-sleeve')

    def test_version_catalog_and_source_metadata(self):
        catalog=json.loads((ROOT/'data/catalog.json').read_text(encoding='utf-8'))
        for slug,family in PROFILES.values():
            chain=catalog['manual_families'][family]
            self.assertEqual(chain,{'current':family+'-2026','previous':family+'-2025'})
            for year in (2025,2026):
                document=parse_document(ROOT/f'data/standards/{family}-{year}.md')
                self.assertEqual(document['applicable_product'],slug)
                text=document['content']
                self.assertIn('合成',text)
                self.assertIn('citation_eligible: '+('true' if year==2026 else 'false'),text)

    def test_new_histories_have_resolvable_current_references(self):
        reports=list((ROOT/'data/reports').glob('HX-DEMO-2026-*.md'))
        self.assertEqual(len(reports),12)
        catalog=json.loads((ROOT/'data/catalog.json').read_text(encoding='utf-8'))
        for path in reports:
            doc=parse_document(path)
            self.assertTrue(doc['cited_ids'])
            for document in doc['cited_ids']:
                self.assertIn(document,catalog['current_manuals'])
                self.assertTrue((ROOT/f'data/standards/{document}.md').is_file())

    def test_detection_json_contracts_and_deliberate_invalid_case(self):
        files=sorted((ROOT/'data/test_inputs').glob('*.json'))
        self.assertEqual(len(files),10)
        for path in files:
            payload=json.loads(path.read_text(encoding='utf-8'))
            if path.name.startswith('10-'):
                with self.assertRaises(ValidationError): DetectionResult.model_validate(payload)
            else:
                DetectionResult.model_validate(payload)


if __name__=='__main__': unittest.main()


class ExplicitDocumentScopeTests(unittest.IsolatedAsyncioTestCase):
    async def test_report_scope_prefilters_both_vector_and_keyword_candidates(self):
        from app.rag import retriever
        from app.evidence_policy import report_evidence_scope
        index = Mock(); index.search.return_value = []
        collection = Mock(); collection.query.return_value = dict(ids=[[]], documents=[[]], metadatas=[[]], distances=[[]])
        with patch.object(retriever.BM25Index, 'load', return_value=index), \
             patch.object(retriever, 'create_embeddings', return_value=[[0.1]]), \
             patch.object(retriever, 'get_or_create_collection', return_value=collection):
            with report_evidence_scope():
                await retriever.search_knowledge_base('porosity', 'history', strategy='hybrid')
            self.assertEqual(index.search.call_args.kwargs['where'], {'citation_eligible': True})
            self.assertEqual(collection.query.call_args.kwargs['where'], {'citation_eligible': True})
            await retriever.search_knowledge_base('porosity', 'history', strategy='hybrid')
            self.assertIsNone(index.search.call_args.kwargs['where'])
            self.assertIsNone(collection.query.call_args.kwargs['where'])

    async def test_named_report_scopes_history_even_when_id_not_in_body(self):
        from app.rag import retriever
        index=Mock();index.search.return_value=[]
        manifest={'documents':{'report.md':{'document_id':'HX-DEMO-2026-PA66-002'}}}
        with patch.object(retriever,'load_manifest',return_value=manifest), \
             patch.object(retriever.BM25Index,'load',return_value=index):
            await retriever.search_knowledge_base('查HX-DEMO-2026-PA66-002处置','history',strategy='bm25')
        self.assertEqual(index.search.call_args.kwargs['where'],{'document_id':'HX-DEMO-2026-PA66-002'})

    async def test_named_current_manual_cannot_be_displaced_by_citing_reports(self):
        from app.rag import retriever
        index=Mock();index.search.return_value=[]
        manifest={'documents':{'manual.md':{'document_id':'HX-QIM-PA66-2026'}}}
        with patch.object(retriever,'load_manifest',return_value=manifest), \
             patch.object(retriever.BM25Index,'load',return_value=index):
            await retriever.search_knowledge_base('HX-QIM-PA66-2026气泡阈值','current',strategy='bm25')
        self.assertEqual(index.search.call_args.kwargs['where'],{'citation_eligible':True,'document_id':'HX-QIM-PA66-2026'})
