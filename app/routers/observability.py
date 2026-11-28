from datetime import datetime, timedelta, timezone
import logging
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Request
import httpx


router = APIRouter(prefix="/workbench/observability", tags=["workbench observability"])
logger = logging.getLogger(__name__)
OBSERVATIONS = "/api/public/v2/observations"
FIELDS = "core,basic,io,metadata,usage,model"


class LangfuseReader:
    def __init__(self, settings):
        self.settings = settings

    def client(self):
        return httpx.Client(
            base_url=self.settings.LANGFUSE_BASE_URL,
            auth=(self.settings.LANGFUSE_PUBLIC_KEY, self.settings.LANGFUSE_SECRET_KEY),
            timeout=12, trust_env=False,
        )

    def list(self, params, cursor, page):
        with self.client() as client:
            v4_params = {**params, "fields": "core,basic,metadata", "isRootObservation": "true"}
            if cursor:
                v4_params["cursor"] = cursor
            response = client.get(OBSERVATIONS, params=v4_params)
            if response.status_code == 404:
                response = client.get("/api/public/traces", params={**params, "page": page})
                response.raise_for_status()
                result = response.json()
                return {"traces": [{**row, "traceId": row.get("id"), "startTime": row.get("timestamp")}
                                   for row in result["data"]],
                        "next_page": page + 1 if page < result.get("meta", {}).get("totalPages", 0) else None}
            response.raise_for_status()
            result = response.json()
            return {"traces": result["data"], "next_cursor": result.get("meta", {}).get("cursor")}

    def detail(self, trace_id):
        with self.client() as client:
            observations = []
            params = {"traceId": trace_id, "fields": FIELDS, "limit": 100}
            cursor = None
            for _ in range(5):
                response = client.get(OBSERVATIONS, params=params)
                if response.status_code == 404:
                    return self.legacy_detail(client, trace_id)
                response.raise_for_status()
                result = response.json()
                observations.extend(result["data"])
                cursor = result.get("meta", {}).get("cursor")
                if not cursor:
                    break
                params["cursor"] = cursor
            if not observations:
                raise HTTPException(404, "未找到追踪，刚结束的调用可能仍在同步。")
            scores, score_notice = [], None
            try:
                score_response = client.get("/api/public/v3/scores", params={"traceId": trace_id, "limit": 100})
                score_response.raise_for_status()
                score_data = score_response.json()
                scores = score_data["data"]
                if score_data.get("meta", {}).get("cursor"):
                    score_notice = "仅展示本次追踪的前 100 条评分。"
            except (httpx.HTTPError, ValueError, KeyError):
                score_notice = "Langfuse 评分暂时不可用。"
            return {"trace_id": trace_id, "observations": observations, "scores": scores,
                    "truncated": bool(cursor), "score_notice": score_notice}

    @staticmethod
    def legacy_detail(client, trace_id):
        response = client.get(f"/api/public/traces/{trace_id}")
        if response.status_code == 404:
            raise HTTPException(404, "未找到追踪，刚结束的调用可能仍在同步。")
        response.raise_for_status()
        trace = response.json()
        observations = trace.get("observations") or []
        if observations and isinstance(observations[0], str):
            result = client.get("/api/public/observations", params={"traceId": trace_id, "limit": 100})
            result.raise_for_status()
            observations = result.json()["data"]
        return {"trace_id": trace_id, "trace": trace, "observations": observations, "scores": trace.get("scores") or []}


def read_langfuse(request):
    settings = getattr(request.app.state, "settings", None)
    if settings is None or not (settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY):
        raise HTTPException(503, "服务端尚未配置 Langfuse 项目密钥。")
    return LangfuseReader(settings)


@router.get("/traces")
def trace_list(request: Request, name: str | None = None, session_id: str | None = None,
               from_time: datetime | None = None, to_time: datetime | None = None,
               limit: Annotated[int, Query(ge=1, le=50)] = 25, cursor: str | None = None,
               page: Annotated[int, Query(ge=1)] = 1):
    end = to_time or datetime.now(timezone.utc)
    if from_time and from_time.tzinfo is None or end.tzinfo is None:
        raise HTTPException(422, "请提供带时区的日期时间")
    start = from_time or end - timedelta(days=14)
    if start >= end:
        raise HTTPException(422, "开始时间须早于结束时间")
    params = {"fromStartTime": start.isoformat(), "toStartTime": end.isoformat(), "limit": limit}
    if name:
        params["name"] = name
    if session_id:
        params["sessionId"] = session_id
    try:
        result = read_langfuse(request).list(params, cursor, page)
        from app.trace_samples import sample_store
        store = sample_store(request)
        unique = {}
        for row in result["traces"]:
            trace_id = row.get("traceId") or row.get("id")
            if trace_id in unique:
                continue
            saved = store.get(trace_id)
            if saved:
                execution = saved["execution"]
                row["execution"] = execution
                row["in_dataset"] = bool(saved["curated"])
                row["input_summary"] = execution["input"].get("messages", [{}])[-1].get("content", "") if execution["input"].get("messages") else execution["input"].get("event_id", "")
                row["execution_source"] = execution["source"]
            else:
                row["execution_source"] = (row.get("metadata") or {}).get("execution_source", "historical")
            unique[trace_id] = row
        result["traces"] = list(unique.values())
        return result
    except (httpx.HTTPError, ValueError, KeyError):
        logger.warning("Could not read Langfuse trace list", exc_info=True)
        raise HTTPException(502, "无法读取 Langfuse 追踪列表，请检查服务和项目配置。") from None


@router.get("/traces/{trace_id}")
def trace_detail(trace_id: Annotated[str, Path(pattern=r"^[A-Fa-f0-9]{32}$")], request: Request):
    try:
        return read_langfuse(request).detail(trace_id.lower())
    except (httpx.HTTPError, ValueError, KeyError):
        logger.warning("Could not read Langfuse trace details", exc_info=True)
        raise HTTPException(502, "无法读取 Langfuse 追踪详情，请检查服务和项目配置。") from None
