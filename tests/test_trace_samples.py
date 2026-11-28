from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.main import app
from app.trace_samples import TraceSamples


class TraceSampleTests(TestCase):
    def test_manual_case_requires_valid_input_and_can_be_enabled(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "samples.db"
            with patch.dict(app.state._state, {"settings": SimpleNamespace(SESSION_DB_PATH=path)}):
                client = TestClient(app)
                body = {"title": "手动用例", "input": {"messages": [{"role": "user", "content": "复检是什么"}]},
                        "expect": {"must_contain": ["复检"]}, "state": "enabled"}
                response = client.post("/workbench/samples", json=body)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(len(client.get("/workbench/evaluation/cases?dataset=traces").json()), 1)
                body["input"]["messages"] = []
                self.assertEqual(client.post("/workbench/samples", json=body).status_code, 422)

    def test_report_context_is_rebuilt_in_a_new_report(self):
        import json
        import httpx
        from datetime import datetime, timezone
        from app.schemas import DetectionResult, GenerateResponse, ReportModelOutput
        from app.report_store import ReportStore
        from eval.runner import execute_case
        detection = json.loads(Path("eval/cases.json").read_text(encoding="utf-8"))[0]["input"]
        report = GenerateResponse(session_id="original", version=1, event_id=detection["event_id"],
            created_at=datetime.now(timezone.utc), draft="original body", citations=[], defect_judgments=[], status="draft")
        case = {"case_type": "chat", "input": {"messages": [{"role": "user", "content": "请修改标题"}],
            "report_id": "original", "version_id": 1}, "report_context": {
                "detection": detection, "versions": [report.model_dump(mode="json")]}}
        with TemporaryDirectory() as directory:
            db = Path(directory) / "reports.db"
            store = ReportStore(db)
            store.init()
            received = []
            def respond(request):
                payload = json.loads(request.content)
                received.append(payload)
                return httpx.Response(200, json={"reply": "完成", "steps": 1})
            with httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond)) as client:
                execute_case(client, case, db)
            self.assertNotEqual(received[0]["report_id"], "original")
            self.assertEqual(store.version(received[0]["report_id"], 1).draft, "original body")
            self.assertEqual(case["input"]["report_id"], "original")

    def test_save_is_idempotent_and_preserves_observed_answer(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "samples.db"
            store = TraceSamples(path)
            trace_id = "a" * 32
            execution = {"kind": "chat", "input": {"messages": [{"role": "user", "content": "问题"}]},
                         "actual": {"http_status": 200, "response_valid": True, "text": "原始错误回答"},
                         "source": "user", "missing": []}
            store.record(trace_id, execution)
            settings = SimpleNamespace(SESSION_DB_PATH=path)
            with patch.dict(app.state._state, {"settings": settings}):
                client = TestClient(app)
                body = {"title": "回归", "expect": {"must_not": ["错误"]}, "state": "enabled"}
                self.assertEqual(client.put("/workbench/samples/" + trace_id, json=body).status_code, 200)
                self.assertEqual(client.put("/workbench/samples/" + trace_id, json=body).status_code, 200)
                self.assertEqual(len(client.get("/workbench/samples").json()), 1)
                cases = client.get("/workbench/evaluation/cases?dataset=traces").json()
                self.assertEqual(len(cases), 1)
                from eval.assertions import evaluate
                self.assertEqual(evaluate(cases[0], execution["actual"])["result"], "fail")
                self.assertEqual(store.get(trace_id)["execution"]["actual"]["text"], "原始错误回答")
                body["state"] = "disabled"
                client.put("/workbench/samples/" + trace_id, json=body)
                self.assertEqual(client.get("/workbench/evaluation/cases?dataset=traces").json(), [])

    def test_incomplete_trace_cannot_be_enabled(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "samples.db"
            store = TraceSamples(path)
            store.record("b" * 32, {"kind": "chat", "input": {"messages": []}, "actual": {}, "missing": ["缺少正文"]})
            with patch.dict(app.state._state, {"settings": SimpleNamespace(SESSION_DB_PATH=path)}):
                response = TestClient(app).put("/workbench/samples/" + "b" * 32,
                    json={"title": "不完整", "expect": {"must_not": ["x"]}, "state": "enabled"})
                self.assertEqual(response.status_code, 422)
