import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

import httpx

from app.agent.tools import dispatch_tool, get_tool_schema
from app.main import app
from app.routers import chat, report

from app.report_store import ReportStore
from app.schemas import DetectionResult, GenerateResponse, ReportModelOutput


class CanvasChatStoreTests(TestCase):
    def test_cancel_and_report_commit_have_single_durable_outcome(self):
        payload = json.loads(Path("eval/cases.json").read_text(encoding="utf-8"))[0]["input"]
        detection = DetectionResult.model_validate(payload)
        model = ReportModelOutput(draft="原始报告", citations=[], defect_judgments=[])
        first = GenerateResponse(session_id="report-1", version=1, event_id=detection.event_id,
                                 created_at=datetime.now(timezone.utc), draft=model.draft, citations=[],
                                 defect_judgments=[], status="draft")
        second = first.model_copy(update={"version": 2, "draft": "新版报告"})
        with TemporaryDirectory() as folder:
            db = ReportStore(Path(folder) / "app.db")
            db.init()
            db.create(detection, first, model)
            self.assertTrue(db.start_turn("cancel-first", "chat-1", "report-1", 1))
            db.cancel_turn("cancel-first")
            self.assertFalse(db.append(second, model, request_id="cancel-first"))
            self.assertEqual(db.history("report-1")["latest_version"], 1)
            self.assertTrue(db.start_turn("save-first", "chat-1", "report-1", 1))
            self.assertTrue(db.append(second, model, request_id="save-first"))
            outcome = db.cancel_turn("save-first")
            self.assertEqual(outcome["new_version"], 2)
            self.assertFalse(db.start_turn("save-first", "chat-1", "report-1", 1))
            self.assertEqual(db.history("report-1")["latest_version"], 2)


class CanvasChatApiTests(IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.db = ReportStore(Path(folder) / "app.db")
        self.db.init()
        data = json.loads(Path("eval/cases.json").read_text(encoding="utf-8"))[0]["input"]
        detection = DetectionResult.model_validate(data)
        raw = ReportModelOutput(draft="只应储存在版本表的原始正文", citations=[], defect_judgments=[])
        draft = GenerateResponse(session_id="report-1", version=1, event_id=detection.event_id,
                                 created_at=datetime.now(timezone.utc), draft=raw.draft, citations=[],
                                 defect_judgments=[], status="draft")
        self.db.create(detection, draft, raw)
        state = {"settings": SimpleNamespace(SESSION_DB_PATH=self.db.path, CHAT_HISTORY_MAX_TURNS=4,
                 CHAT_CONTEXT_TOKEN_BUDGET=20000, REINSPECTION_CONFIDENCE_THRESHOLD=0.8),
                 "llm_client": object(), "model_name": "test", "langfuse": None, "max_steps": 3}
        self.enterContext(patch.dict(app.state._state, state))
        self.enterContext(patch.object(chat, "prepare_session", AsyncMock(return_value="chat-1")))
        self.enterContext(patch.object(chat, "load_history", return_value=[]))
        self.save = self.enterContext(patch.object(chat, "save_messages"))

    def payload(self, digit, message, version=1):
        return {"request_id": digit * 32, "report_id": "report-1", "version_id": version,
                "messages": [{"role": "user", "content": message}]}

    async def test_version_bound_tool_and_report_text_excluded_from_chat_history(self):
        output = ReportModelOutput(draft="新版正文仅保存在报告表", citations=[], defect_judgments=[])
        self.enterContext(patch.object(report, "agent_loop", AsyncMock(return_value=(output.model_dump_json(), 1, []))))

        async def agent(messages, output_messages, **_):
            can_edit = any(tool["function"]["name"] == "update_report" for tool in get_tool_schema())
            user = messages[-1]["content"]
            self.assertIn("只应储存在版本表的原始正文", messages[-2]["content"])
            if user == "现在修改":
                self.assertTrue(can_edit)
                result = await dispatch_tool("update_report", {"instruction": "调整建议"})
                self.assertEqual(result["version_id"], 2)
            elif user == "修改旧版":
                self.assertFalse(can_edit)
                self.assertFalse((await dispatch_tool("update_report", {"instruction": "越权修改"}))["success"])
            output_messages.append({"role": "assistant", "content": "只应储存在版本表的原始正文"})
            return "结果", 1, []

        agent_mock = self.enterContext(patch.object(chat, "agent_loop", AsyncMock(side_effect=agent)))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            question = await client.post("/chat", json=self.payload("1", "是否需要修改？"))
            self.assertIsNone(question.json()["report_updated"])
            self.assertEqual(self.db.history("report-1")["latest_version"], 1)
            edit = self.payload("2", "现在修改")
            first = await client.post("/chat", json=edit)
            retry = await client.post("/chat", json=edit)
            self.assertEqual(first.json()["report_updated"], retry.json()["report_updated"])
            self.assertEqual(agent_mock.await_count, 2)
            old = await client.post("/chat", json=self.payload("3", "修改旧版"))
            self.assertIsNone(old.json()["report_updated"])
        for args in self.save.call_args_list:
            self.assertNotIn("只应储存在版本表的原始正文", str(args))
        self.assertEqual(self.db.history("report-1")["latest_version"], 2)

    async def test_cancel_endpoint_stops_running_stream_before_commit(self):
        entered, stopped = asyncio.Event(), asyncio.Event()

        async def stream(**kwargs):
            entered.set()
            try:
                await asyncio.Future()
                yield {}  # async generator signature
            finally:
                stopped.set()

        self.enterContext(patch.object(chat, "agent_loop_stream", stream))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            pending = asyncio.create_task(client.post("/chat/stream?strategy=A", json=self.payload("4", "现在修改")))
            await asyncio.wait_for(entered.wait(), timeout=3)
            response = await client.post(f"/chat/turns/{'4' * 32}/cancel")
            self.assertEqual(response.json(), {"status": "cancelled", "report_updated": None})
            await asyncio.wait_for(stopped.wait(), timeout=3)
            stream_response = await asyncio.wait_for(pending, timeout=3)
            self.assertIn('"status": "cancelled"', stream_response.text)
        self.assertEqual(self.db.history("report-1")["latest_version"], 1)
        self.save.assert_not_called()
