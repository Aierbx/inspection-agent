"""Replay corpus acceptance: real green snapshots plus mutation rejection."""
import copy
import json
from pathlib import Path
import unittest

from eval.runner import load_cases, run_cases
from scripts.ci_replay import positive_replay


class ReplayCorpusTests(unittest.TestCase):
    def test_nine_actual_answers_pass_current_rules_with_bound_reviews(self):
        report = positive_replay()
        self.assertEqual(len(report["results"]), 9)
        self.assertTrue(all(row["result"] == "pass" for row in report["results"]))

    def test_removing_required_content_rejects_previously_green_answer(self):
        fixture = json.loads(Path("eval/fixtures/friday-green.json").read_text(encoding="utf-8"))
        case = next(case for case in load_cases(Path("eval/cases.json")) if case["case_id"] == "bc-001")
        saved = copy.deepcopy(next(row for row in fixture["results"] if row["case_id"] == "bc-001"))
        keyword = case["expect"]["must_contain"][0]
        self.assertIn(keyword, saved["actual"]["text"])
        saved["actual"]["text"] = saved["actual"]["text"].replace(keyword, "")
        report = run_cases([case], replay={"bc-001": saved}, reviews=fixture["metadata"]["reviews"])
        self.assertEqual(report["results"][0]["result"], "fail")
