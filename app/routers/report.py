import asyncio
import json
import re
from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from app.chat_tracing import observation_trace_id, trace_operation
from langfuse import propagate_attributes
from pydantic import ValidationError

from app.agent.loop import agent_loop
from app.evidence_policy import EvidencePolicy
from app.rag.ingest import get_or_create_collection
from app.report_store import ReportStore
from app.runtime_instructions import current_instructions, InstructionPending
from app.schemas import (
    DetectionResult,
    GenerateResponse,
    RestoreReportRequest,
    ModelCitation,
    DefectJudgment,
    RefineReportRequest,
    ReportModelOutput,
    VerifiedCitation,
)

CITATION_PATTERN = re.compile(r"\[引用:([^\]\r\n]*)\]")

def validate_report_citations(
    draft: str, model_citations: list[ModelCitation], retrieved_sources: list[dict]
) -> tuple[str, list[VerifiedCitation], list[str]]:
    """核验正文中的引用，返回渲染后的正文、已核验来源和待复核片段 ID。"""
    sources_by_id = {
        source["chunk_id"]: source
        for source in retrieved_sources
        if source["citation_eligible"]
    }
    quotes_by_id = {
        citation.chunk_id.strip(): citation.quote for citation in model_citations
    }
    citation_counts = Counter(citation.chunk_id.strip() for citation in model_citations)
    cited_ids = dict.fromkeys(
        chunk_id.strip() for chunk_id in CITATION_PATTERN.findall(draft)
    )

    verified: dict[str, VerifiedCitation] = {}
    unverified = []
    for chunk_id in cited_ids:
        source = sources_by_id.get(chunk_id)
        quote = quotes_by_id.get(chunk_id, "")
        if (
            source is None
            or citation_counts[chunk_id] != 1
            or not quote.strip()
            or quote not in source["text"]
        ):
            unverified.append(chunk_id or "空片段 ID")
            continue

        document_id = source["document_id"].strip()
        section = (source["section_id"] or "").strip() or (source["chapter_id"] or "").strip()
        if not document_id or not section:
            unverified.append(chunk_id)
            continue
        verified[chunk_id] = VerifiedCitation(
            chunk_id=chunk_id, quote=quote, doc_id=document_id, section=section
        )

    unverified.extend(chunk_id for chunk_id in quotes_by_id if chunk_id not in cited_ids)

    def render_reference(match: re.Match[str]) -> str:
        reference = verified.get(match[1].strip())
        if reference is None:
            return "[引用待复核]"
        return f"[来源：{reference.doc_id}｜{reference.section}]"

    draft = CITATION_PATTERN.sub(render_reference, draft)
    return draft, list(verified.values()), unverified

router = APIRouter(prefix="/report", tags=["report"])

@router.post("/generate", response_model=GenerateResponse)
async def generate(req: DetectionResult, request: Request, strategy: Literal['single','multi'] | None = None):
    if strategy is not None:
        from app.report_agents import generate_with_strategy
        return await generate_with_strategy(request, req, strategy)
    messages = [{"role": "user", "content": req.model_dump_json()}]
    return await run_report(req, request, str(uuid4()), 1, messages, [])


def load_citation_sources(chunk_ids: list[str]) -> list[dict]:
    result = get_or_create_collection().get(ids=chunk_ids, include=["documents", "metadatas"])
    return [
        {"chunk_id": chunk_id, "text": text, "document_id": metadata.get("document_id", ""),
         "chapter_id": metadata.get("chapter_id"), "section_id": metadata.get("section_id"),
         "citation_eligible": True, "metadata": metadata}
        for chunk_id, text, metadata in zip(result["ids"], result["documents"], result["metadatas"], strict=True)
        if metadata and metadata.get("citation_eligible") is True and isinstance(text, str)
    ]


def store_for(request: Request):
    return ReportStore(request.app.state.settings.SESSION_DB_PATH)


STALE_VERSION = "这份报告已有更新，请刷新并切换到最新版本后再提交。"


@router.post("/refine", response_model=GenerateResponse)
async def refine(body: RefineReportRequest, request: Request):
    return await refine_report(body, request)


async def refine_report(body: RefineReportRequest, request: Request, request_id: str | None = None):
    instruction = body.instruction.strip()
    if not instruction:
        raise HTTPException(422, "请输入修改意见")
    saved = await asyncio.to_thread(store_for(request).latest, body.session_id)
    if saved is None:
        raise HTTPException(404, "未找到报告")
    detection, previous, model = saved
    if body.base_version is not None and body.base_version != previous.version:
        raise HTTPException(409, STALE_VERSION)

    chunk_ids = [citation.chunk_id for citation in previous.citations]
    evidence = await asyncio.to_thread(load_citation_sources, chunk_ids) if chunk_ids else []
    policy = EvidencePolicy.from_product(detection.product_model)
    evidence = [source for source in evidence if policy.applicable(source)]
    messages = [{"role": "user", "content": json.dumps({
        "detection": detection.model_dump(mode="json"),
        "previous_report": model.model_dump(mode="json"),
        "previous_evidence": evidence,
        "instruction": instruction,
    }, ensure_ascii=False)}]
    return await run_report(detection, request, body.session_id, previous.version + 1, messages, evidence, instruction, request_id)


@router.get("/sessions")
def sessions(request: Request):
    return store_for(request).list()


@router.get("/sessions/{session_id}")
def versions(session_id: str, request: Request):
    history = store_for(request).history(session_id)
    if history is None:
        raise HTTPException(404, "未找到报告")
    return history


@router.get("/sessions/{session_id}/versions/{version}", response_model=GenerateResponse)
def version_detail(session_id: str, version: int, request: Request):
    report = store_for(request).version(session_id, version)
    if report is None:
        raise HTTPException(404, "未找到该报告版本")
    return report


@router.post("/sessions/{session_id}/restore", response_model=GenerateResponse)
def restore_version(session_id: str, body: RestoreReportRequest, request: Request):
    store = store_for(request)
    source = store.restore_source(session_id, body.source_version)
    if source is None:
        raise HTTPException(404, "未找到要恢复的报告版本")
    latest_version, previous, model = source
    conflict = "这份报告已有更新，请核对当前最新版后再恢复。"
    if latest_version != body.expected_latest_version:
        raise HTTPException(409, conflict)
    if previous.version == latest_version:
        raise HTTPException(409, "所选版本已经是最新版。")
    restored = previous.model_copy(update={
        "version": latest_version + 1,
        "created_at": datetime.now(timezone.utc),
        "instruction": f"恢复自 v{previous.version}",
        "restored_from_version": previous.version,
        "trace_id": None,
    })
    if not store.append(restored, model):
        raise HTTPException(409, conflict)
    return restored


async def run_report(detection, request, session_id, version, messages, evidence, instruction=None, request_id=None):
    langfuse = getattr(request.app.state, "langfuse", None)
    name = "report-generate" if version == 1 else "report-refine"
    metadata = {"event_id": detection.event_id, "version": version, "model": request.app.state.model_name,
                "execution_source": getattr(request, "headers", {}).get("x-execution-source", "user")}
    with propagate_attributes(session_id=session_id), trace_operation(langfuse, name, "span", metadata, metadata) as span:
        for attempt in range(3):
            model, sources = await request_report_model(request, langfuse, messages)
            report = finalize_report(detection, model, [*evidence, *sources], request.app.state.settings,
                                     session_id, version, instruction, observation_trace_id(span))
            store = store_for(request)
            inbox=current_instructions.get()
            try:
                if version == 1:
                    await asyncio.to_thread(store.create, detection, report, model)
                elif not await asyncio.to_thread(store.append, report, model, request_id,
                        expected_instruction_revision=inbox.seen if inbox and inbox.kind=='chat' else None):
                    raise HTTPException(409, STALE_VERSION)
                break
            except InstructionPending:
                if attempt==2:
                    raise HTTPException(409,'补充指令过于频繁，请新开一轮修改。') from None
        if span is not None:
            span.update(output={"status": report.status, "verified_citations": len(report.citations), "version": version})
        return report


async def request_report_model(request: Request, langfuse, messages):
    for attempt in range(1, 4):
        reply, _, retrieved_sources = await agent_loop(
            client=request.app.state.llm_client,
            model_name=request.app.state.model_name,
            messages=messages,
            max_steps=request.app.state.max_steps,
            mode="report",
            langfuse_client=langfuse,
        )

        try:
            model_output = ReportModelOutput.model_validate_json(reply)
        except ValidationError as exc:
            if attempt == 3:
                raise HTTPException(status_code=502, detail="模型返回的报告格式无效") from exc

            messages.append({
                "role": "user",
                "content": (
                    "上一次报告格式校验失败。请根据以下错误重新输出完整 JSON：\n"
                    f"{exc.errors(include_input=False, include_url=False)}"
                ),
            })
        else:
            return model_output, retrieved_sources


def finalize_report(req, model_output, retrieved_sources, settings, session_id, version, instruction, trace_id):
    policy = EvidencePolicy.from_product(req.product_model)
    excluded = {source['chunk_id'] for source in retrieved_sources if not policy.applicable(source)}
    retrieved_sources = [source for source in retrieved_sources if policy.applicable(source)]
    used = set(CITATION_PATTERN.findall(model_output.draft)) | {c.chunk_id for c in model_output.citations}
    scope_violation = bool(used & excluded)
    draft, citations, unverified = validate_report_citations(
        model_output.draft, model_output.citations, retrieved_sources
    )
    verified_ids = {citation.chunk_id for citation in citations}
    has_standard = any(source['chunk_id'] in verified_ids and
                       source.get('metadata', {}).get('version_status', source.get('version_status')) == 'current'
                       for source in retrieved_sources)
    unsupported_judgment = any(item.judgment != '待复核' for item in model_output.defect_judgments) and not has_standard
    invalid_output = (scope_violation or bool(unverified) or unsupported_judgment or
                      len(model_output.defect_judgments) != len(req.defect_result))
    if invalid_output:
        # Reject the whole narrative, so an invalid citation cannot leave a positive
        # release decision in prose beside a pending structured judgment.
        model_output = model_output.model_copy(update={
            'draft': '质量异常报告（草稿）\n\n判定依据或缺陷判定完整性未通过核验，报告判定待复核。请补充适用规范、核对原始检测数据后重新生成。\n\n' + '\n'.join(
                f'- {item.defect_type}：{item.defect_count} 项缺陷，涉及 {item.affected_product_count} 件产品；判定待复核。'
                for item in req.defect_result),
            'defect_judgments': [DefectJudgment(judgment='待复核') for item in req.defect_result],
        })
        draft = model_output.draft
        citations = []
    defects_requiring_reinspection = [
        defect for defect in req.defect_result
        if defect.min_confidence < settings.REINSPECTION_CONFIDENCE_THRESHOLD
    ]

    if scope_violation:
        unverified = list(dict.fromkeys([*unverified, *sorted(used & excluded)]))
        citations = []
    if unverified:
        draft += "\n\n**引用待复核**\n\n"
        draft += "\n".join(f"- {source}" for source in unverified)

    # 添加confidence低于REINSPECTION_CONFIDENCE_THRESHOLD的复检
    marker = "<!-- REINSPECTION_ITEMS -->"

    reinspection_text = "\n".join(
        f"- **建议人工复检**：{defect.defect_type}，"
        f"最低识别置信度为 {defect.min_confidence:.2f}。"
        for defect in defects_requiring_reinspection
    )

    if marker in draft:
        draft = draft.replace(marker, reinspection_text, 1)
    elif reinspection_text:
        draft += f"\n\n## 人工复检\n\n{reinspection_text}\n"

    has_pending_judgment = any(
        item.judgment == "待复核" for item in model_output.defect_judgments
    )
    status = (
        "needs_review"
        if invalid_output or defects_requiring_reinspection or unverified or has_pending_judgment
        else "draft"
    )

    return GenerateResponse(session_id=session_id, version=version, event_id=req.event_id,
                            created_at=datetime.now(timezone.utc), instruction=instruction,
                            draft=draft, citations=citations, status=status, trace_id=trace_id,
                            defect_judgments=model_output.defect_judgments, unverified_citations=unverified)
