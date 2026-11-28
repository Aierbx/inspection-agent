FROM python:3.11-slim AS dependencies
ENV VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH
RUN python -m venv "$VIRTUAL_ENV"
WORKDIR /build
COPY requirements.txt .
ARG TORCH_VERSION=2.15.0
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --index-url https://download.pytorch.org/whl/cpu "torch==${TORCH_VERSION}" && \
    pip install -r requirements.txt

FROM dependencies AS models
COPY docker/bundle_models.py .
RUN --mount=type=bind,from=model_source,target=/model-source \
    python bundle_models.py /model-source /opt/models

FROM python:3.11-slim AS runtime
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    EMBEDDING_MODEL_DIR=/opt/models \
    HF_HUB_OFFLINE=1
WORKDIR /opt/inspection
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libstdc++6 && \
    rm -rf /var/lib/apt/lists/* && mkdir -p /opt/inspection/data /opt/inspection/eval/reports
COPY --from=dependencies /opt/venv /opt/venv
COPY --from=models /opt/models /opt/models
COPY app ./app
COPY eval ./eval
COPY scripts/seed_data.py ./scripts/seed_data.py
EXPOSE 8000
CMD ["sh", "-c", "python -m scripts.seed_data && exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8000"]
