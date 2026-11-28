import importlib
import json
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from app import session_store
from app.schemas import AgentRequest

routes = importlib.import_module("app.routers.chat")


class RecordingClient:
    def __init__(self):
        self.records = []

    @contextmanager
    def start_as_current_observation(self, **data):
        record = SimpleNamespace(data=data, updates=[], ended=False)
        record.update = lambda **fields: record.updates.append(fields)
        self.records.append(record)
        try:
            yield record
        finally:
            record.ended = True


class ChatTracingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.path_patch = patch.object(
            session_store.settings,
            "SESSION_DB_PATH",
            Path(self.folder.name) / "sessions.db",
        )
        self.path_patch.start()
        session_store.init_db()
        self.client = RecordingClient()
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            langfuse=self.client,
            llm_client=None,
            model_name="test-model",
            max_steps=3,
            settings=SimpleNamespace(
                CHAT_HISTORY_MAX_TURNS=10, CHAT_CONTEXT_TOKEN_BUDGET=12000
            ),
        )))
        self.sid = session_store.create_session()
        self.req = AgentRequest(
            session_id=self.sid,
            messages=[{"role": "user", "content": "hello"}],
        )
        self.sessions = []

        @contextmanager
        def propagate(**fields):
            self.sessions.append(fields["session_id"])
            yield

        self.propagation_patch = patch(
            "app.chat_tracing.propagate_attributes", propagate
        )
        self.propagation_patch.start()

    def tearDown(self):
        self.propagation_patch.stop()
        self.path_patch.stop()
        self.folder.cleanup()

    async def test_chat_records_current_input_and_final_answer(self):
        session_store.save_messages(self.sid, [
            {"role": "user", "content": "old"},
            {"role": "assistant", "content": "old answer"},
        ])

        async def loop(**kwargs):
            self.assertEqual(len(kwargs["messages"]), 3)
            kwargs["output_messages"].append({"role": "assistant", "content": "answer"})
            return "answer", 2, []

        with patch.object(routes, "agent_loop", loop):
            response = await routes.chat(self.req, self.request)
        record = self.client.records[0]
        self.assertEqual(record.data["name"], "chat")
        self.assertEqual(record.data["input"], [{"role": "user", "content": "hello"}])
        self.assertEqual(record.updates[-1]["output"], response.reply)
        self.assertEqual(record.updates[-1]["metadata"]["steps"], 2)
        self.assertEqual(self.sessions, [self.sid])
        self.assertTrue(record.ended)

    async def test_stream_records_final_answer_after_save_for_both_strategies(self):
        async def stream(**kwargs):
            yield {"type": "step", "step": 2}
            yield {"type": "delta", "text": "intermediate text"}
            kwargs["output_messages"].append({"role": "assistant", "content": "final"})
            yield {"type": "done", "steps": 2}

        for strategy in ("A", "B"):
            with patch.object(routes, "agent_loop_stream", stream):
                response = await routes.chat_sse(self.req, self.request, strategy)
                async for raw in response.body_iterator:
                    event = json.loads(raw[6:])
                    self.assertFalse(self.client.records[-1].ended)
                    if event["type"] == "done":
                        self.assertEqual(session_store.load_history(self.sid)[-1]["content"], "final")
            record = self.client.records[-1]
            self.assertTrue(record.ended)
            self.assertEqual(record.updates[-1]["output"], "final")
            self.assertEqual(record.updates[-1]["metadata"]["strategy"], strategy)

    async def test_chat_exception_is_recorded_and_propagated(self):
        async def loop(**kwargs):
            raise RuntimeError("model failed")

        with patch.object(routes, "agent_loop", loop):
            with self.assertRaises(RuntimeError):
                await routes.chat(self.req, self.request)
        record = self.client.records[-1]
        self.assertTrue(record.ended)
        self.assertEqual(record.updates[-1]["level"], "ERROR")
        self.assertEqual(record.updates[-1]["metadata"]["error_type"], "RuntimeError")
        self.assertEqual(session_store.load_history(self.sid), [])

    async def test_stream_error_event_is_recorded(self):
        async def stream(**kwargs):
            yield {"type": "error", "message": "tool limit"}

        with patch.object(routes, "agent_loop_stream", stream):
            response = await routes.chat_sse(self.req, self.request)
            events = [json.loads(raw[6:]) async for raw in response.body_iterator]
        self.assertEqual(events[-1]["type"], "error")
        self.assertEqual(self.client.records[-1].updates[-1]["level"], "ERROR")
        self.assertEqual(session_store.load_history(self.sid), [])

    async def test_stream_close_ends_trace_without_saving_partial_turn(self):
        response = await routes.chat_sse(self.req, self.request)
        await anext(response.body_iterator)
        await response.body_iterator.aclose()
        record = self.client.records[-1]
        self.assertTrue(record.ended)
        self.assertEqual(record.updates[-1]["metadata"]["status"], "cancelled")
        self.assertEqual(session_store.load_history(self.sid), [])

    async def test_chat_without_tracing_still_works(self):
        self.request.app.state.langfuse = None

        async def loop(**kwargs):
            kwargs["output_messages"].append({"role": "assistant", "content": "ok"})
            return "ok", 1, []

        with patch.object(routes, "agent_loop", loop):
            response = await routes.chat(self.req, self.request)
        self.assertEqual(response.reply, "ok")
        self.assertEqual(self.client.records, [])


if __name__ == "__main__":
    unittest.main()
