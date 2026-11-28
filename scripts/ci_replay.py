"""Offline controls: nine recorded good answers pass; three bad answers fail."""
import json
import hashlib
from pathlib import Path

from eval.runner import load_cases, run_cases, write_reports
from eval.assertions import answer_hash


def positive_replay():
    fixture = json.loads(Path("eval/fixtures/friday-green.json").read_text(encoding="utf-8"))
    saved = {row["case_id"]: row for row in fixture["results"]}
    expected = {f"bc-{number:03}" for number in range(1, 10)}
    if set(saved) != expected or len(fixture["results"]) != 9:
        raise ValueError("Unexpected positive fixture coverage")
    reviews = fixture["metadata"]["reviews"]
    if not reviews:
        raise ValueError("Positive fixture must retain answer-bound reviews")
    cases = load_cases(Path("eval/cases.json"), sorted(expected))
    for case in cases:
        for index, _ in enumerate(case.get("manual_checks", [])):
            matches = [review for review in reviews if review["case_id"] == case["case_id"]
                       and review["criterion_index"] == index
                       and review["answer_sha256"] == answer_hash(saved[case["case_id"]]["actual"])]
            if len(matches) != 1 or matches[0]["result"] != "pass":
                raise ValueError("Missing or stale positive review for " + case["case_id"])
            review = matches[0]
            if hashlib.sha256(review["review_prompt"].encode("utf-8")).hexdigest() != review["review_prompt_sha256"]:
                raise ValueError("Review rubric hash mismatch")
    return run_cases(cases, replay=saved, reviews=reviews)


def main():
    positive = positive_replay()
    write_reports(positive, Path("ci-artifacts/replay-positive"))
    if any(row["result"] != "pass" for row in positive["results"]):
        raise SystemExit("Positive replay control failed: " + str(positive["summary"]))
    fixture = json.loads(Path("eval/fixtures/langfuse-badcases-2026-11-21.json").read_text(encoding="utf-8"))
    saved = {row["case_id"]: row for row in fixture["results"]}
    expected = {"bc-007", "bc-008", "bc-009"}
    if set(saved) != expected:
        raise SystemExit("Unexpected historical fixture coverage")
    report = run_cases(load_cases(Path("eval/cases.json"), sorted(expected)), replay=saved)
    write_reports(report, Path("ci-artifacts/replay-negative"))
    outcomes = {row["case_id"]: row["result"] for row in report["results"]}
    if outcomes != dict.fromkeys(expected, "fail"):
        raise SystemExit("Negative replay control failed: " + str(outcomes))
    print("Offline replay: nine good answers pass; three known bad answers correctly rejected")


if __name__ == "__main__":
    main()
