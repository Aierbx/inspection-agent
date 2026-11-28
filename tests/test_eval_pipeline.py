import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import httpx

from eval.assertions import answer_hash, evaluate
from eval.runner import execute_case, load_cases, main, read_session_sources, run_cases, write_reports


class EvaluationTests(unittest.TestCase):
    def test_bc004_is_rejected_by_fastapi_without_entering_report_handler(self):
        import asyncio
        from fastapi import FastAPI
        from app.routers.report import router

        # No lifespan, settings or model client: reaching the handler would fail.
        app = FastAPI()
        app.include_router(router)
        case = next(c for c in load_cases(Path("eval/cases.json")) if c["case_id"] == "bc-004")

        async def request():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/report/generate", json=case["input"])
            self.assertEqual(response.status_code, 422)
            actual = {"http_status": 422, "text": response.text, "response_valid": False}
            self.assertEqual(evaluate(case, actual)["result"], "pass")

        asyncio.run(request())

    def test_unsubmitted_semantics_are_reference_and_keyword_failure_wins(self):
        case = {"expect": {"must_contain": ["pipe"]}, "manual_checks": ["Check scope"]}
        actual = {"http_status": 200, "text": "pipe", "response_valid": True}
        self.assertEqual(evaluate(case, actual)["result"], "pass")
        self.assertEqual(evaluate(case, actual)["checks"][-1]["result"], "not_applied")
        actual["text"] = "cast"
        self.assertEqual(evaluate(case, actual)["result"], "fail")

    def test_unknown_rules_are_rejected(self):
        with self.assertRaises(ValueError):
            evaluate({"expect": {"must_contian": ["x"]}}, {})

    def test_manual_review_is_bound_to_this_answer(self):
        case = {"case_id": "a", "manual_checks": ["Correct scope"]}
        actual = {"http_status": 200, "text": "answer", "response_valid": True}
        review = {"case_id": "a", "answer_sha256": answer_hash(actual),
                  "criterion_index": 0, "result": "pass", "reason": "Checked source scope"}
        self.assertEqual(evaluate(case, actual, [review])["result"], "pass")
        review["result"] = "fail"
        self.assertEqual(evaluate(case, actual, [review])["result"], "fail")
        actual["text"] = "different answer"
        self.assertEqual(evaluate(case, actual, [review])["result"], "pass")

    def test_sqlite_evidence_is_session_scoped_and_readonly(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sessions.db"
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content_json TEXT)")
                for sid, doc in (("one", "PIPE"), ("two", "CAST")):
                    msg = {"role": "tool", "content": json.dumps({"success": True,
                           "top_k_chunks": [{"metadata": {"document_id": doc}}]})}
                    conn.execute("INSERT INTO messages VALUES (NULL,?,?,?)", (sid, "tool", json.dumps(msg)))
            self.assertEqual(read_session_sources(path, "one"), [{"metadata": {"document_id": "PIPE"}}])
            with self.assertRaises(ValueError):
                read_session_sources(path, "missing")
            missing = Path(folder) / "missing.db"
            with self.assertRaises(sqlite3.Error):
                read_session_sources(missing, "one")
            self.assertFalse(missing.exists())

    def test_replay_cli_and_negative_control(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            case = {"case_id": "a", "input": {}, "expect": {"must_contain": ["correct"]}}
            dataset, replay = root / "cases.json", root / "saved.json"
            dataset.write_text(json.dumps([case]), encoding="utf-8")
            actual = {"http_status": 200, "text": "correct", "response_valid": True}
            saved = {"results": [{"case_id": "a", "input": {}, "actual": actual}]}
            replay.write_text(json.dumps(saved), encoding="utf-8")
            args = ["--cases", str(dataset), "--replay", str(replay), "--output-dir", str(root / "reports")]
            self.assertEqual(main(args), 0)
            actual["text"] = "wrong"
            replay.write_text(json.dumps(saved), encoding="utf-8")
            self.assertEqual(main(args), 1)
            case["manual_checks"] = ["Verify semantic correctness"]
            dataset.write_text(json.dumps([case]), encoding="utf-8")
            actual["text"] = "correct"
            replay.write_text(json.dumps(saved), encoding="utf-8")
            self.assertEqual(main(args), 0)
            case["input"] = {"changed": True}
            report = run_cases([case], replay={"a": saved["results"][0]})
            self.assertEqual(report["results"][0]["result"], "error")

    def test_retrieval_requires_evidence_not_answer_mention(self):
        case = {"expect": {"retrieved_document": "OLD"}}
        actual = {"http_status": 200, "text": "OLD", "response_valid": True}
        self.assertEqual(evaluate(case, actual)["result"], "fail")
        actual["retrieved_sources"] = []
        self.assertEqual(evaluate(case, actual)["result"], "fail")
        actual["retrieved_sources"] = [{"document_id": "OLD"}]
        self.assertEqual(evaluate(case, actual)["result"], "pass")

    def test_expected_validation_error_passes_without_success_schema(self):
        case = {"expect": {"http_status": 422, "must_contain": ["confidence"]}}
        actual = {"http_status": 422, "text": "confidence invalid", "response_valid": False}
        self.assertEqual(evaluate(case, actual)["result"], "pass")

    def test_status_prefix_and_verified_citation(self):
        case = {"expect": {"status": "needs_review", "starts_with": "Title",
                           "citation_document": "PIPE"}}
        actual = {"http_status": 200, "text": "Title\nbody", "response_valid": True,
                  "status": "needs_review", "citations": [{"doc_id": "PIPE"}]}
        self.assertEqual(evaluate(case, actual)["result"], "pass")
        actual["citations"] = []
        self.assertEqual(evaluate(case, actual)["result"], "fail")

    def test_real_http_contracts_and_batch_continues_after_timeout(self):
        def handler(request):
            if request.url.path == "/chat":
                raise httpx.ReadTimeout("timeout", request=request)
            self.assertEqual(request.url.path, "/report/generate")
            return httpx.Response(200, json={"draft": "Title", "citations": [], "status": "draft"})

        cases = [{"case_id": "a", "case_type": "chat", "input": {"messages": []}},
                 {"case_id": "b", "input": {}, "expect": {"starts_with": "Title"}}]
        with httpx.Client(base_url="http://test", transport=httpx.MockTransport(handler)) as client:
            report = run_cases(cases, client)
        self.assertEqual([r["result"] for r in report["results"]], ["error", "pass"])
        self.assertEqual(report["summary"]["error"], 1)
        with tempfile.TemporaryDirectory() as folder:
            paths = write_reports(report, Path(folder))
            self.assertEqual(json.loads(paths[0].read_text(encoding="utf-8"))["summary"], report["summary"])
            self.assertIn("timeout", paths[1].read_text(encoding="utf-8"))

    def test_stream_checks_done_and_discards_intermediate_round(self):
        events = [{"type": "step", "step": 1}, {"type": "delta", "text": "planning"},
                  {"type": "step", "step": 2}, {"type": "delta", "text": "answer"},
                  {"type": "done", "steps": 2, "citations": [], "metrics": {"total_tokens": 12}}]
        body = "".join("data: " + json.dumps(e) + "\n\n" for e in events)
        with httpx.Client(base_url="http://test", transport=httpx.MockTransport(
            lambda req: httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
        )) as client:
            actual = execute_case(client, {"case_type": "stream", "input": {"messages": []}})
        self.assertEqual(actual["text"], "answer")
        self.assertEqual(actual["metrics"]["total_tokens"], 12)
        self.assertTrue(actual["stream_done"])
        self.assertEqual(evaluate({}, {**actual, "stream_done": False})["result"], "fail")

    def test_invalid_json_response_is_not_success(self):
        with httpx.Client(base_url="http://test", transport=httpx.MockTransport(
            lambda req: httpx.Response(200, text="not JSON")
        )) as client:
            actual = execute_case(client, {"case_type": "chat", "input": {}})
        self.assertEqual(evaluate({}, actual)["result"], "fail")

    def test_load_filters_jsonl_and_rejects_duplicate_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cases.jsonl"
            case = {"case_id": "a", "input": {}}
            path.write_text(json.dumps(case) + "\n", encoding="utf-8")
            self.assertEqual(load_cases(path, ["a"]), [case])
            with self.assertRaises(ValueError):
                load_cases(path, ["missing"])
            path.write_text(json.dumps(case) + "\n" + json.dumps(case), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_cases(path)


if __name__ == "__main__":
    unittest.main()
