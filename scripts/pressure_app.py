"""Isolated deterministic provider for service-capacity tests; never use as production app."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.update(API_KEY='pressure-test',BASE_URL='http://unused.invalid',LANGFUSE_PUBLIC_KEY='',LANGFUSE_SECRET_KEY='',
                  SESSION_DB_PATH='/tmp/inspection-pressure/sessions.db')

from app.main import app
from app.report_quality import fact_ledger
from app.agent.tools import TOOL_REGISTRY
from app.workload import LimitedModelClient


def message(content=None,tools=None):
    data={'role':'assistant','content':content}
    if tools: data['tool_calls']=tools
    return NS(content=content,tool_calls=[NS(id=t['id'],function=NS(**t['function'])) for t in tools] if tools else None,
              model_dump=lambda **_:data)


def tool_call(name,args=None):
    return {'id':name,'type':'function','function':{'name':name,'arguments':json.dumps(args or {},ensure_ascii=False)}}


class FakeStream:
    def __init__(self,text):
        self.chunks=iter([NS(choices=[NS(delta=NS(content=text,tool_calls=None))],usage=None),
                          NS(choices=[],usage=NS(total_tokens=40,prompt_tokens=30,completion_tokens=10))])
    def __aiter__(self): return self
    async def __anext__(self):
        await asyncio.sleep(.005)
        try: return next(self.chunks)
        except StopIteration: raise StopAsyncIteration
    async def close(self): pass


class FakeModel:
    def __init__(self): self.chat=NS(completions=NS(create=self.create))
    async def create(self,**kwargs):
        await asyncio.sleep(float(os.environ.get('PRESSURE_MODEL_DELAY','2')))
        messages=kwargs['messages'];prompt=messages[0]['content'];payload={}
        for item in messages[1:]:
            if item.get('role')=='user':
                try:
                    value=json.loads(item['content'])
                    if isinstance(value,dict): payload=value
                except (ValueError,TypeError): pass
        latest=next((m.get('content','') for m in reversed(messages) if m.get('role')=='user'),'')
        tools=None
        if '你是报告总 Agent' in prompt:
            tools=None if any(m.get('role')=='tool' for m in messages) else [tool_call(name) for name in
                ['analyze_and_plan','retrieve_evidence','write_report','audit_report']]
            text='完成'
        elif '你是数据分析与规划' in prompt:
            text=json.dumps({'queries':['压力测试规范'],'missing_information':['尺寸']})
        elif '你是规范检索' in prompt:
            tools=None if any(m.get('role')=='tool' for m in messages) else [tool_call('search_knowledge_base_tool',{'query':'压力测试','mode':'current'})]
            text='未找到足够证据'
        elif '你是质检审核' in prompt:
            text=json.dumps({'passed':True,'issues':[],'reason':'模拟审核，仅用于服务压力测试'})
        elif 'numeric_facts' in payload or ('detection' in payload and '报告' in prompt):
            detection=payload.get('detection',{})
            text=json.dumps({'draft':'# 压力测试报告\n## 检测概况\n'+str(detection.get('event_id',''))
                +'\n## 异常明细\n'+'\n'.join(d['defect_type'] for d in detection.get('defect_result',[]))
                +'\n## 判定依据\n无充分证据\n## 复检与待补信息\n待补尺寸',
                'facts':fact_ledger(detection),'citations':[],
                'defect_judgments':[{'judgment':'待复核'} for _ in detection.get('defect_result',[])]},ensure_ascii=False)
        elif 'W-21' in latest and not any(m.get('role')=='tool' for m in messages):
            tools=[tool_call('search_knowledge_base_tool',{'query':'W-21','mode':'current'})];text=None
        else: text='模拟答复：'+latest[-250:]
        if kwargs.get('stream'): return FakeStream(text or '')
        return NS(choices=[NS(message=message(text,tools))],usage=NS(prompt_tokens=30,completion_tokens=10,total_tokens=40))
    async def close(self): pass


async def fake_search(**kwargs):
    await asyncio.sleep(.05)
    return {'success':True,'top_k_chunks':[]}


original=app.router.lifespan_context
@asynccontextmanager
async def pressure_lifespan(application):
    async with original(application):
        application.state.llm_client=LimitedModelClient(FakeModel(),application.state.model_gate)
        TOOL_REGISTRY['search_knowledge_base_tool']['function']=fake_search
        yield
app.router.lifespan_context=pressure_lifespan

if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='0.0.0.0',port=int(os.environ.get('PORT','8000')),log_level='warning')
