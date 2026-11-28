"""Check new RAG sources locally, without making any LLM API calls."""
import argparse
import asyncio
import json
from pathlib import Path


async def main(output):
    from app.rag.retriever import search_knowledge_base, settings
    from app.rag.ingest import get_or_create_collection,load_manifest
    from app.evidence_policy import EvidencePolicy
    queries=[
        ('铝合金压铸壳体','HX-QIM-ALDIE-2026','1.5'),
        ('PA66连接器外壳','HX-QIM-PA66-2026','0.8'),
        ('氧化铝绝缘套管','HX-QIM-ALUMINA-2026','0.3'),
        ('低合金承压钢板','HX-QIM-PLATE-2026','30'),
    ]
    results=[]
    semantic_queries={
        'HX-QIM-ALDIE-2026':'铝合金压铸壳体 非关键外观区 孤立气孔 最大直径 CT 气密',
        'HX-QIM-PA66-2026':'PA66连接器外壳 非功能区 气泡 最大直径 深度 装配',
        'HX-QIM-ALUMINA-2026':'氧化铝绝缘套管 烧结浅坑 口径 深度 电气试验',
        'HX-QIM-PLATE-2026':'低合金承压钢板 承压路径 分层 非关键加工余量区 处置',
    }
    for product,document,term in queries:
        result=await search_knowledge_base(document+' 气孔 气泡 分层 判定 现行限值','current',strategy=settings.RETRIEVE_STRATEGY)
        hits=result['top_k_chunks']
        matching=[h for h in hits if h['metadata']['document_id']==document]
        policy=EvidencePolicy.from_product(product)
        ok=bool(matching) and any(term in h['text'] for h in matching) and all(policy.applicable(h) for h in matching)
        results.append({'query':document,'mode':'current','passed':ok,'document_ids':[h['metadata']['document_id'] for h in hits]})
        result=await search_knowledge_base(semantic_queries[document],'current',strategy=settings.RETRIEVE_STRATEGY)
        matches=[h for h in result['top_k_chunks'] if h['metadata']['document_id']==document]
        semantic_term='拒收' if document=='HX-QIM-PLATE-2026' else term
        results.append({'query':semantic_queries[document],'mode':'current','kind':'semantic_product_query',
                        'expected_evidence':semantic_term,
                        'passed':any(semantic_term in h['text'] and policy.applicable(h) for h in matches),
                        'document_ids':[h['metadata']['document_id'] for h in result['top_k_chunks']]})
        historical='HX-DEMO-2026-'+document.split('-')[2]+'-002'
        result=await search_knowledge_base(historical,'history',strategy=settings.RETRIEVE_STRATEGY)
        ids=[h['metadata']['document_id'] for h in result['top_k_chunks']]
        results.append({'query':historical,'mode':'history','passed':historical in ids,'document_ids':ids})
    collection=get_or_create_collection()
    manifest=load_manifest()
    evidence={'passed':all(row['passed'] for row in results),'source_documents':len(manifest['documents']),
              'indexed_chunks':collection.count(),'checks':results,'llm_api_calls':0}
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(evidence,ensure_ascii=False),flush=True)
    return 0 if evidence['passed'] else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path('eval/reports/corpus-expansion-validation-2026-11-28.json'))
    raise SystemExit(asyncio.run(main(parser.parse_args().output)))
