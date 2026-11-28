import copy
import importlib
import unittest
from contextlib import contextmanager
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from app.agent.tracing import execute_tool

loops = importlib.import_module("app.agent.loop")

CALL = {"id": "call1", "type": "function",
        "function": {"name": "test_tool", "arguments": "{}"}}


class RecordingClient:
    def __init__(self):
        self.records = []

    @contextmanager
    def start_as_current_observation(self, **fields):
        record = NS(fields=copy.deepcopy(fields), updates=[], ended=False)
        record.update = lambda **data: record.updates.append(data)
        self.records.append(record)
        try:
            yield record
        finally:
            record.ended = True


def response(content=None, tool=False):
    data = {"role": "assistant", "content": content}
    if tool:
        data["tool_calls"] = [CALL]
    message = NS(
        content=content,
        tool_calls=[NS(id="call1", function=NS(**CALL["function"]))] if tool else None,
        model_dump=lambda **kwargs: data,
    )
    return NS(choices=[NS(message=message)], usage=usage())


def usage():
    return NS(prompt_tokens=10, completion_tokens=3, total_tokens=13)


class Stream:
    def __init__(self, tool=False):
        delta = NS(content=None, tool_calls=[
            NS(index=0, id="call1", function=NS(**CALL["function"]))
        ]) if tool else NS(content="answer", tool_calls=None)
        self.chunks = iter([
            NS(choices=[NS(delta=delta)], usage=None),
            NS(choices=[], usage=usage()),
        ])
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self.chunks)
        except StopIteration:
            raise StopAsyncIteration

    async def close(self):
        self.closed = True


class AgentTracingTests(unittest.IsolatedAsyncioTestCase):
    async def test_normal_tool_round_records_usage_and_complete_tool_history(self):
        tracing = RecordingClient()
        client = NS(chat=NS(completions=NS(create=AsyncMock(side_effect=[
            response(tool=True), response("answer")
        ]))))
        generated = []
        with patch("app.agent.tracing.dispatch_tool", AsyncMock(return_value={"success": True})):
            reply, steps, sources = await loops.agent_loop(
                client, "model", [{"role": "user", "content": "question"}],
                3, "chat", generated, tracing,
            )
        self.assertEqual((reply, steps, sources), ("answer", 2, []))
        self.assertEqual([r.fields["as_type"] for r in tracing.records],
                         ["generation", "tool", "generation"])
        self.assertEqual(tracing.records[0].updates[-1]["usage_details"],
                         {"input": 10, "output": 3, "total": 13})
        self.assertEqual(generated[0]["tool_calls"][0]["id"], generated[1]["tool_call_id"])
        self.assertTrue(all(r.ended for r in tracing.records))

    async def test_both_stream_modes_record_every_actual_model_call(self):
        for mode, expected_calls in (("all_stream", 2), ("final_stream", 3)):
            with self.subTest(mode=mode):
                tracing = RecordingClient()
                streams = [Stream(tool=True), Stream()]
                responses = streams if mode == "all_stream" else [
                    response(tool=True), response("draft"), streams[-1]
                ]
                client = NS(chat=NS(completions=NS(
                    create=AsyncMock(side_effect=responses)
                )))
                generated = []
                with patch("app.agent.tracing.dispatch_tool", AsyncMock(return_value={"success": True})):
                    events = [e async for e in loops.agent_loop_stream(
                        client, "model", [{"role": "user", "content": "question"}],
                        3, mode, generated, tracing,
                    )]
                generations = [r for r in tracing.records if r.fields["as_type"] == "generation"]
                self.assertEqual(len(generations), expected_calls)
                self.assertEqual(events[-1]["metrics"]["total_tokens"], 13 * expected_calls)
                self.assertEqual(generated[-1]["content"], "answer")
                self.assertTrue(all(r.ended for r in tracing.records))
                self.assertTrue(streams[-1].closed)
                for record in generations:
                    self.assertTrue(any("usage_details" in u for u in record.updates))
                self.assertTrue(any("completion_start_time" in u for u in generations[-1].updates))

    async def test_tool_errors_are_recorded_and_remain_tool_results(self):
        cases = [
            ("invalid", AsyncMock(), "invalid_tool_arguments_json"),
            ("{}", AsyncMock(side_effect=TimeoutError()), "tool_timeout"),
            ("{}", AsyncMock(return_value={"success": False, "error": "invalid_arguments"}),
             "invalid_arguments"),
        ]
        for arguments, dispatch, expected in cases:
            with self.subTest(error=expected):
                tracing = RecordingClient()
                with patch("app.agent.tracing.dispatch_tool", dispatch):
                    result = await execute_tool("test", arguments, 1, tracing, 1)
                self.assertEqual(result["error"], expected)
                record = tracing.records[0]
                self.assertEqual(record.updates[-1]["level"], "ERROR")
                self.assertTrue(record.ended)

    async def test_model_failure_marks_generation_and_propagates(self):
        tracing = RecordingClient()
        client = NS(chat=NS(completions=NS(
            create=AsyncMock(side_effect=RuntimeError("model failed"))
        )))
        with self.assertRaises(RuntimeError):
            await loops.agent_loop(client, "model", [], 3, "chat", langfuse_client=tracing)
        self.assertEqual(tracing.records[0].updates[-1]["level"], "ERROR")
        self.assertTrue(tracing.records[0].ended)

    async def test_stream_abort_closes_response_and_generation(self):
        tracing = RecordingClient()
        stream = Stream()
        client = NS(chat=NS(completions=NS(create=AsyncMock(return_value=stream))))
        events = loops.agent_loop_stream(
            client, "model", [], 3, "all_stream", langfuse_client=tracing
        )
        await anext(events)
        await anext(events)
        await events.aclose()
        self.assertTrue(stream.closed)
        self.assertTrue(tracing.records[0].ended)
        self.assertEqual(tracing.records[0].updates[-1]["metadata"]["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
