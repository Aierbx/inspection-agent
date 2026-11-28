"""Run regression cases through HTTP, or re-evaluate a saved JSON report."""

import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
from time import perf_counter, sleep
import uuid
import copy

import httpx

from eval.assertions import evaluate, validate_case

ROOT = Path(__file__).resolve().parents[1]
ENDPOINTS = {"report": "/report/generate", "refine": "/report/refine", "canvas": "/chat", "chat": "/chat", "stream": "/chat/stream"}


def load_cases(path: Path, selected: list | None = None) -> list:
    """Load JSON/JSONL and validate the whole selected dataset before requests."""
    text = path.read_text(encoding="utf-8-sig")
    cases = ([json.loads(line) for line in text.splitlines() if line.strip()]
             if path.suffix == ".jsonl" else json.loads(text))
    if not isinstance(cases, list) or not cases:
        raise ValueError("Dataset must be a nonempty list")
    ids = []
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("case_id"), str) or not case["case_id"]:
            raise ValueError("Every case needs a nonempty case_id")
        ids.append(case["case_id"])
        kind = case.get("case_type", "report")
        if case.get('generation_strategy') is not None and (kind != 'report' or case['generation_strategy'] not in {'single','multi'}):
            raise ValueError('generation_strategy must be single/multi on a report case')
        if kind not in ENDPOINTS or case.get("endpoint", ENDPOINTS[kind]) != ENDPOINTS[kind]:
            raise ValueError(f"Invalid endpoint/case_type: {case['case_id']}")
        if not isinstance(case.get("input"), dict):
            raise ValueError("Every case needs an input object")
        if kind != "report" and case["input"].get("session_id") is not None:
            raise ValueError("Regression cases must start a fresh session (omit session_id)")
        if kind == "refine":
            instructions = case["input"].get("instructions")
            if (not isinstance(case["input"].get("detection"), dict) or not isinstance(instructions, list)
                    or not instructions or any(not isinstance(text, str) or not text.strip() for text in instructions)):
                raise ValueError("Refine cases require detection and a nonempty list of instructions")
        if kind == "canvas":
            turns = case["input"].get("turns")
            if (not isinstance(case["input"].get("detection"), dict) or not isinstance(turns, list) or not turns
                    or any(not isinstance(item, dict) or not isinstance(item.get("message"), str)
                           or not item["message"].strip() or type(item.get("updates")) is not bool
                           or ("version_id" in item and (type(item["version_id"]) is not int or item["version_id"] < 1))
                           for item in turns)):
                raise ValueError("Canvas cases require detection and turns with message and updates")
        if "params" in case and (kind != "stream" or not isinstance(case["params"], dict)
                                 or set(case["params"]) - {"strategy"}
                                 or case["params"].get("strategy", "B") not in {"A", "B"}):
            raise ValueError("Only stream params.strategy=A/B is supported")
        validate_case(case)
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate case_id")
    if selected and set(selected) - set(ids):
        raise ValueError(f"Unknown case IDs: {sorted(set(selected) - set(ids))}")
    return [case for case in cases if not selected or case["case_id"] in selected]


def read_session_sources(path: Path, session_id: str) -> list:
    """Read only this fresh session's recorded tool outputs; never create a DB."""
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute(
            "SELECT content_json FROM messages WHERE session_id=? AND role='tool' ORDER BY id",
            (session_id,),
        ).fetchall()
        count = connection.execute("SELECT COUNT(*) FROM messages WHERE session_id=?", (session_id,)).fetchone()[0]
    if not count:
        raise ValueError("Session not recorded in the selected database")
    sources = []
    for (content,) in rows:
        message = json.loads(content)
        output = json.loads(message["content"])
        if output.get("success") and isinstance(output.get("top_k_chunks"), list):
            sources.extend(output["top_k_chunks"])
    return sources


def execute_case(client: httpx.Client, case: dict, session_db: Path | None = None) -> dict:
    """Call the real API and normalize transport-specific output for checks."""
    case = copy.deepcopy(case)
    if context := case.get("report_context"):
        if session_db is None:
            raise ValueError("Report snapshot replay requires the session database")
        from app.report_store import ReportStore
        from app.schemas import DetectionResult, GenerateResponse, ReportModelOutput
        store = ReportStore(session_db)
        sid = str(uuid.uuid4())
        detection = DetectionResult.model_validate(context["detection"])
        for value in context["versions"]:
            report = GenerateResponse.model_validate({**value, "session_id": sid})
            model = ReportModelOutput(draft=report.draft, citations=report.citations, defect_judgments=report.defect_judgments)
            if report.version == 1:
                store.create(detection, report, model)
            elif not store.append(report, model):
                raise ValueError("Cannot reconstruct report versions")
        case["input"]["report_id"] = sid
    kind = case.get("case_type", "report")
    endpoint = ENDPOINTS[kind]
    started = perf_counter()
    actual = {"endpoint": endpoint, "text": "", "metrics": {}, "response_valid": False}
    if kind == "refine":
        actual.update(execute_refinement(client, case["input"]))
        actual["duration_ms"] = round((perf_counter() - started) * 1000, 2)
        return actual
    if kind == "canvas":
        actual.update(execute_canvas(client, case["input"]))
        actual["duration_ms"] = round((perf_counter() - started) * 1000, 2)
        return actual
    if kind == "stream":
        parts, events = [], []
        actual["stream_done"] = False
        with client.stream("POST", endpoint, json=case["input"], params=case.get("params", {})) as response:
            actual["http_status"] = response.status_code
            if response.status_code >= 400:
                actual["text"] = response.read().decode("utf-8", errors="replace")
            else:
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    raise ValueError("Expected text/event-stream response")
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        continue
                    event = json.loads(data)
                    events.append(event)
                    if event.get("type") == "step":
                        parts = []  # all_stream also emits intermediate model rounds.
                    elif event.get("type") == "session":
                        actual["session_id"] = event.get("session_id")
                        actual["trace_id"] = event.get("trace_id")
                    elif event.get("type") == "delta":
                        parts.append(event["text"])
                    elif event.get("type") == "done":
                        actual.update(stream_done=True, steps=event.get("steps"),
                                      retrieved_sources=event.get("citations"), metrics=event.get("metrics", {}))
                    elif event.get("type") == "error":
                        actual["stream_error"] = event.get("message", "SSE error")
                actual["text"] = "".join(parts)
                actual["response_valid"] = bool(actual["text"].strip()) and type(actual.get("steps")) is int
        actual["events"] = events
    else:
        if kind == 'report' and case.get('generation_strategy'):
            response = client.post('/report/jobs',json={'detection':case['input'],'strategy':case['generation_strategy']})
            response.raise_for_status()
            job = response.json()
            job_id = job['id']
            try:
                from app.config import Settings
                budgets=Settings()
                deadline = perf_counter()+budgets.REPORT_JOB_TIMEOUT_SECONDS+budgets.REPORT_JOB_QUEUE_TIMEOUT_SECONDS+15
                while job['status'] in {'queued','running'}:
                    if perf_counter() >= deadline:
                        raise ValueError('report job deadline exceeded')
                    sleep(1)
                    poll = client.get('/report/jobs/'+job_id)
                    poll.raise_for_status()
                    job = poll.json()
                if job['status'] != 'complete':
                    raise ValueError(job.get('error') or job.get('message') or job['status'])
                response = httpx.Response(200,json=job['result'])
            except BaseException:
                client.post('/report/jobs/'+job_id+'/cancel')
                raise
        else:
            response = client.post(endpoint, json=case["input"])
        actual["http_status"] = response.status_code
        try:
            body = response.json()
        except ValueError:
            body = None
            actual["response_error"] = "Response is not JSON"
        actual["body"] = body
        if isinstance(body,dict) and body.get('engineering_metrics'):
            actual['metrics'] = body['engineering_metrics']
        if isinstance(body, dict) and response.status_code < 400:
            actual["trace_id"] = body.get("trace_id")
            field = "reply" if kind == "chat" else "draft"
            actual["text"] = body.get(field) if isinstance(body.get(field), str) else ""
            actual["response_valid"] = bool(actual["text"].strip())
            if kind == "chat":
                actual.update(session_id=body.get("session_id"), steps=body.get("steps"))
                actual["response_valid"] &= type(body.get("steps")) is int and isinstance(body.get("session_id"), str)
            else:
                citations = body.get("citations")
                valid_citations = isinstance(citations, list) and all(
                    isinstance(c, dict) and all(isinstance(c.get(k), str) and c[k]
                                               for k in ("chunk_id", "quote", "doc_id", "section"))
                    for c in citations)
                actual.update(status=body.get("status"), citations=citations if valid_citations else None)
                actual["response_valid"] &= valid_citations and body.get("status") in {"draft", "needs_review"}
        else:
            actual["text"] = response.text
    actual["duration_ms"] = round((perf_counter() - started) * 1000, 2)
    if session_db and kind == "chat" and actual.get("session_id"):
        try:
            actual["retrieved_sources"] = read_session_sources(session_db, actual["session_id"])
        except (sqlite3.Error, ValueError, KeyError) as exc:
            actual["evidence_error"] = str(exc)
    return actual


def execute_refinement(client: httpx.Client, data: dict) -> dict:
    versions = []
    session_id = None
    for version, instruction in enumerate([None, *data["instructions"]], start=1):
        if instruction is None:
            response = client.post(ENDPOINTS["report"], json=data["detection"])
        else:
            response = client.post(ENDPOINTS["refine"], json={
                "session_id": session_id, "base_version": version - 1, "instruction": instruction,
            })
        actual = {"http_status": response.status_code, "versions": versions, "response_valid": False, "text": response.text}
        try:
            body = response.json()
        except ValueError:
            return {**actual, "response_error": "Refine response is not JSON"}
        if response.is_error:
            return actual
        if session_id is None and isinstance(body, dict):
            session_id = body.get("session_id")
        if (not isinstance(body, dict) or not isinstance(session_id, str) or not session_id
                or body.get("session_id") != session_id or body.get("version") != version
                or not isinstance(body.get("draft"), str) or not body["draft"].strip()
                or body.get("status") not in {"draft", "needs_review"}
                or not all(isinstance(body.get(field), list) for field in (
                    "citations", "unverified_citations", "defect_judgments"))):
            return {**actual, "response_error": f"Invalid report or version at v{version}"}
        versions.append(body)
    return {**actual, "response_valid": True, "text": body["draft"], "status": body["status"],
            "citations": body["citations"], "trace_id": body.get("trace_id"), "session_id": session_id}


def execute_canvas(client, data):
    response = client.post(ENDPOINTS["report"], json=data["detection"])
    if not response.is_success:
        return {"http_status": response.status_code, "response_valid": False, "text": response.text}
    first = response.json()
    report_id = first["session_id"]
    versions, turns = [first], []
    session_id = None
    for spec in data["turns"]:
        latest = versions[-1]["version"]
        response = client.post(ENDPOINTS["chat"], json={
            "session_id": session_id, "report_id": report_id, "version_id": spec.get("version_id", latest),
            "request_id": uuid.uuid4().hex, "messages": [{"role": "user", "content": spec["message"]}],
        })
        if not response.is_success:
            return {"http_status": response.status_code, "response_valid": False, "text": response.text,
                    "versions": versions, "canvas_turns": turns}
        result = response.json()
        session_id = result["session_id"]
        history = client.get(f"/report/sessions/{report_id}")
        history.raise_for_status()
        after = history.json()["latest_version"]
        update = result.get("report_updated")
        passed = after == latest + int(spec["updates"]) and (
            update is None if not spec["updates"] else
            bool(update and update.get("report_id") == report_id and update.get("version_id") == after)
        )
        turns.append({"message": spec["message"], "passed": passed, "trace_id": result.get("trace_id"),
                      "expected_update": spec["updates"], "before": latest, "after": after, "reply": result.get("reply")})
        if after != latest:
            draft = client.get(f"/report/sessions/{report_id}/versions/{after}")
            draft.raise_for_status()
            versions.append(draft.json())
    return {"http_status": 200, "response_valid": isinstance(result.get("reply"), str) and bool(session_id),
            "text": result.get("reply", ""), "trace_id": result.get("trace_id"), "status": versions[-1]["status"],
            "versions": versions, "canvas_turns": turns}


def run_cases(cases: list, client=None, session_db=None, replay=None, reviews=None, on_progress=None) -> dict:
    """Isolate case failures so one timeout does not abort the remaining batch."""
    results = []
    for case in cases:
        started = perf_counter()
        row = {"case_id": case["case_id"], "title": case.get("title", case["case_id"]),
               "input": case["input"], "expect": case.get("expect", {}), "note": case.get("note", "")}
        try:
            if replay is not None:
                if case["case_id"] not in replay:
                    raise ValueError("No saved result for this case")
                saved = replay[case["case_id"]]
                if saved.get("input") != case["input"]:
                    raise ValueError("Saved input differs from current dataset")
                actual = saved["actual"]
            else:
                actual = execute_case(client, case, session_db)
            row["actual"] = actual
            row.update(evaluate(case, actual, reviews))
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            row.update(result="error", checks=[], error=f"{type(exc).__name__}: {exc}")
        row["evaluation_ms"] = round((perf_counter() - started) * 1000, 2)
        results.append(row)
        if on_progress is not None:
            on_progress(len(results), row)
    counts = Counter(row["result"] for row in results)
    tokens = [r.get("actual", {}).get("metrics", {}).get("total_tokens") for r in results]
    return {"created_at": datetime.now(timezone.utc).isoformat(), "mode": "replay" if replay is not None else "live",
            "summary": {"total": len(results), **{k: counts[k] for k in ("pass", "fail", "error")},
                        "pass_rate": counts["pass"] / len(results) if results else 0,
                        "known_total_tokens": sum(t for t in tokens if isinstance(t, int)),
                        "token_coverage": sum(isinstance(t, int) for t in tokens),
                        "total_duration_ms": round(sum(r.get("actual", {}).get("duration_ms", 0) for r in results), 2)},
            "results": results}


def write_reports(report: dict, output_dir: Path) -> tuple[Path, Path]:
    """Save complete machine-readable evidence and a readable review report."""
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = datetime.now(timezone.utc).strftime("eval-%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]
    json_path, md_path = output_dir / (stem + ".json"), output_dir / (stem + ".md")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["# Evaluation report", "", f"Mode: {report['mode']} | UTC: {report['created_at']}",
             "", "```json", json.dumps(report["summary"], ensure_ascii=False, indent=2), "```", "",
             "Pass means automatic assertions and submitted human decisions passed; unsubmitted semantic criteria are reference only.", ""]
    for row in report["results"]:
        lines += [f"## {row['case_id']}: {row['result']}", "", row.get("title", ""), ""]
        if row.get("error"):
            lines += [row["error"], ""]
        for check in row["checks"]:
            lines += [f"- {check['name']}: {check['result']} — {check['detail']}"]
            if check.get("reason"):
                lines += [f"  Review: {check['reason']}"]
        lines += ["", "Input:", "", "~~~json", json.dumps(row["input"], ensure_ascii=False, indent=2), "~~~",
                  "", "Actual answer:", "", "~~~text", row.get("actual", {}).get("text", ""), "~~~", "",
                  f"Answer SHA256: {row.get('answer_sha256', 'unavailable')}", ""]
        if row.get("actual", {}).get("evidence_error"):
            lines += ["Evidence error: " + row["actual"]["evidence_error"], ""]
        if row.get("actual", {}).get("trace_url"):
            lines += ["[Langfuse trace](" + row["actual"]["trace_url"] + ")", ""]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


def report_metadata(cases, dataset: Path) -> dict:
    try:
        commit = subprocess.run(["rtk", "git", "rev-parse", "HEAD"], cwd=ROOT,
                                capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = None
    return {"git_commit": commit, "dataset": str(dataset.resolve()),
            "dataset_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest(),
            "cases_snapshot": cases,
            "code_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                            for path in (Path(__file__), Path(__file__).with_name("assertions.py"),
                                         ROOT / "app/prompts.py", ROOT / 'app/report_agents.py', ROOT / 'app/report_quality.py')
                            if path.is_file()}}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=ROOT / "eval/cases.json")
    parser.add_argument("--case", action="append", help="Case ID; repeat to select multiple cases")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "eval/reports")
    parser.add_argument("--session-db", type=Path, help="Optional read-only server SQLite DB for chat retrieval evidence")
    parser.add_argument("--replay", type=Path, help="Re-evaluate saved report without making HTTP/model requests")
    parser.add_argument("--reviews", type=Path, help="Manual decisions bound to case ID, answer hash and criterion index")
    args = parser.parse_args(argv)
    try:
        cases = load_cases(args.cases, args.case)
        reviews = json.loads(args.reviews.read_text(encoding="utf-8")) if args.reviews else []
        if not isinstance(reviews, list):
            raise ValueError("Reviews must be a JSON list")
        replay = None
        if args.replay:
            saved = json.loads(args.replay.read_text(encoding="utf-8"))
            rows = saved["results"]
            replay = {r["case_id"]: r for r in rows}
            if len(replay) != len(rows):
                raise ValueError("Duplicate case IDs in replay report")
        if args.timeout <= 0:
            raise ValueError("timeout must be positive")
        with httpx.Client(base_url=args.base_url, timeout=args.timeout, trust_env=False) as client:
            report = run_cases(cases, client, args.session_db, replay, reviews)
        report["metadata"] = {**report_metadata(cases, args.cases),
                              "base_url": args.base_url, "timeout_seconds": args.timeout,
                              "session_db": str(args.session_db) if args.session_db else None,
                              "replay": str(args.replay) if args.replay else None,
                              "reviews": reviews}
        paths = write_reports(report, args.output_dir)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report["summary"], ensure_ascii=False))
    for path in paths:
        print(path)
    summary = report["summary"]
    return 1 if summary["fail"] or summary["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
