import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
import httpx
from pydantic import BaseModel, Field

from app.config import BASE_DIR
from eval import retrieval, runner
from eval.assertions import answer_hash
from eval.review_provenance import version_review


router = APIRouter(prefix="/workbench/evaluation", tags=["workbench evaluation"])
logger = logging.getLogger(__name__)
EVAL_DIR = BASE_DIR / "eval"
OUTPUT_DIR = EVAL_DIR / "reports"
Dataset = Literal["default", "jsonl", "refine", "canvas", "traces", "report_compare"]
DATASETS = {"default": EVAL_DIR / "cases.json", "jsonl": EVAL_DIR / "cases.jsonl",
            "refine": EVAL_DIR / "report_refine_cases.jsonl", "canvas": EVAL_DIR / "canvas_chat_cases.jsonl",
            "report_compare": EVAL_DIR / "report_architecture_cases.jsonl"}
RETRIEVAL_CASES = EVAL_DIR / "retrieval_cases.jsonl"
REPLAY_FIXTURE = EVAL_DIR / "fixtures" / "langfuse-badcases-2026-11-21.json"
RUN_ID = re.compile(r"(?:eval|retrieval)-[a-zA-Z0-9-]+")


class JobInput(BaseModel):
    mode: Literal["live", "replay", "rerun_failed", "retrieval", "report_compare"]
    dataset: Dataset | None = None
    case_ids: list[str] = Field(default_factory=list, max_length=100)
    source_id: str | None = None
    run_name: str = Field(default="", max_length=120)
    change_notes: str = Field(default="", max_length=2000)
    quality_judge: bool = False


class ReviewInput(BaseModel):
    case_id: str
    criterion_index: int = Field(ge=0)
    answer_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    result: Literal["pass", "fail"]
    reason: str = Field(min_length=1, max_length=2000)
    review_type: Literal['human', 'agent_assisted'] = 'human'
    reviewer: str | None = Field(default=None, min_length=1, max_length=200)
    reviewer_model: str | None = Field(default=None, max_length=200)
    review_prompt: str | None = Field(default=None, max_length=100000)


def run_files():
    yield from OUTPUT_DIR.glob("eval-*.json")
    yield from OUTPUT_DIR.glob("retrieval-*.md")
    yield from EVAL_DIR.glob("retrieval-results-*.md")
    if REPLAY_FIXTURE.is_file():
        yield REPLAY_FIXTURE


def read_agent_run(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data.get("results"), list):
        raise ValueError("评测报告缺少结果列表")
    # Apply the current verdict policy on read; preserve archived evidence on disk.
    for row in data["results"]:
        for check in row.get("checks", []):
            if check.get("result") == "pending_review":
                check["result"] = "not_applied" if check.get("name") == "semantic_review" else "fail"
        if row.get("result") != "error" and row.get("checks"):
            row["result"] = "fail" if any(c.get("result") == "fail" for c in row["checks"]) else "pass"
    if data.get("summary") is not None or all(row.get("result") for row in data["results"]):
        summary = data.setdefault("summary", {})
        summary.pop("pending_review", None)
        summary.update(total=len(data["results"]), **{
            key: sum(row.get("result") == key for row in data["results"]) for key in ("pass", "fail", "error")})
        summary["pass_rate"] = summary["pass"] / summary["total"] if summary["total"] else 0
    data["evaluation_policy"] = "submitted_manual_verdict_or_assertions"
    return data


def run_path(run_id: str) -> Path:
    if run_id == REPLAY_FIXTURE.stem and REPLAY_FIXTURE.is_file():
        return REPLAY_FIXTURE
    if RUN_ID.fullmatch(run_id):
        for path in (OUTPUT_DIR / f"{run_id}.json", OUTPUT_DIR / f"{run_id}.md", EVAL_DIR / f"{run_id}.md"):
            if path.is_file() and (path.suffix == ".json" or run_id.startswith("retrieval-")):
                return path
    raise HTTPException(404, "没有找到该评测报告")


def retrieval_tables(markdown: str) -> list[list[list[str]]]:
    tables, rows = [], []
    for line in [*markdown.splitlines(), ""]:
        if line.startswith("|") and line.endswith("|"):
            cells = [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", line[1:-1])]
            if not all(re.fullmatch(r":?-+:?", cell) for cell in cells):
                rows.append(cells)
        elif rows:
            tables.append(rows)
            rows = []
    return tables


@router.get("/cases")
def cases(request: Request, dataset: Dataset = "default"):
    if dataset == "traces":
        from app.trace_samples import sample_store
        return [row["case"] for row in sample_store(request).list() if row["state"] == "enabled"]
    return runner.load_cases(DATASETS[dataset])


@router.get("/runs")
def runs():
    reports = []
    for path in sorted(run_files(), key=lambda file: file.stat().st_mtime, reverse=True):
        if path.suffix == ".md":
            meta = path.with_suffix(".meta.json")
            reports.append({"id": path.stem, "kind": "retrieval", "mode": "retrieval",
                            **(json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else {})})
            continue
        try:
            data = read_agent_run(path)
        except (OSError, ValueError, AttributeError):
            logger.warning("Unreadable evaluation report: %s", path.name)
            continue
        reports.append({"id": path.stem, "kind": "agent", "mode": data.get("mode", "fixture"),
                        "created_at": data.get("created_at"), "summary": data.get("summary") or {"total": len(data["results"])},
                        "metadata": {**{key: value for key, value in data.get("metadata", {}).items()
                                         if key not in {"cases_snapshot", "reviews"}},
                                     "case_ids": [row["case_id"] for row in data["results"]]}})
    return reports


@router.get("/runs/{run_id}")
def run_detail(run_id: str):
    path = run_path(run_id)
    if path.suffix == ".md":
        meta = path.with_suffix(".meta.json")
        return {"id": run_id, "kind": "retrieval", "tables": retrieval_tables(path.read_text(encoding="utf-8")),
                **(json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else {})}
    return {**read_agent_run(path), "id": run_id, "kind": "agent"}


def get_jobs(request: Request) -> dict:
    if not hasattr(request.app.state, "evaluation_jobs"):
        request.app.state.evaluation_jobs = {}
    return request.app.state.evaluation_jobs


@router.get("/jobs")
async def job_list(request: Request):
    return list(reversed(list(get_jobs(request).values())))


@router.get("/jobs/{job_id}")
async def job_detail(job_id: str, request: Request):
    job = get_jobs(request).get(job_id)
    if job is None:
        raise HTTPException(404, "没有找到运行任务")
    return job


def select_agent_cases(body: JobInput, request=None):
    source = None
    if body.mode in {"replay", "rerun_failed"}:
        if not body.source_id:
            raise HTTPException(422, "请选择历史评测报告")
        path = run_path(body.source_id)
        if path.suffix != ".json":
            raise HTTPException(422, "请选择 Agent 评测报告")
        source = read_agent_run(path)
    dataset = DATASETS.get(body.dataset or "default", EVAL_DIR / "trace-regression.sqlite")
    snapshot = (source or {}).get("metadata", {}).get("cases_snapshot")
    if body.dataset == "traces":
        from app.trace_samples import sample_store
        cases = [row["case"] for row in sample_store(request).list() if row["state"] == "enabled"]
    else:
        cases = snapshot if body.dataset is None and snapshot else runner.load_cases(dataset)
    if source is not None:
        available = {row["case_id"] for row in source["results"]
                     if body.mode == "replay" or row.get("result") in {"fail", "error"}}
        cases = [case for case in cases if case["case_id"] in available]
    if body.case_ids:
        unknown = set(body.case_ids) - {case["case_id"] for case in cases}
        if unknown:
            raise HTTPException(422, f"当前评测中找不到用例：{', '.join(sorted(unknown))}")
        cases = [case for case in cases if case["case_id"] in body.case_ids]
    if not cases:
        raise HTTPException(422, "没有符合条件的用例")
    return cases, source, dataset


def execute_job(job: dict, body: JobInput, prepared, settings, langfuse=None) -> None:
    job["status"] = "running"

    def progress(completed, row):
        label = row.get("case_id") or row.get("query")
        job["items"].append({"label": label, "result": row.get("result"), "ranks": row.get("ranks")})
        job["completed"] = completed

    try:
        if body.mode == "report_compare":
            from eval import report_architecture
            cases, _, dataset = prepared
            report = asyncio.run(report_architecture.run(cases,settings,on_progress=progress,
                quality_judge=body.quality_judge,langfuse=langfuse,comparison_id=job['id']))
            report['metadata'] = {**runner.report_metadata(cases,dataset), 'operation':body.mode,
                'run_name':body.run_name.strip(),'change_notes':body.change_notes.strip(),
                'quality_judge':body.quality_judge,'case_ids':[case['case_id'] for case in cases]}
            path, _ = runner.write_reports(report,OUTPUT_DIR)
        elif body.mode == "retrieval":
            rows, latencies = asyncio.run(retrieval.run(prepared, on_progress=progress))
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            path = OUTPUT_DIR / f"retrieval-{job['id']}.md"
            path.write_text(retrieval.report(rows, latencies, RETRIEVAL_CASES), encoding="utf-8")
            path.with_suffix(".meta.json").write_text(json.dumps({
                "created_at": datetime.now(timezone.utc).isoformat(), "summary": {"total": len(prepared)},
                "metadata": {"dataset": "retrieval", "operation": body.mode,
                             "run_name": body.run_name.strip(), "change_notes": body.change_notes.strip()},
            }, ensure_ascii=False), encoding="utf-8")
        else:
            cases, source, dataset = prepared
            if body.mode == "replay":
                replay = {row["case_id"]: row for row in source["results"]}
                reviews = saved_reviews(source)
                report = runner.run_cases(cases, replay=replay, reviews=reviews, on_progress=progress)
            else:
                reviews = []
                with httpx.Client(base_url=settings.EVAL_API_BASE_URL, timeout=180, trust_env=False,
                                  headers={"X-Execution-Source": "evaluation"}) as client:
                    report = runner.run_cases(cases, client, settings.SESSION_DB_PATH, on_progress=progress)
            metadata = runner.report_metadata(cases, dataset) if dataset.is_file() else {
                "dataset": "trace-regression", "cases_snapshot": cases}
            if body.dataset is None and source and source.get("metadata", {}).get("cases_snapshot"):
                for key in ("dataset", "dataset_sha256"):
                    if key in source["metadata"]:
                        metadata[key] = source["metadata"][key]
            report["metadata"] = {**metadata, "source_id": body.source_id, "reviews": reviews,
                                  "operation": body.mode, "run_name": body.run_name.strip(),
                                  "change_notes": body.change_notes.strip(),
                                  "case_ids": [case["case_id"] for case in cases]}
            path, _ = runner.write_reports(report, OUTPUT_DIR)
        job.update(run_id=path.stem, status="complete")
    except Exception:
        logger.exception("Evaluation job failed: %s", job["id"])
        job.update(status="error", error="运行失败，详见后端日志。")


@router.post("/jobs", status_code=202)
async def create_job(body: JobInput, request: Request, background: BackgroundTasks):
    jobs = get_jobs(request)
    if active := next((job for job in jobs.values() if job["status"] in {"queued", "running"}), None):
        raise HTTPException(409, {"message": "已有评测正在运行", "job_id": active["id"]})
    if body.mode == "report_compare" and body.dataset != 'report_compare':
        raise HTTPException(422,'请选择单 / 多 Agent 报告对比数据集')
    if body.mode == "retrieval":
        prepared = [json.loads(line) for line in RETRIEVAL_CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
        total = len(prepared)
    else:
        prepared = select_agent_cases(body, request)
        total = len(prepared[0]) * ((3 if body.quality_judge else 2) if body.mode == 'report_compare' else 1)
    if total == 0:
        raise HTTPException(422, "评测集为空")
    if len(jobs) >= 30:
        jobs.pop(next(iter(jobs)))
    job_id = uuid4().hex
    job = jobs[job_id] = {"id": job_id, "mode": body.mode, "status": "queued", "total": total,
                          "completed": 0, "items": [], "created_at": datetime.now(timezone.utc).isoformat()}
    background.add_task(execute_job, job, body, prepared, getattr(request.app.state, "settings", None),
                        getattr(request.app.state,'langfuse',None))
    return dict(job)


def saved_reviews(source: dict) -> list[dict]:
    if "reviews" in source.get("metadata", {}):
        return source["metadata"]["reviews"]
    return [
        {"case_id": row["case_id"], "answer_sha256": row["answer_sha256"],
         "criterion_index": check["criterion_index"], "result": check["result"], "reason": check["reason"]}
        for row in source["results"] for check in row.get("checks", [])
        if check.get("name") == "semantic_review" and check.get("reason") and row.get("answer_sha256")
    ]


@router.post("/runs/{run_id}/reviews", status_code=201)
def review(run_id: str, body: ReviewInput):
    path = run_path(run_id)
    if path.suffix != ".json":
        raise HTTPException(422, "检索评测没有人工复核项")
    source = read_agent_run(path)
    replay = {row["case_id"]: row for row in source["results"]}
    row = replay.get(body.case_id, {})
    actual = row.get("actual")
    if actual is None or answer_hash(actual) != body.answer_sha256:
        raise HTTPException(409, "复核内容不对应当前回答")
    metadata = source.get("metadata", {})
    cases = metadata.get("cases_snapshot") or runner.load_cases(DATASETS["default"])
    cases = [case for case in cases if case["case_id"] in replay]
    if len(cases) != len(replay) or any(case["input"] != replay[case["case_id"]]["input"] for case in cases):
        raise HTTPException(409, "找不到与历史输入一致的用例快照")
    case = next(case for case in cases if case["case_id"] == body.case_id)
    if body.criterion_index >= len(case.get("manual_checks", [])) or not body.reason.strip():
        raise HTTPException(422, "请选择有效的复核项并填写理由")
    try:
        new_review = version_review(body.model_dump())
    except ValueError as error:
        raise HTTPException(422,str(error)) from None
    reviews = [item for item in saved_reviews(source) if not all(item.get(key) == new_review[key]
               for key in ("case_id", "answer_sha256", "criterion_index"))]
    reviews.append(new_review)
    report = runner.run_cases(cases, replay=replay, reviews=reviews)
    report["metadata"] = {**metadata, "cases_snapshot": cases, "source_id": run_id, "reviews": reviews,
                          "operation": "manual_review", "change_notes": "保存人工复核：" + body.case_id}
    created, _ = runner.write_reports(report, OUTPUT_DIR)
    return {"run_id": created.stem}
