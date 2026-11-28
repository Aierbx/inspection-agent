from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app


class EvaluationWorkbenchTests(TestCase):
    def test_historical_pending_reviews_follow_assertions_without_mutating_report(self):
        import json
        from app.routers.evaluation import read_agent_run
        with TemporaryDirectory() as directory:
            path = Path(directory) / "eval-old.json"
            original = {"summary": {"total": 1, "pass": 0, "pending_review": 1}, "results": [
                {"case_id": "a", "result": "pending_review", "checks": [
                    {"name": "http_status", "result": "pass"},
                    {"name": "semantic_review", "result": "pending_review", "detail": "Check scope"}]}]}
            path.write_text(json.dumps(original), encoding="utf-8")
            current = read_agent_run(path)
            self.assertEqual(current["results"][0]["result"], "pass")
            self.assertEqual(current["summary"]["pass_rate"], 1)
            self.assertNotIn("pending_review", current["summary"])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), original)

    def test_evaluation_lists_existing_reports_and_serves_selected_detail(self):
        client = TestClient(app)
        response = client.get("/workbench/evaluation/runs")
        self.assertEqual(response.status_code, 200)
        run = next(item for item in response.json() if item["kind"] == "agent" and item["id"].startswith("eval-"))
        detail = client.get(f"/workbench/evaluation/runs/{run['id']}").json()
        self.assertIn("results", detail)
        self.assertEqual(client.get("/workbench/evaluation/cases").status_code, 200)

    def test_replay_uses_existing_evaluator_without_calling_a_model(self):
        from app.routers import evaluation

        with TemporaryDirectory() as directory, patch.object(evaluation, "OUTPUT_DIR", Path(directory)), \
             patch("eval.runner.execute_case", side_effect=AssertionError("Replay must not call an endpoint")):
            client = TestClient(app)
            response = client.post("/workbench/evaluation/jobs", json={
                "mode": "replay", "source_id": "langfuse-badcases-2026-11-21", "case_ids": ["bc-007"],
                "run_name": "统计口径复测", "change_notes": "调整不良率说明",
            })
            self.assertEqual(response.status_code, 202, response.text)
            job = client.get(f"/workbench/evaluation/jobs/{response.json()['id']}").json()
            self.assertEqual(job["status"], "complete", job)
            result = client.get(f"/workbench/evaluation/runs/{job['run_id']}").json()
            self.assertEqual([row["case_id"] for row in result["results"]], ["bc-007"])
            self.assertEqual(result["metadata"]["run_name"], "统计口径复测")
            listed = next(row for row in client.get("/workbench/evaluation/runs").json() if row["id"] == job["run_id"])
            self.assertEqual(listed["metadata"]["change_notes"], "调整不良率说明")
            self.assertEqual(listed["metadata"]["case_ids"], ["bc-007"])

    def test_trace_details_are_available_in_workbench(self):
        from app.routers import observability

        trace_id = "a" * 32
        fake = SimpleNamespace(detail=lambda _: {"trace_id": trace_id, "observations": [], "scores": []})
        with patch.object(observability, "read_langfuse", return_value=fake):
            response = TestClient(app).get(f"/workbench/observability/traces/{trace_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["trace_id"], trace_id)

    def test_manual_review_checks_answer_hash_and_preserves_original_run(self):
        from app.routers import evaluation
        from eval.assertions import answer_hash

        source_id = "langfuse-badcases-2026-11-21"
        client = TestClient(app)
        source = client.get(f"/workbench/evaluation/runs/{source_id}").json()
        row = next(item for item in source["results"] if item["case_id"] == "bc-007")
        path = f"/workbench/evaluation/runs/{source_id}/reviews"
        review = {"case_id": "bc-007", "criterion_index": 0, "answer_sha256": "0" * 64,
                  "result": "fail", "reason": "Test decision for saved evidence"}
        self.assertEqual(client.post(path, json=review).status_code, 409)
        review["answer_sha256"] = answer_hash(row["actual"])
        with TemporaryDirectory() as directory, patch.object(evaluation, "OUTPUT_DIR", Path(directory)):
            response = client.post(path, json=review)
            self.assertEqual(response.status_code, 201, response.text)
            derived = client.get(f"/workbench/evaluation/runs/{response.json()['run_id']}").json()
            saved = derived["metadata"]["reviews"]
            self.assertEqual(len(saved), 1)
            self.assertEqual({key: saved[0][key] for key in review}, review)
            self.assertEqual(saved[0]['provenance_version'], 1)
            self.assertEqual(saved[0]['review_type'], 'human')
        self.assertEqual(client.get(f"/workbench/evaluation/runs/{source_id}").json(), source)
