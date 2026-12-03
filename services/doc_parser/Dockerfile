FROM python:3.11-slim

WORKDIR /opt/doc-parser

# 安装 LibreOffice（用于含自动编号 Word 转 HTML）及基础中文字体
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer \
    fonts-noto-cjk \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# 安装文档解析与 OCR 依赖（与主服务 app 容器完全隔离）
RUN pip install --no-cache-dir \
    fastapi \
    uvicorn[standard] \
    python-multipart \
    python-docx \
    beautifulsoup4 \
    pdfplumber \
    pymupdf \
    rapidocr-onnxruntime \
    mineru

COPY scripts/mvp_doc_pipeline.py /opt/doc-parser/scripts/mvp_doc_pipeline.py
COPY services/doc_parser/app.py /opt/doc-parser/services/doc_parser/app.py

EXPOSE 8001

CMD ["uvicorn", "services.doc_parser.app:app", "--host", "0.0.0.0", "--port", "8001"]
