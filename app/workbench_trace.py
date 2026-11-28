import json


def decode(value):
    for _ in range(4):
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value)
        except ValueError:
            break
    return value


def historic_execution(detail):
    observations = detail.get("observations", [])
    ids = {row["id"] for row in observations}
    root = next((row for row in observations if row.get("parentObservationId") not in ids), {})
    generations = sorted((r for r in observations if r.get("type") == "GENERATION"), key=lambda r: r.get("startTime", ""))
    messages = decode(root.get("input"))
    if not isinstance(messages, list) and generations:
        messages = decode(generations[0].get("input"))
    messages = [m for m in (messages if isinstance(messages, list) else [])
                if m.get("role") in {"user", "assistant"} and isinstance(m.get("content"), str)]
    output = decode(root.get("output"))
    if not isinstance(output, str) and generations:
        output = decode(generations[-1].get("output"))
    if isinstance(output, dict):
        output = output.get("content") or output.get("draft") or ""
    missing = []
    if not messages:
        missing.append("历史记录缺少可独立重放的用户输入")
    if not output:
        missing.append("历史记录缺少最终回答")
    if (root.get("metadata") or {}).get("report_id") or str(root.get("name", "")).startswith("report"):
        missing.append("历史报告记录缺少独立版本快照，请重新执行后收录")
    return {"kind": "chat", "input": {"messages": messages}, "missing": missing,
            "actual": {"http_status": 200, "response_valid": bool(output), "text": output or "",
                       "trace_id": detail["trace_id"]}, "source": "historical", "created_at": root.get("startTime")}
