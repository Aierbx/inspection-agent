"""
文档上传与解析接入路由：
接收 Word (.docx) / PDF (.pdf)，转发至独立 doc-parser 微服务（DOC_PARSER_BASE_URL）
转为标准 Markdown 落盘，并按需触发知识库同步。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
import httpx

from app.config import Settings
from app.evidence_policy import PRODUCTS
from app.rag.ingest import sync_knowledge_base

router = APIRouter(prefix="/documents", tags=["documents"])


def register_standard_in_catalog(doc_id: str, catalog_path: Path) -> bool:
    """将通过质量门禁的新规范注册进 catalog.json 的 current_manuals。"""
    if not catalog_path.exists():
        return False
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    current = catalog.setdefault("current_manuals", [])
    if doc_id in current:
        return False
    current.append(doc_id)
    family = doc_id.rsplit("-", 1)[0] if "-" in doc_id else doc_id
    families = catalog.setdefault("manual_families", {})
    if family not in families:
        families[family] = {"current": doc_id, "previous": None}
    else:
        families[family]["current"] = doc_id
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return True


@router.post("/upload")
async def upload_and_parse_document(
    file: UploadFile = File(...),
    target_scope: str = Form("standards"),
    applicable_product: str = Form("unassigned-product"),
    auto_sync: bool = Form(True),
) -> dict:
    if target_scope not in ("standards", "reports"):
        raise HTTPException(status_code=400, detail="target_scope 必须是 standards 或 reports")

    if target_scope == "standards" and applicable_product not in PRODUCTS:
        raise HTTPException(
            status_code=400,
            detail=f"applicable_product '{applicable_product}' 不在受控产品词表 PRODUCTS 中，可选值: {sorted(PRODUCTS.keys())}",
        )

    filename = file.filename or ""
    suffix = Path(filename).suffix.lower()
    if suffix not in (".docx", ".pdf"):
        raise HTTPException(status_code=400, detail=f"仅支持 .docx / .pdf，收到: {suffix}")

    parser_base = os.getenv("DOC_PARSER_BASE_URL", "http://127.0.0.1:8001").rstrip("/")
    raw_bytes = await file.read()

    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(
                f"{parser_base}/parse",
                files={"file": (filename, raw_bytes, file.content_type or "application/octet-stream")},
                data={"applicable_product": applicable_product},
            )
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail=f"无法连接 doc-parser 服务 ({parser_base}): {exc}") from exc

    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=f"doc-parser 解析失败: {resp.text}")

    parsed = resp.json()
    doc_id = parsed["document_id"]
    markdown = parsed["markdown"]

    settings = Settings()
    target_dir = settings.STANDARDS_DIR if target_scope == "standards" else settings.REPORTS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / f"{doc_id}.md"
    out_path.write_text(markdown, encoding="utf-8")

    catalog_registered = False
    if target_scope == "standards" and parsed.get("citation_eligible", True):
        catalog_registered = register_standard_in_catalog(doc_id, settings.CATALOG_PATH)

    sync_result = None
    if auto_sync:
        sync_result = await sync_knowledge_base(scope="all", mode="apply")

    return {
        "document_id": doc_id,
        "saved_path": str(out_path),
        "citation_eligible": parsed.get("citation_eligible", True),
        "catalog_registered": catalog_registered,
        "routes": parsed.get("routes", []),
        "sync_result": sync_result,
    }
