"""
工业质检文档处理 MVP 管线（Word + PDF -> 标准 Markdown -> 表格感知切块）

覆盖能力：
1. 公共后处理：
   - 伪标题正则识别（行首锚定、后跟空格或“、+空格”、字数上限、不要求加粗）
   - 合并单元格纯规则扁平化（多级表头按列拼接去重 + 数据行向下填充）
   - 超长表格按行切分并在每个新 chunk 自动重拼表头
2. Word 路由：
   - 无自动编号（无 <w:numPr>）：直接 python-docx 解析（过滤公式、保留顺序）
   - 含自动编号（含 <w:numPr>）：调用 LibreOffice 转 HTML -> 去页眉页脚 -> HTML 解析
     （若本机未装 soffice，自动给出提示并回退到直接解析）
3. PDF 逐页难度分层路由：
   - simple_digital（字数足、无乱码、单栏、无表格）：pdfplumber 直接提取
   - complex_digital（含表格或双栏）：路由至 MinerU（未安装时回退 pdfplumber 坐标排序）
   - scanned（字数少或乱码率高）：路由至 PaddleOCR（未安装时标记低置信度）
   - hard_review（OCR 置信度低）：Front Matter 自动设 citation_eligible: false，交人工复核
"""

from __future__ import annotations

from dataclasses import dataclass
import html as html_lib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Iterable

from bs4 import BeautifulSoup, Tag
from docx import Document
from docx.document import Document as DocxDocument
from docx.oxml.ns import qn
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
import pdfplumber

BASE_DIR = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# 1. 公共规则：伪标题正则识别
#    规则：行首锚定；编号后只能跟「空格」或「、+ 空格」；字数上限 30；不以句末标点结尾；不要求加粗
# ---------------------------------------------------------------------------
_PSEUDO_H2_PATTERNS = [
    re.compile(r"^第\s*[一二三四五六七八九十百\d]+\s*章(?:、\s+|\s+)\S+"),
    re.compile(r"^[一二三四五六七八九十]+、\s+\S+"),
]
_PSEUDO_H3_PATTERNS = [
    re.compile(r"^\d+(?:\.\d+)+(?:、\s+|\s+)\S+"),
    re.compile(r"^第\s*[一二三四五六七八九十百\d]+\s*节(?:、\s+|\s+)\S+"),
]
_SENTENCE_END_PUNCT = ("。", "；", "，", "！", "？", "：", ".", ";", ",")


def detect_pseudo_heading(text: str, max_len: int = 30) -> str | None:
    """命中伪标题规则时返回 '##' 或 '###'，否则返回 None。"""
    cleaned = text.strip()
    if not cleaned or len(cleaned) > max_len:
        return None
    if cleaned.startswith("#") or cleaned.endswith(_SENTENCE_END_PUNCT):
        return None
    for pat in _PSEUDO_H2_PATTERNS:
        if pat.match(cleaned):
            return "##"
    for pat in _PSEUDO_H3_PATTERNS:
        if pat.match(cleaned):
            return "###"
    return None


# ---------------------------------------------------------------------------
# 2. 公共规则：合并单元格纯规则扁平化 -> 标准 Markdown 表格
# ---------------------------------------------------------------------------
def flatten_multilevel_header_table(
    rows: list[list[str]],
    header_row_count: int = 1,
) -> str:
    """
    将二维表格扁平化为标准单级表头 Markdown 表格：
    - 当 header_row_count > 1 时，按列把多级表头用 '-' 拼接并去除相邻重复词
      例如：['允许上限', '密封面'] -> '允许上限-密封面'；['缺陷类型', '缺陷类型'] -> '缺陷类型'
    - 数据区直接保留每行已填充的完整单元格
    """
    cleaned_rows = [
        [str(cell or "").replace("\n", " ").strip() for cell in row]
        for row in rows
        if any(str(cell or "").strip() for cell in row)
    ]
    if not cleaned_rows:
        return ""

    col_count = max(len(r) for r in cleaned_rows)
    grid = [r + [""] * (col_count - len(r)) for r in cleaned_rows]

    header_row_count = max(1, min(header_row_count, len(grid)))
    header_rows = grid[:header_row_count]
    data_rows = grid[header_row_count:]

    flat_headers: list[str] = []
    for col_idx in range(col_count):
        parts: list[str] = []
        for h_row in header_rows:
            val = h_row[col_idx]
            if val and (not parts or parts[-1] != val):
                parts.append(val)
        flat_headers.append("-".join(parts) if parts else f"列{col_idx + 1}")

    md_lines = [
        "| " + " | ".join(flat_headers) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    for d_row in data_rows:
        md_lines.append("| " + " | ".join(d_row) + " |")
    return "\n".join(md_lines)


def _infer_docx_header_rows(table: Table) -> int:
    """通过检查 Word 表格前几行的 gridSpan / vMerge，推断多级表头行数。"""
    if len(table.rows) <= 1:
        return 1

    # 检查第 0 行是否存在横向合并（gridSpan > 1）或纵向合并起始（vMerge restart）
    tr0 = table.rows[0]._tr
    has_h_merge = any(
        int(tcPr.gridSpan.val) > 1
        for tc in tr0.tc_lst
        if (tcPr := tc.tcPr) is not None and tcPr.gridSpan is not None
    )
    if has_h_merge and len(table.rows) >= 2:
        return 2
    return 1


def _docx_paragraph_text_without_math(paragraph: Paragraph) -> str:
    """提取 Word 段落文本，同时跳过公式节点 (<m:oMath> / <m:oMathPara>)。"""
    parts: list[str] = []
    for child in paragraph._p:
        tag_local = child.tag.split("}")[-1]
        if tag_local in ("oMath", "oMathPara"):
            continue
        for node in child.iter():
            if node.tag == qn("w:t") and node.text:
                parts.append(node.text)
    return "".join(parts).strip()


def has_docx_auto_numbering(doc: DocxDocument) -> bool:
    """检测 Word 文档是否包含自动编号 (<w:numPr>)。"""
    return bool(doc.element.body.xpath(".//*[local-name()='numPr']"))


def _iter_docx_blocks(doc: DocxDocument):
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, doc)
        elif isinstance(child, CT_Tbl):
            yield Table(child, doc)


def parse_docx_direct(docx_path: Path) -> str:
    """正常 Word（无自动编号）直接解析：去公式、纯规则扁平化表格、伪标题正则识别。"""
    doc = Document(str(docx_path))
    blocks: list[str] = []

    for block in _iter_docx_blocks(doc):
        if isinstance(block, Paragraph):
            text = _docx_paragraph_text_without_math(block)
            if not text:
                continue
            style_name = (block.style.name or "").lower()
            if style_name.startswith("heading 1"):
                blocks.append(f"# {text}")
            elif style_name.startswith("heading 2"):
                blocks.append(f"## {text}")
            elif style_name.startswith("heading 3"):
                blocks.append(f"### {text}")
            else:
                pseudo = detect_pseudo_heading(text)
                blocks.append(f"{pseudo} {text}" if pseudo else text)
        elif isinstance(block, Table):
            rows = [[cell.text.strip() for cell in row.cells] for row in block.rows]
            header_rows = _infer_docx_header_rows(block)
            md_table = flatten_multilevel_header_table(rows, header_row_count=header_rows)
            if md_table:
                blocks.append(md_table)

    return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# 3. HTML 解析流程（供「含自动编号 Word -> LibreOffice 转 HTML」与 MinerU HTML 表格复用）
# ---------------------------------------------------------------------------
def parse_html_table_to_markdown(table_tag: Tag) -> str:
    """将带 rowspan / colspan 的 HTML <table> 展开为二维网格，再用纯规则扁平化。"""
    tr_tags = table_tag.find_all("tr")
    if not tr_tags:
        return ""

    grid: list[list[str | None]] = []
    first_row_has_colspan = False

    for r_idx, tr in enumerate(tr_tags):
        while len(grid) <= r_idx:
            grid.append([])
        c_idx = 0
        for cell in tr.find_all(["th", "td"], recursive=False):
            while c_idx < len(grid[r_idx]) and grid[r_idx][c_idx] is not None:
                c_idx += 1
            rowspan = int(cell.get("rowspan", 1) or 1)
            colspan = int(cell.get("colspan", 1) or 1)
            if r_idx == 0 and colspan > 1:
                first_row_has_colspan = True
            text = html_lib.unescape(cell.get_text(" ", strip=True))

            for dr in range(rowspan):
                while len(grid) <= r_idx + dr:
                    grid.append([])
                while len(grid[r_idx + dr]) < c_idx + colspan:
                    grid[r_idx + dr].append(None)
                for dc in range(colspan):
                    grid[r_idx + dr][c_idx + dc] = text
            c_idx += colspan

    normalized = [[c or "" for c in row] for row in grid]
    header_rows = 2 if (first_row_has_colspan and len(normalized) >= 2) else 1
    return flatten_multilevel_header_table(normalized, header_row_count=header_rows)


def parse_html_to_markdown(html_text: str) -> str:
    """清理页眉页脚与样式标签后，将 HTML 解析为标准 Markdown。"""
    soup = BeautifulSoup(html_text, "html.parser")

    # 删除页眉、页脚与脚本样式
    for tag in soup.find_all(["style", "script"]):
        tag.decompose()
    for div in soup.find_all("div", attrs={"title": re.compile(r"^(header|footer)$", re.I)}):
        div.decompose()

    root = soup.body or soup
    blocks: list[str] = []

    for child in root.children:
        if not isinstance(child, Tag):
            continue
        name = child.name.lower()
        if name in ("h1", "h2", "h3"):
            text = child.get_text(" ", strip=True)
            if text:
                blocks.append(f"{'#' * int(name[1])} {text}")
        elif name == "p":
            text = child.get_text(" ", strip=True)
            if not text:
                continue
            pseudo = detect_pseudo_heading(text)
            blocks.append(f"{pseudo} {text}" if pseudo else text)
        elif name in ("ol", "ul"):
            items: list[str] = []
            for idx, li in enumerate(child.find_all("li", recursive=False), start=1):
                li_text = li.get_text(" ", strip=True)
                if li_text:
                    prefix = f"{idx}. " if name == "ol" else "- "
                    items.append(f"{prefix}{li_text}")
            if items:
                blocks.append("\n".join(items))
        elif name == "table":
            md_table = parse_html_table_to_markdown(child)
            if md_table:
                blocks.append(md_table)

    return "\n\n".join(blocks)


def _find_soffice() -> str | None:
    found = shutil.which("soffice")
    if found:
        return found
    for candidate in (
        Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
        Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
    ):
        if candidate.exists():
            return str(candidate)
    return None


def convert_word_with_routing(docx_path: Path) -> tuple[str, str]:
    """Word 自动路由：无自动编号直接解析；有自动编号则转 HTML 解析。"""
    doc = Document(str(docx_path))
    if not has_docx_auto_numbering(doc):
        return parse_docx_direct(docx_path), "word_direct"

    soffice = _find_soffice()
    if not soffice:
        print(f"[WARN] {docx_path.name} 检测到自动编号，但本机未安装 LibreOffice(soffice)，暂回退直接解析。")
        return parse_docx_direct(docx_path), "word_direct_fallback"

    with tempfile.TemporaryDirectory() as tmp_dir:
        subprocess.run(
            [soffice, "--headless", "--convert-to", "html", "--outdir", tmp_dir, str(docx_path)],
            check=True,
            capture_output=True,
        )
        html_file = Path(tmp_dir) / f"{docx_path.stem}.html"
        html_text = html_file.read_text(encoding="utf-8", errors="ignore")
        return parse_html_to_markdown(html_text), "word_via_html"


# ---------------------------------------------------------------------------
# 4. PDF 逐页难度分层路由
# ---------------------------------------------------------------------------
@dataclass
class PdfPageResult:
    page_no: int
    route: str
    markdown: str
    ocr_confidence: float | None = None


def _garbled_ratio(text: str) -> float:
    if not text:
        return 0.0
    bad = sum(1 for ch in text if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\n\r\t"))
    return bad / len(text)


def _is_two_column(page: pdfplumber.page.Page) -> bool:
    words = page.extract_words() or []
    if len(words) < 20:
        return False
    mid = page.width * 0.5
    left_starts = sum(1 for w in words if w["x0"] < page.width * 0.42)
    right_starts = sum(1 for w in words if w["x0"] > mid)
    return left_starts >= 8 and right_starts >= 8


def classify_pdf_page(page: pdfplumber.page.Page) -> str:
    """将单页 PDF 路由到 simple_digital / complex_digital / scanned。"""
    text = (page.extract_text() or "").strip()
    valid_chars = sum(1 for ch in text if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")
    if valid_chars < 30 or _garbled_ratio(text) > 0.15:
        return "scanned"

    found_tables = page.find_tables()
    if found_tables:
        # 检查是否存在合并单元格（pdfplumber 中合并格会返回 None）
        has_complex_table = any(
            cell is None
            for t in found_tables
            for row in (t.extract() or [])
            for cell in row
        )
        if has_complex_table:
            return "complex_digital"
        return "simple_digital"

    if _is_two_column(page):
        return "complex_digital"

    return "simple_digital"


def _extract_pdf_page_ordered(page: pdfplumber.page.Page) -> str:
    """按 y 坐标 (top) 交错输出非表格文本行与表格，避免表格跑到页面底部。"""
    found_tables = page.find_tables()
    table_bboxes = [t.bbox for t in found_tables]

    def _not_in_tables(obj: dict) -> bool:
        if "x0" not in obj or "top" not in obj:
            return True
        cx = (obj["x0"] + obj["x1"]) / 2
        cy = (obj["top"] + obj["bottom"]) / 2
        return not any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in table_bboxes)

    items: list[tuple[float, str]] = []

    # 1. 非表格文本按行收集 y 坐标
    clean_page = page.filter(_not_in_tables)
    lines = clean_page.extract_text_lines() or []
    for line in lines:
        txt = (line.get("text") or "").strip()
        if not txt:
            continue
        pseudo = detect_pseudo_heading(txt)
        items.append((float(line["top"]), f"{pseudo} {txt}" if pseudo else txt))

    # 2. 表格按顶部 y 坐标加入
    for t in found_tables:
        rows = t.extract() or []
        md_table = flatten_multilevel_header_table(rows, header_row_count=1)
        if md_table:
            items.append((float(t.bbox[1]), md_table))

    items.sort(key=lambda pair: pair[0])
    return "\n\n".join(content for _, content in items)


def _find_mineru() -> str | None:
    found = shutil.which("mineru")
    if found:
        return found
    candidate = Path(r"D:\PythonEnvs\CondaEnvs\doc-etl\Scripts\mineru.exe")
    return str(candidate) if candidate.exists() else None


_RAPID_OCR_ENGINE = None


def _get_rapid_ocr():
    global _RAPID_OCR_ENGINE
    if _RAPID_OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _RAPID_OCR_ENGINE = RapidOCR()
    return _RAPID_OCR_ENGINE


def _ocr_pdf_page_with_rapidocr(pdf_path: Path, page_no: int, dpi: int = 200) -> tuple[str, float]:
    """用 PyMuPDF 渲染单页高清图，再用 RapidOCR 识别并返回 (markdown_text, avg_confidence)。"""
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    try:
        pix = doc[page_no - 1].get_pixmap(dpi=dpi)
        img_bytes = pix.tobytes("png")
    finally:
        doc.close()

    engine = _get_rapid_ocr()
    result, _ = engine(img_bytes)
    if not result:
        return "", 0.0

    lines: list[str] = []
    scores: list[float] = []
    for item in result:
        # RapidOCR 返回 [box, text, score]
        text = str(item[1]).strip()
        score = float(item[2])
        if not text:
            continue
        text = re.sub(r"^(#{1,3})([^\s#])", r"\1 \2", text)
        scores.append(score)
        pseudo = detect_pseudo_heading(text)
        lines.append(f"{pseudo} {text}" if pseudo else text)

    avg_conf = sum(scores) / len(scores) if scores else 0.0
    return "\n\n".join(lines), avg_conf


def _flatten_embedded_html_tables(md_text: str) -> str:
    """将 MinerU 输出的 Markdown 中嵌入的 HTML <table> 替换为纯规则扁平化的 Markdown 表格。"""
    def _repl(match: re.Match) -> str:
        soup = BeautifulSoup(match.group(0), "html.parser")
        table_tag = soup.find("table")
        if not table_tag:
            return match.group(0)
        flat = parse_html_table_to_markdown(table_tag)
        return flat if flat else match.group(0)

    return re.sub(r"<table\b[^>]*>.*?</table>", _repl, md_text, flags=re.IGNORECASE | re.DOTALL)


def _parse_pdf_page_with_mineru(pdf_path: Path, page_no: int) -> str | None:
    """调用独立 doc-etl 环境中的 MinerU 4.3 解析单页复杂 PDF，并扁平化其中的 HTML 表格。"""
    mineru_bin = _find_mineru()
    if not mineru_bin:
        return None

    with tempfile.TemporaryDirectory() as tmp_dir:
        out_md = Path(tmp_dir) / f"page_{page_no}.md"
        proc = subprocess.run(
            [
                mineru_bin,
                "parse",
                str(pdf_path),
                "--tier",
                "basic",
                "-p",
                str(page_no),
                "-f",
                "markdown",
                "-o",
                str(out_md),
                "--no-marker",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0 or not out_md.exists():
            err_msg = (proc.stderr or proc.stdout or "").strip().splitlines()
            tail = err_msg[-1] if err_msg else f"exit={proc.returncode}"
            print(f"[WARN] MinerU 解析第 {page_no} 页未成功（{tail}），回退到 pdfplumber 坐标排序。")
            return None

        raw_md = out_md.read_text(encoding="utf-8", errors="ignore").strip()
        return _flatten_embedded_html_tables(raw_md)


def convert_pdf_with_routing(
    pdf_path: Path,
    ocr_confidence_threshold: float = 0.85,
) -> tuple[str, bool, list[str]]:
    """
    返回 (markdown_body, citation_eligible, page_routes)。
    当扫描页 OCR 置信度低于阈值时，citation_eligible 自动设为 False。
    """
    page_results: list[PdfPageResult] = []
    citation_eligible = True

    with pdfplumber.open(str(pdf_path)) as pdf:
        for page_idx, page in enumerate(pdf.pages, start=1):
            route = classify_pdf_page(page)
            if route == "simple_digital":
                md = _extract_pdf_page_ordered(page)
                page_results.append(PdfPageResult(page_idx, route, md))
            elif route == "complex_digital":
                mineru_md = _parse_pdf_page_with_mineru(pdf_path, page_idx)
                if mineru_md:
                    page_results.append(PdfPageResult(page_idx, "complex_digital(mineru)", mineru_md))
                else:
                    md = _extract_pdf_page_ordered(page)
                    page_results.append(PdfPageResult(page_idx, "complex_digital(fallback_ordered)", md))
            else:
                ocr_md, avg_conf = _ocr_pdf_page_with_rapidocr(pdf_path, page_idx, dpi=200)
                if avg_conf < ocr_confidence_threshold:
                    citation_eligible = False
                    route_label = f"scanned_low_conf({avg_conf:.2f})"
                    ocr_md = (
                        f"> [待人工复核] 第 {page_idx} 页 OCR 置信度 {avg_conf:.2f} < {ocr_confidence_threshold}\n\n"
                        + ocr_md
                    )
                else:
                    route_label = f"scanned_rapidocr({avg_conf:.2f})"
                page_results.append(PdfPageResult(page_idx, route_label, ocr_md, avg_conf))

    body = "\n\n".join(f"<!-- page: {r.page_no} | route: {r.route} -->\n\n{r.markdown}" for r in page_results)
    return body, citation_eligible, [r.route for r in page_results]


# ---------------------------------------------------------------------------
# 5. 超长表格感知切块：按行切分，超过 max_chars 时另起新 chunk 并自动重拼表头
# ---------------------------------------------------------------------------
def _is_table_line(line: str) -> bool:
    s = line.strip()
    return s.startswith("|") and s.endswith("|")


def _split_table_block(table_lines: list[str], prefix: str, max_chars: int) -> list[str]:
    """将单个 Markdown 表格按行切分，每块自动保留表头两行。"""
    if len(table_lines) <= 2:
        return ["\n".join(table_lines)]

    header = table_lines[:2]
    data_rows = table_lines[2:]
    header_text = "\n".join(header)
    sep = "\n\n" if prefix else ""

    chunks_body: list[str] = []
    current_rows: list[str] = []

    for row in data_rows:
        candidate = "\n".join([*header, *current_rows, row])
        full_len = len(prefix) + len(sep) + len(candidate)
        if full_len > max_chars and current_rows:
            chunks_body.append("\n".join([*header, *current_rows]))
            current_rows = [row]
        else:
            current_rows.append(row)

    if current_rows:
        chunks_body.append("\n".join([*header, *current_rows]))
    elif not chunks_body:
        chunks_body.append(header_text)

    return chunks_body


def split_markdown_table_aware(
    document_id: str,
    content: str,
    max_chars: int = 260,
) -> list[dict]:
    """
    表格感知切块 MVP：
    - 按 ## / ### 划分章节
    - 识别连续 Markdown 表格块，超长时按行切分并在每个新 chunk 顶部重拼表头
    """
    chunks: list[dict] = []
    current_chapter = ""
    current_section = ""
    buffer_lines: list[str] = []

    def _emit_chunk(body_text: str) -> None:
        heading = "\n".join(h for h in (current_chapter, current_section) if h)
        sep = "\n\n" if heading else ""
        chunks.append(
            {
                "chunk_id": f"{document_id}:chunk:{len(chunks)}",
                "chapter_id": current_chapter,
                "section_id": current_section,
                "content": f"{heading}{sep}{body_text}",
            }
        )

    def _flush() -> None:
        if not buffer_lines:
            return
        heading = "\n".join(h for h in (current_chapter, current_section) if h)

        # 将章节内内容拆成「普通段落段」和「表格段」
        segments: list[tuple[str, list[str]]] = []
        idx = 0
        while idx < len(buffer_lines):
            if _is_table_line(buffer_lines[idx]):
                t_lines = []
                while idx < len(buffer_lines) and _is_table_line(buffer_lines[idx]):
                    t_lines.append(buffer_lines[idx])
                    idx += 1
                segments.append(("table", t_lines))
            else:
                p_lines = []
                while idx < len(buffer_lines) and not _is_table_line(buffer_lines[idx]):
                    p_lines.append(buffer_lines[idx])
                    idx += 1
                text = "\n".join(p_lines).strip()
                if text:
                    segments.append(("text", [text]))

        for kind, seg_lines in segments:
            if kind == "table":
                for t_body in _split_table_block(seg_lines, heading, max_chars):
                    _emit_chunk(t_body)
            else:
                _emit_chunk(seg_lines[0])

    # 跳过 Front Matter
    body_only = re.sub(r"\A---\s*\n.*?\n---(?:\s*\n|$)", "", content, flags=re.DOTALL)
    for line in body_only.splitlines():
        s = line.strip()
        if s.startswith("### "):
            _flush()
            current_section = s[4:]
            buffer_lines = []
        elif s.startswith("## "):
            _flush()
            current_chapter = s[3:]
            current_section = ""
            buffer_lines = []
        elif s.startswith("# "):
            continue
        elif current_chapter:
            buffer_lines.append(line)

    _flush()
    return chunks


def wrap_frontmatter(
    doc_id: str,
    applicable_product: str,
    source_path: str,
    citation_eligible: bool = True,
) -> str:
    return "\n".join(
        [
            "---",
            f"document_id: {doc_id}",
            "document_type: inspection_acceptance_manual",
            "status: current",
            f"citation_eligible: {'true' if citation_eligible else 'false'}",
            f"applicable_product: {applicable_product}",
            f"source_file: {source_path}",
            "---",
        ]
    )


def main() -> None:
    out_dir = BASE_DIR / "data" / "staging_mvp_v2"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. 验证复杂合并单元格 Word（多级表头纯规则扁平化）
    complex_word = BASE_DIR / "data" / "raw_docs" / "HX-QIM-COMPLEX-TABLE-DEMO.docx"
    if complex_word.exists():
        body, route = convert_word_with_routing(complex_word)
        md = wrap_frontmatter(complex_word.stem, "demo-product", complex_word.relative_to(BASE_DIR).as_posix()) + "\n\n" + body + "\n"
        (out_dir / f"{complex_word.stem}.md").write_text(md, encoding="utf-8")
        print(f"=== [1] Word 合并单元格扁平化 (route={route}) ===")
        print(body)

    # 2. 验证 HTML 解析（含页眉页脚清理 + 伪标题正则 + 自动列表 + rowspan/colspan 表格）
    sample_html = """
    <html><body>
      <div title="header">受控文件 禁止外传 第1页</div>
      <h1>不锈钢阀门检验规范</h1>
      <p>第 1 章 适用范围</p>
      <p>如第 1 章所示，本规范适用于碳钢及不锈钢阀门检验。</p>
      <ol>
        <li>核对炉批号与材质证明一致；</li>
        <li>确认探头在校准有效期内。</li>
      </ol>
      <p>2.1、 表面缺陷验收表</p>
      <table>
        <tr><th rowspan="2">缺陷类型</th><th colspan="2">允许上限</th><th rowspan="2">判定规则</th></tr>
        <tr><th>密封面</th><th>非密封面</th></tr>
        <tr><td rowspan="2">气孔</td><td>不允许（0 mm）</td><td>直径 ≤ 0.30 mm</td><td>按区域分别判定</td></tr>
        <tr><td>不允许（0 mm）</td><td>直径 ≤ 0.50 mm</td><td>仅适用于返修后</td></tr>
        <tr><td>裂纹</td><td>不允许</td><td>不允许</td><td>直接报废</td></tr>
        <tr><td>划伤</td><td>不允许</td><td>深度 ≤ 0.05 mm</td><td>超差降级</td></tr>
      </table>
      <div title="footer">第 1 页 共 1 页</div>
    </body></html>
    """
    html_md = parse_html_to_markdown(sample_html)
    print("\n=== [2] HTML 解析（去页眉页脚 + 伪标题 + 列表 + 合并单元格扁平化）===")
    print(html_md)

    # 3. 验证超长表格按行切分并自动重拼表头（故意把 max_chars 设小到 180 触发切分）
    chunks = split_markdown_table_aware("HX-QIM-HTML-DEMO", html_md, max_chars=180)
    print(f"\n=== [3] 超长表格按行切分验证（max_chars=180，共切出 {len(chunks)} 个 chunk）===")
    for ch in chunks:
        print(f"--- {ch['chunk_id']} ({ch['chapter_id']} / {ch['section_id']}) len={len(ch['content'])} ---")
        print(ch["content"])

    # 4. 验证 PDF 逐页难度分层路由（复杂电子页 -> MinerU / 回退坐标排序）
    sample_pdf = BASE_DIR / "data" / "raw_docs" / "HX-QIM-MVP-PDF-2026.pdf"
    if sample_pdf.exists():
        pdf_body, eligible, routes = convert_pdf_with_routing(sample_pdf)
        pdf_md = wrap_frontmatter(
            sample_pdf.stem,
            "stainless-steel-flange",
            sample_pdf.relative_to(BASE_DIR).as_posix(),
            citation_eligible=eligible,
        ) + "\n\n" + pdf_body + "\n"
        (out_dir / f"{sample_pdf.stem}.md").write_text(pdf_md, encoding="utf-8")
        print(f"\n=== [4] 复杂电子版 PDF 实测 (routes={routes}, citation_eligible={eligible}) ===")
        print(pdf_body)

    # 5. 验证纯图片扫描件 PDF（PyMuPDF 200 DPI + RapidOCR 真实识别）
    scanned_pdf = BASE_DIR / "data" / "raw_docs" / "HX-QIM-MVP-SCANNED-2026.pdf"
    if scanned_pdf.exists():
        scan_body, scan_eligible, scan_routes = convert_pdf_with_routing(scanned_pdf)
        scan_md = wrap_frontmatter(
            scanned_pdf.stem,
            "stainless-steel-flange",
            scanned_pdf.relative_to(BASE_DIR).as_posix(),
            citation_eligible=scan_eligible,
        ) + "\n\n" + scan_body + "\n"
        (out_dir / f"{scanned_pdf.stem}.md").write_text(scan_md, encoding="utf-8")
        print(f"\n=== [5] 扫描件 PDF 实测 (routes={scan_routes}, citation_eligible={scan_eligible}) ===")
        print(scan_body)


if __name__ == "__main__":
    main()
