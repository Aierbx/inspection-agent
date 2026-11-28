import asyncio
from unittest import IsolatedAsyncioTestCase
from types import SimpleNamespace as NS


class LimitTests(IsolatedAsyncioTestCase):
    async def test_request_deadline_releases_admission_and_returns_504(self):
        from app.workload import WorkloadLimits,gates_for
        state=NS(settings=NS(CHAT_TIMEOUT_SECONDS=.01))
        async def stuck(scope,receive,send): await asyncio.Event().wait()
        messages=[]
        async def send(message): messages.append(message)
        await WorkloadLimits(stuck)({'type':'http','method':'POST','path':'/chat','app':NS(state=state)},None,send)
        self.assertEqual(messages[0]['status'],504)
        self.assertEqual(gates_for(state)['chat'].active,0)

    async def test_queue_is_bounded_and_cancel_releases_slot(self):
        from app.workload import BoundedGate, CapacityExceeded
        gate=BoundedGate(1,1,.1)
        entered=asyncio.Event()
        async def hold():
            async with gate.enter():
                entered.set();await asyncio.Event().wait()
        first=asyncio.create_task(hold());await entered.wait()
        second=asyncio.create_task(hold());await asyncio.sleep(0)
        with self.assertRaises(CapacityExceeded):
            async with gate.enter(): pass
        second.cancel();await asyncio.gather(second,return_exceptions=True)
        first.cancel();await asyncio.gather(first,return_exceptions=True)
        self.assertEqual(gate.active,0)
        self.assertEqual(gate.pending,0)
        async with gate.enter(): self.assertEqual(gate.active,1)

    async def test_stream_holds_model_permit_until_close(self):
        from app.workload import LimitedModelClient, BoundedGate
        from tests.test_agent_tracing import Stream
        from unittest.mock import AsyncMock
        gate=BoundedGate(1,0,.1)
        client=LimitedModelClient(NS(chat=NS(completions=NS(create=AsyncMock(return_value=Stream())))),gate)
        stream=await client.chat.completions.create(stream=True)
        self.assertEqual(gate.active,1)
        await stream.close();await stream.close()
        self.assertEqual(gate.active,0)
