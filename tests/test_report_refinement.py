import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
import httpx
from openai import APIConnectionError

from app.main import app
from app.report_store import ReportStore
from app.routers import report
from eval import runner
from eval.assertions import evaluate


class ReportRefinementTests(TestCase):
    def test_model_connection_error_returns_readable_gateway_response(self):
        payload = json.loads(Path("eval/cases.json").read_text(encoding="utf-8"))[0]["input"]
        error = APIConnectionError(request=httpx.Request("POST", "https://example.test"))
        with patch.dict(app.state._state, {"model_name": "test", "llm_client": object(), "max_steps": 2,
                                           "langfuse": None}), \
             patch.object(report, "agent_loop", AsyncMock(side_effect=error)):
            response = TestClient(app, raise_server_exceptions=False).post("/report/generate", json=payload)
        self.assertEqual(response.status_code, 502)
        self.assertIn("无法连接模型服务", response.json()["detail"])

    def test_two_refinements_share_the_report_and_revalidate_each_version(self):
        payload = json.loads(Path("eval/cases.json").read_text(encoding="utf-8"))[0]["input"]
        payload["defect_result"][0]["min_confidence"] = 0.70
        evidence = {"chunk_id": "source-1", "text": "已核验条款", "document_id": "TEST-DOC",
                    "metadata": {"applicable_product": "carbon-steel-pressure-piping-spool", "manual_family": "HX-QIM-PIPE"},
                    "chapter_id": "2", "section_id": "2.1", "citation_eligible": True}

        def output(text, chunk="source-1"):
            return json.dumps({"draft": f"{text} [引用:{chunk}]",
                               "citations": [{"chunk_id": chunk, "quote": "已核验条款"}],
                               "defect_judgments": [{"judgment": "待复核"}] * len(payload["defect_result"])}, ensure_ascii=False)

        loop = AsyncMock(side_effect=[(output("原建议"), 1, [evidence]), (output("审慎建议"), 1, []),
                                     (output("补充依据", "invented"), 1, [])])
        with TemporaryDirectory() as directory:
            db = Path(directory) / "reports.db"
            ReportStore(db).init()
            settings = SimpleNamespace(SESSION_DB_PATH=db, REINSPECTION_CONFIDENCE_THRESHOLD=0.8)
            with patch.dict(app.state._state, {"settings": settings, "llm_client": object(), "max_steps": 2,
                                                "model_name": "test", "langfuse": None}), \
                 patch.object(report, "agent_loop", loop), \
                 patch.object(report, "load_citation_sources", return_value=[evidence]):
                client = TestClient(app)
                response = client.post("/report/generate", json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                first = response.json()
                sid = first["session_id"]
                self.assertEqual(first["version"], 1)
                self.assertEqual(first["citations"][0]["doc_id"], "TEST-DOC")
                second = client.post("/report/refine", json={"session_id": sid, "base_version": 1, "instruction": "建议更审慎"}).json()
                self.assertEqual(second["version"], 2)
                self.assertEqual(second["citations"], first["citations"])
                stale = client.post("/report/refine", json={"session_id": sid, "base_version": 1, "instruction": "旧版提交"})
                self.assertEqual(stale.status_code, 409)
                self.assertEqual(loop.await_count, 2)
                third = client.post("/report/refine", json={"session_id": sid, "base_version": 2, "instruction": "补充依据"}).json()
                self.assertEqual(third["version"], 3)
                self.assertEqual(third["citations"], [])
                self.assertIn("引用待复核", third["draft"])
                self.assertTrue(all(item["status"] == "needs_review" for item in (first, second, third)))
                sent = json.loads(loop.await_args.kwargs["messages"][0]["content"])
                self.assertIn("审慎建议", sent["previous_report"]["draft"])
                self.assertEqual(sent["detection"]["event_id"], payload["event_id"])
                self.assertEqual(client.get(f"/report/sessions/{sid}/versions/1").json(), first)
                self.assertEqual([item["version"] for item in client.get(f"/report/sessions/{sid}").json()["versions"]], [3, 2, 1])
                self.assertEqual(client.get("/report/sessions").json()[0]["latest_version"], 3)
                _, stored, model = ReportStore(db).latest(sid)
                self.assertFalse(ReportStore(db).append(stored, model))
                restore_url = f"/report/sessions/{sid}/restore"
                self.assertEqual(client.post(restore_url, json={
                    "source_version": 1, "expected_latest_version": 2,
                }).status_code, 409)
                restored_response = client.post(restore_url, json={
                    "source_version": 1, "expected_latest_version": 3,
                })
                self.assertEqual(restored_response.status_code, 200, restored_response.text)
                restored = restored_response.json()
                self.assertEqual(restored["version"], 4)
                self.assertEqual(restored["restored_from_version"], 1)
                self.assertIsNone(restored["trace_id"])
                for field in ("draft", "citations", "unverified_citations", "defect_judgments", "status"):
                    self.assertEqual(restored[field], first[field], field)
                self.assertEqual(client.get(f"/report/sessions/{sid}/versions/1").json(), first)
                self.assertEqual(client.get(f"/report/sessions/{sid}/versions/2").json(), second)
                history = client.get(f"/report/sessions/{sid}").json()
                self.assertEqual(history["latest_version"], 4)
                self.assertEqual(history["versions"][0]["restored_from_version"], 1)
                for source, latest, status in ((1, 3, 409), (4, 4, 409), (99, 4, 404)):
                    self.assertEqual(client.post(restore_url, json={
                        "source_version": source, "expected_latest_version": latest,
                    }).status_code, status)
                self.assertEqual(loop.await_count, 3)

    def test_refinement_evaluator_checks_all_versions_and_carries_session(self):
        case = runner.load_cases(Path("eval/report_refine_cases.jsonl"), ["refine-001"])[0]
        received = []

        def respond(request):
            body = json.loads(request.content)
            received.append(body)
            version = len(received)
            return httpx.Response(200, json={
                "session_id": "report-test", "version": version, "draft": f"第{version}版 W-21 1.4 建议人工复检",
                "status": "needs_review", "citations": [], "unverified_citations": ["bad-citation"] if version == 2 else [],
                "defect_judgments": [{"judgment": "待复核"}], "trace_id": "b" * 32,
            })

        with httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond)) as client:
            actual = runner.execute_case(client, case)
        self.assertTrue(actual["response_valid"])
        self.assertEqual([(body["session_id"], body["base_version"]) for body in received[1:]],
                         [("report-test", 1), ("report-test", 2)])
        checks = {item["name"]: item["result"] for item in evaluate(case, actual)["checks"]}
        self.assertEqual(checks["preserve_judgments"], "pass")
        self.assertEqual(checks["draft_changed"], "pass")
        self.assertEqual(checks["verified_only"], "fail")
