"""Persist complete HTTP executions and curated regression samples."""
import json
import sqlite3
from uuid import uuid4
from contextlib import closing
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from eval.assertions import validate_case


class TraceSamples:
    def __init__(self, path):
        self.path = path

    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("""CREATE TABLE IF NOT EXISTS trace_samples (
            trace_id TEXT PRIMARY KEY, execution TEXT NOT NULL, curated TEXT, updated_at TEXT NOT NULL)""")
        return closing(conn)

    def record(self, trace_id, execution):
        with self.connect() as conn, conn:
            conn.execute("""INSERT INTO trace_samples VALUES (?, ?, NULL, ?)
                ON CONFLICT(trace_id) DO UPDATE SET execution=excluded.execution""",
                (trace_id, json.dumps(execution, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))

    def get(self, trace_id):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM trace_samples WHERE trace_id=?", (trace_id,)).fetchone()
            return {**dict(row), "execution": json.loads(row["execution"]),
                    "curated": json.loads(row["curated"]) if row["curated"] else None} if row else None

    def list(self):
        with self.connect() as conn:
            return [{"trace_id": row["trace_id"], **json.loads(row["curated"])}
                    for row in conn.execute("SELECT * FROM trace_samples WHERE curated IS NOT NULL ORDER BY updated_at DESC")]

    def save(self, trace_id, case, state):
        validate_case(case)
        with self.connect() as conn, conn:
            row = conn.execute("UPDATE trace_samples SET curated=?, updated_at=? WHERE trace_id=?",
                (json.dumps({"case": case, "state": state}, ensure_ascii=False),
                 datetime.now(timezone.utc).isoformat(), trace_id))
            if row.rowcount != 1:
                raise ValueError("Trace execution not found")


def sample_store(request):
    return TraceSamples(request.app.state.settings.SESSION_DB_PATH)


router = APIRouter(prefix="/workbench/samples", tags=["trace regression samples"])


class SampleInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    expect: dict = Field(default_factory=dict)
    manual_checks: list[str] = Field(default_factory=list)
    reference_answer: str = ""
    state: str = Field(pattern="^(draft|enabled|disabled)$")


class NewSampleInput(SampleInput):
    input: dict


@router.post("")
def new_sample(body: NewSampleInput, request: Request):
    from app.schemas import AgentRequest
    from pydantic import ValidationError
    try:
        payload = AgentRequest.model_validate(body.input)
    except ValidationError as error:
        raise HTTPException(422, str(error)) from None
    if payload.report_id or payload.session_id:
        raise HTTPException(422, "报告和多轮上下文用例请从真实追踪收录。")
    if not payload.messages or not any(m.content.strip() for m in payload.messages):
        raise HTTPException(422, "请填写问题")
    if body.state == "enabled" and not (body.expect or body.manual_checks):
        raise HTTPException(422, "启用前请填写预期标准")
    trace_id = "manual-" + uuid4().hex
    store = sample_store(request)
    case = {"case_id": trace_id, "case_type": "chat", "input": {"messages": [m.model_dump() for m in payload.messages]},
            "title": body.title, "expect": body.expect, "manual_checks": body.manual_checks,
            "reference_answer": body.reference_answer}
    try:
        validate_case(case)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    store.record(trace_id, {"kind": "chat", "input": case["input"], "actual": {"text": "", "response_valid": False},
                            "source": "manual", "missing": []})
    store.save(trace_id, case, body.state)
    return {"case_id": trace_id, "trace_id": trace_id}


@router.get("")
def samples(request: Request):
    return sample_store(request).list()


@router.get("/{trace_id}")
def preview(trace_id: str, request: Request):
    saved = sample_store(request).get(trace_id)
    if not saved:
        from app.routers.observability import read_langfuse
        from app.workbench_trace import historic_execution
        execution = historic_execution(read_langfuse(request).detail(trace_id))
        sample_store(request).record(trace_id, execution)
        saved = sample_store(request).get(trace_id)
    return saved


@router.put("/{trace_id}")
def save(trace_id: str, body: SampleInput, request: Request):
    store = sample_store(request)
    saved = store.get(trace_id)
    if not saved:
        raise HTTPException(404, "未找到执行快照")
    execution = saved["execution"]
    if body.state == "enabled" and (execution.get("missing") or not (body.expect or body.manual_checks)):
        raise HTTPException(422, "请补全上下文，并填写期望或人工评判标准后再启用。")
    case = {"case_id": saved["curated"]["case"]["case_id"] if saved["curated"] else "trace-" + trace_id,
            "case_type": execution["kind"], "title": body.title,
            "input": execution["input"], "expect": body.expect, "manual_checks": body.manual_checks,
            "reference_answer": body.reference_answer, "source_trace_id": trace_id}
    generation_strategy = execution.get('generation_strategy') or (execution.get('actual',{}).get('body') or {}).get('generation_strategy')
    if case['case_type']=='report' and generation_strategy in {'single','multi'}:
        case['generation_strategy'] = generation_strategy
    if execution.get("report_context"):
        case["report_context"] = execution["report_context"]
    if case["case_type"] == "refine":
        if not case.get("report_context"):
            raise HTTPException(422, "该报告修改缺少版本快照")
        case["case_type"] = "chat"
        case["input"] = {"messages": [{"role": "user", "content": execution["input"]["instruction"]}],
                         "version_id": execution["input"].get("base_version") or len(case["report_context"]["versions"]),
                         "report_id": execution["input"]["session_id"]}
    try:
        store.save(trace_id, case, body.state)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return {"case_id": case["case_id"], "state": body.state}


@router.post("/{trace_id}/replay")
def replay_sample(trace_id: str, request: Request):
    from app.routers.evaluation import OUTPUT_DIR
    from eval import runner
    saved = sample_store(request).get(trace_id)
    if not saved or not saved["curated"]:
        raise HTTPException(404, "请先保存测试用例")
    case = saved["curated"]["case"]
    actual = saved["execution"]["actual"]
    report = runner.run_cases([case], replay={case["case_id"]: {"input": case["input"], "actual": actual}})
    report["metadata"] = {"cases_snapshot": [case], "source_trace_id": trace_id}
    path, _ = runner.write_reports(report, OUTPUT_DIR)
    return {"run_id": path.stem}
