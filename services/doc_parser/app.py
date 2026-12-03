"""
独立文档解析微服务（doc-parser）：
对外提供 GET /health 和 POST /parse，供主服务 app 容器通过内网 HTTP 调用。
"""

from __future__ import annotations

from pathlib import Path
import shutil
import sys
import tempfile

from fastapi import FastAPI, File, Form, HTTPException, UploadFile

BASE_DIR = Path(__file__).resolve().parent.parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from scripts.mvp_doc_pipeline import (
    _find_soffice,
    convert_pdf_with_routing,
    convert_word_with_routing,
    wrap_frontmatter,
)

app = FastAPI(title="Inspection Doc Parser Service", version="0.1.0")


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "libreoffice": bool(_find_soffice()),
        "mineru": bool(shutil.which("mineru")),
    }


@app.post("/parse")
async def parse_document(
    file: UploadFile = File(...),
    applicable_product: str = Form("unassigned-product"),
) -> dict:
    filename = file.filename or ""
    suffix = Path(filename).suffix.lower()
    if suffix not in (".docx", ".pdf"):
        raise HTTPException(status_code=400, detail=f"暂不支持的文件类型: {suffix}（仅支持 .docx / .pdf）")

    doc_id = Path(filename).stem
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir) / filename
        tmp_path.write_bytes(await file.read())

        if suffix == ".docx":
            body, route = convert_word_with_routing(tmp_path)
            citation_eligible = True
            routes = [route]
        else:
            body, citation_eligible, routes = convert_pdf_with_routing(tmp_path)

    frontmatter = wrap_frontmatter(
        doc_id=doc_id,
        applicable_product=applicable_product,
        source_path=f"uploads/{filename}",
        citation_eligible=citation_eligible,
    )
    return {
        "document_id": doc_id,
        "citation_eligible": citation_eligible,
        "routes": routes,
        "markdown": f"{frontmatter}\n\n{body}\n",
    }
