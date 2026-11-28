import asyncio
import json
import logging
from datetime import datetime, timezone
from time import perf_counter

from app.trace_samples import TraceSamples
from app.report_store import ReportStore
from app.session_store import load_history
from app.chat_tracing import executed_tool_names


class ExecutionCapture:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        paths = {"/chat": "chat", "/chat/stream": "stream", "/report/generate": "report", "/report/refine": "refine"}
        if scope["type"] != "http" or scope.get("method") != "POST" or scope["path"] not in paths:
            return await self.app(scope, receive, send)
        request_body = bytearray()
        response_body = bytearray()
        status = 500
        started = perf_counter()
        captured_at = datetime.now(timezone.utc).isoformat()
        original = None
        context = None
        history = []
        settings = getattr(scope["app"].state, "settings", None)
        if settings is None or not hasattr(settings, "SESSION_DB_PATH"):
            return await self.app(scope, receive, send)

        async def read():
            nonlocal original, context, history
            message = await receive()
            if message["type"] == "http.request":
                request_body.extend(message.get("body", b""))
                if not message.get("more_body"):
                    try:
                        original = json.loads(request_body)
                        store = ReportStore(settings.SESSION_DB_PATH)
                        report_id = original.get("report_id") or (original.get("session_id") if paths[scope["path"]] == "refine" else None)
                        if report_id:
                            saved = await asyncio.to_thread(store.latest, report_id)
                            if saved:
                                detection, latest, _ = saved
                                versions = []
                                for number in range(1, latest.version + 1):
                                    version = await asyncio.to_thread(store.version, report_id, number)
                                    versions.append(version.model_dump(mode="json"))
                                context = {"detection": detection.model_dump(mode="json"), "versions": versions}
                        if scope["path"] in {"/chat", "/chat/stream"} and original.get("session_id"):
                            history = await asyncio.to_thread(load_history, original["session_id"])
                    except (ValueError, KeyError):
                        pass
            return message

        async def write(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                response_body.extend(message.get("body", b""))
            await send(message)

        tool_names = []
        token = executed_tool_names.set(tool_names)
        try:
            await self.app(scope, read, write)
        finally:
            executed_tool_names.reset(token)
            if original:
                try:
                    events = [json.loads(line[5:]) for line in response_body.decode().splitlines() if line.startswith("data:")]
                    result = json.loads(response_body) if not events else {}
                    trace_id = result.get("trace_id") or next((e["trace_id"] for e in events if e.get("trace_id")), None)
                    if trace_id:
                        text = result.get("reply", result.get("draft", ""))
                        if events:
                            parts = []
                            for event in events:
                                if event["type"] == "step":
                                    parts = []
                                if event["type"] == "delta":
                                    parts.append(event.get("text", ""))
                            text = "".join(parts)
                        payload = dict(original)
                        payload.pop("request_id", None)
                        if scope["path"] in {"/chat", "/chat/stream"}:
                            payload.pop("session_id", None)
                            payload["messages"] = [m for m in history if m.get("role") in {"user", "assistant"} and isinstance(m.get("content"), str)] + payload["messages"]
                        actual = {"http_status": status, "response_valid": status < 400 and bool(text),
                                  "text": text, "trace_id": trace_id, "body": result,
                                  "duration_ms": (perf_counter() - started) * 1000}
                        if "draft" in result:
                            actual.update({k: result[k] for k in ("status", "citations", "defect_judgments")})
                        done = next((e for e in reversed(events) if e["type"] == "done"), {})
                        if events:
                            actual.update(stream_done=bool(done), steps=done.get("steps"),
                                          metrics=done.get("metrics", {}), retrieved_sources=done.get("citations", []))
                        record = {"kind": paths[scope["path"]], "input": payload, "actual": actual,
                                  "created_at": captured_at, "report_context": context,
                                  "tools": tool_names,
                                  "source": dict(scope["headers"]).get(b"x-execution-source", b"user").decode(),
                                  "missing": []}
                        update = result.get("report_updated") or next((e for e in events if e["type"] == "report_updated"), None)
                        if update:
                            final = await asyncio.to_thread(ReportStore(settings.SESSION_DB_PATH).version,
                                                            update["report_id"], update["version_id"])
                            if final:
                                record["final_report"] = final.model_dump(mode="json")
                        if any(e["type"] == "done" and e.get("status") == "cancelled" for e in events):
                            record["cancelled"] = True
                        if (payload.get("report_id") or record["kind"] == "refine") and not context:
                            record["missing"].append("报告版本快照缺失")
                        await asyncio.to_thread(TraceSamples(settings.SESSION_DB_PATH).record, trace_id, record)
                except Exception:
                    logging.getLogger(__name__).exception("Could not persist execution snapshot")
