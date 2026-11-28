import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.report_store import ReportStore


class WorkbenchTests(TestCase):
    def test_evaluation_controls_are_on_the_current_workbench(self):
        page = TestClient(app).get("/").text
        self.assertNotIn("classic.html", page)
        for control in ("studio-eval-replay", "studio-eval-retry", "studio-eval-baseline",
                        "studio-eval-cases", "studio-trace-session", "studio-trace-from"):
            self.assertIn(f'id="{control}"', page)

    def test_trace_overview_serves_two_charts(self):
        page = TestClient(app).get("/").text
        self.assertIn('<canvas id="lfTrendChart" role="img"', page)
        self.assertIn('<canvas id="lfScenarioChart" role="img"', page)

    def test_home_serves_workbench_and_observability_config_omits_credentials(self):
        settings = SimpleNamespace(LANGFUSE_BASE_URL="http://localhost:3000", LANGFUSE_PROJECT_ID="demo",
                                   LANGFUSE_PUBLIC_KEY="public", LANGFUSE_SECRET_KEY="private")
        with patch.object(app.state, "settings", settings, create=True), \
             patch.object(app.state, "langfuse", object(), create=True):
            client = TestClient(app)
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("质检工作台", home.text)
            for control in ("chat-report-pane", "report-modal", "view-upstream", "lf-drawer"):
                self.assertIn(f'id="{control}"', home.text)
            self.assertEqual(client.get("/workbench/config").json(), {
                "langfuse_enabled": True,
                "langfuse_url": "http://localhost:3000",
                "langfuse_project_id": "demo",
            })
            definition = client.get("/workbench/agent-definition").json()
            self.assertEqual(definition["update_report"]["function"]["name"], "update_report")
            self.assertIn("update_report", definition["system_prompt"])

    def test_report_generation_returns_the_trace_id(self):
        payload = json.loads(Path("eval/cases.json").read_text(encoding="utf-8"))[0]["input"]
        observation = SimpleNamespace(trace_id="a" * 32, update=lambda **kwargs: None)
        from contextlib import nullcontext
        langfuse = SimpleNamespace(start_as_current_observation=lambda **kwargs: nullcontext(observation))
        model_output = json.dumps({"draft": "example", "citations": [], "defect_judgments": []})
        with TemporaryDirectory() as directory:
            settings = SimpleNamespace(REINSPECTION_CONFIDENCE_THRESHOLD=0.8, SESSION_DB_PATH=Path(directory) / "reports.db")
            ReportStore(settings.SESSION_DB_PATH).init()
            with patch.object(app.state, "settings", settings, create=True), \
                 patch.object(app.state, "langfuse", langfuse, create=True), \
                 patch.object(app.state, "llm_client", object(), create=True), \
                 patch.object(app.state, "max_steps", 2, create=True), \
                 patch.object(app.state, "model_name", "test", create=True), \
                 patch("app.routers.report.agent_loop", AsyncMock(return_value=(model_output, 1, []))) as loop:
                response = TestClient(app).post("/report/generate", json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["trace_id"], observation.trace_id)
        self.assertIs(loop.await_args.kwargs["langfuse_client"], langfuse)
