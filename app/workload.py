"""Single-process admission and model-call bulkheads with observable bounds."""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from functools import wraps
from starlette.responses import JSONResponse


class CapacityExceeded(Exception):
    pass


def limit_retrieval(function):
    @wraps(function)
    async def limited(*args,**kwargs):
        from app.config import Settings
        loop=asyncio.get_running_loop()
        gate=getattr(loop,'_inspection_rag_gate',None)
        if gate is None:
            settings=Settings()
            gate=BoundedGate(settings.RAG_CONCURRENCY,settings.RAG_QUEUE_LIMIT,settings.RAG_QUEUE_TIMEOUT_SECONDS)
            loop._inspection_rag_gate=gate
        async with gate.enter():
            return await function(*args,**kwargs)
    return limited


class BoundedGate:
    def __init__(self,capacity,queue_limit,wait_seconds):
        self.capacity,self.queue_limit,self.wait_seconds=capacity,queue_limit,wait_seconds
        self.semaphore=asyncio.Semaphore(capacity)
        self.active=self.pending=self.rejected=self.wait_timeouts=0
        self.peak_active=self.peak_pending=0
        self.provider_errors=0
        self.cancelled_calls=0

    @asynccontextmanager
    async def enter(self):
        if self.pending>=self.capacity+self.queue_limit:
            self.rejected+=1
            raise CapacityExceeded('系统并发或排队已达上限，请稍后重试。')
        self.pending+=1
        self.peak_pending=max(self.peak_pending,self.pending)
        acquired=False
        try:
            try:
                async with asyncio.timeout(self.wait_seconds):
                    await self.semaphore.acquire()
                    acquired=True
            except TimeoutError:
                self.wait_timeouts+=1
                self.rejected+=1
                raise CapacityExceeded('排队等待超时，请稍后重试。') from None
            self.active+=1
            self.peak_active=max(self.peak_active,self.active)
            yield
        finally:
            if acquired:
                self.active-=1
                self.semaphore.release()
            self.pending-=1

    def snapshot(self):
        return {'capacity':self.capacity,'queue_limit':self.queue_limit,'active':self.active,
                'waiting':self.pending-self.active,'peak_active':self.peak_active,'peak_pending':self.peak_pending,
                'rejected':self.rejected,'wait_timeouts':self.wait_timeouts,'provider_errors':self.provider_errors,
                'cancelled_calls':self.cancelled_calls}


class LimitedStream:
    def __init__(self,stream,lease):
        self.stream,self.lease,self.closed=stream,lease,False
    def __aiter__(self): return self
    async def __anext__(self):
        try: return await self.stream.__anext__()
        except BaseException:
            await self.close()
            raise
    async def close(self):
        if self.closed: return
        self.closed=True
        try: await self.stream.close()
        finally: await self.lease.__aexit__(None,None,None)


class LimitedModelClient:
    def __init__(self,base,gate):
        self.base,self.gate=base,gate
        self.chat=SimpleNamespace(completions=SimpleNamespace(create=self.create))
    async def create(self,**kwargs):
        lease=self.gate.enter()
        await lease.__aenter__()
        try:
            response=await self.base.chat.completions.create(**kwargs)
        except BaseException as error:
            if isinstance(error,asyncio.CancelledError): self.gate.cancelled_calls+=1
            else: self.gate.provider_errors+=1
            await lease.__aexit__(None,None,None)
            raise
        if kwargs.get('stream'):
            return LimitedStream(response,lease)
        await lease.__aexit__(None,None,None)
        return response
    async def close(self): await self.base.close()


def gates_for(state):
    if not hasattr(state,'workload_gates'):
        settings=getattr(state,'settings',None)
        queue_wait=getattr(settings,'REQUEST_QUEUE_TIMEOUT_SECONDS',5)
        state.workload_gates={
            'chat':BoundedGate(getattr(settings,'CHAT_CONCURRENCY',8),getattr(settings,'CHAT_QUEUE_LIMIT',16),queue_wait),
            'sync_report':BoundedGate(getattr(settings,'SYNC_REPORT_CONCURRENCY',2),getattr(settings,'SYNC_REPORT_QUEUE_LIMIT',4),queue_wait)}
    return state.workload_gates


class WorkloadLimits:
    def __init__(self,app): self.app=app
    async def __call__(self,scope,receive,send):
        if scope['type']!='http' or scope.get('method')!='POST':
            return await self.app(scope,receive,send)
        path=scope.get('path','')
        group='chat' if path in {'/chat','/chat/stream'} else 'sync_report' if path in {'/report/generate','/report/refine'} else None
        if group is None: return await self.app(scope,receive,send)
        state=scope['app'].state
        started=False
        async def track(message):
            nonlocal started
            if message['type']=='http.response.start': started=True
            await send(message)
        try:
            async with gates_for(state)[group].enter():
                settings=getattr(state,'settings',None)
                limit=getattr(settings,'CHAT_TIMEOUT_SECONDS',120) if group=='chat' else getattr(settings,'REPORT_JOB_TIMEOUT_SECONDS',300)
                async with asyncio.timeout(limit):
                    await self.app(scope,receive,track)
        except CapacityExceeded as error:
            if not started:
                await JSONResponse({'detail':str(error)},status_code=429,headers={'Retry-After':'2'})(scope,receive,send)
            else:
                await send({'type':'http.response.body','body':b'data: {"type":"error","message":"capacity_exceeded"}\n\n','more_body':False})
        except TimeoutError:
            if not started:
                await JSONResponse({'detail':'任务达到执行时间上限，请重试。'},status_code=504)(scope,receive,send)
            else:
                await send({'type':'http.response.body','body':b'data: {"type":"error","message":"execution_deadline_exceeded"}\n\n','more_body':False})
