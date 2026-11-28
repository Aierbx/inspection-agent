import argparse
import asyncio
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from time import perf_counter
from uuid import uuid4

import httpx


SCENARIOS = ("chat", "retrieval", "report")
DEFAULT_WAVES = {1: 3, 5: 2, 10: 2}
QUESTIONS = {
    "chat": "不用查询知识库。请用两句话解释检测报告中的置信度和复检有什么不同。",
    "retrieval": "请实际调用知识库检索工具，用编号 W-21 查询现行检验记录中的处置结果，简短说明来源和结论。",
}


def now():
    return datetime.now(timezone.utc).isoformat()


def nearest_rank(values, quantile):
    ordered = sorted(values)
    return ordered[math.ceil(len(ordered) * quantile) - 1] if ordered else None


def stats(values):
    values = [value for value in values if value is not None]
    return {"n": len(values), "p50": round(median(values), 2) if values else None,
            "p95": round(nearest_rank(values, 0.95), 2) if values else None}


def milliseconds(observation):
    if isinstance(observation.get("latency"), (int, float)):
        return max(0, observation["latency"] * 1000)
    if observation.get("startTime") and observation.get("endTime"):
        start = datetime.fromisoformat(observation["startTime"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(observation["endTime"].replace("Z", "+00:00"))
        return max(0, (end - start).total_seconds() * 1000)
    return None


def trace_metrics(observations):
    generations = [row for row in observations if row.get("type") == "GENERATION"]
    retrievals = [row for row in observations if row.get("name") == "search_knowledge_base_tool"]
    usages = [(row.get("usageDetails") or row.get("usage") or {}) for row in generations]
    known = bool(usages) and all(isinstance(usage.get(key), int) for usage in usages for key in ("input", "output"))
    model_times = [milliseconds(row) for row in generations]
    retrieval_times = [milliseconds(row) for row in retrievals]
    return {
        "llm_calls": len(generations),
        "retrieval_calls": len(retrievals),
        "model_ms": round(sum(model_times), 2) if generations and all(t is not None for t in model_times) else None,
        "retrieval_ms": round(sum(retrieval_times), 2) if all(t is not None for t in retrieval_times) else None,
        "input_tokens": sum(usage["input"] for usage in usages) if known else None,
        "output_tokens": sum(usage["output"] for usage in usages) if known else None,
        "observed_429": any("429" in (row.get("statusMessage") or "") or
                            (row.get("metadata") or {}).get("error_type") == "RateLimitError"
                            for row in observations if isinstance(row.get("metadata") or {}, dict)),
        "failed_retrieval_calls": sum(row.get("level") == "ERROR" for row in retrievals),
    }


async def send(client, scenario, request_number, detection):
    started = perf_counter()
    sample = {"scenario": scenario, "number": request_number, "started_at": now(), "status": None,
              "ttft_ms": None, "trace_id": None, "error": None}
    try:
        if scenario == "report":
            payload = {**detection, "event_id": f"LOAD-{uuid4().hex[:12]}"}
            response = await client.post("/report/generate", json=payload)
            sample["status"] = response.status_code
            if response.is_success:
                report = response.json()
                sample.update(trace_id=report.get("trace_id"), report_status=report.get("status"))
                if not (report.get("draft") and report.get("session_id") and report.get("version") == 1):
                    sample["error"] = "invalid_report"
        else:
            payload = {"messages": [{"role": "user", "content": QUESTIONS[scenario]}], "request_id": uuid4().hex}
            async with client.stream("POST", "/chat/stream?strategy=A", json=payload) as response:
                sample["status"] = response.status_code
                if response.is_success:
                    completed = False
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        event = json.loads(line[5:])
                        if event["type"] == "session":
                            sample["trace_id"] = event.get("trace_id")
                        elif event["type"] == "delta" and event.get("text", "").strip() and sample["ttft_ms"] is None:
                            sample["ttft_ms"] = round((perf_counter() - started) * 1000, 2)
                        elif event["type"] == "error":
                            sample["error"] = "sse_error"
                            sample["sse_message"] = event.get("message")
                        elif event["type"] == "done":
                            completed = True
                            sample["server_ttft_ms"] = (event.get("metrics") or {}).get("server_ttft_ms")
                            sample["retrieved_chunks"] = len(event.get("citations") or [])
                    if not sample["error"] and (not completed or sample["ttft_ms"] is None):
                        sample["error"] = "missing_done_or_text"
                    if not sample["error"] and scenario == "retrieval" and not sample["retrieved_chunks"]:
                        sample["error"] = "missing_retrieval_evidence"
        if sample["status"] >= 400:
            sample["error"] = f"http_{sample['status']}"
    except (httpx.HTTPError, ValueError, KeyError) as error:
        sample["error"] = type(error).__name__
    sample["duration_ms"] = round((perf_counter() - started) * 1000, 2)
    return sample


async def enrich_trace(client, sample, semaphore):
    if not sample["trace_id"]:
        return
    async with semaphore:
        for delay in (0, 2, 5):
            await asyncio.sleep(delay)
            try:
                response = await client.get(f"/workbench/observability/traces/{sample['trace_id']}", timeout=12)
                if response.is_success and (observations := response.json().get("observations")):
                    sample["trace"] = trace_metrics(observations)
                    return
            except (httpx.HTTPError, ValueError):
                continue


def summarize(group, input_price, output_price):
    samples = group["samples"]
    passed = [sample for sample in samples if not sample["error"]]
    traces = [sample["trace"] for sample in passed if "trace" in sample]
    usage = [trace for trace in traces if trace["input_tokens"] is not None]
    unit = None
    if usage:
        unit = sum(trace["input_tokens"] * input_price + trace["output_tokens"] * output_price for trace in usage)
        unit = round(unit / len(usage) / 1000, 4)
    return {
        "requests": len(samples), "passed": len(passed), "errors": dict(Counter(s["error"] for s in samples if s["error"])),
        "ttft_ms": stats(sample["ttft_ms"] for sample in passed),
        "duration_ms": stats(sample["duration_ms"] for sample in passed),
        "model_ms": stats(trace["model_ms"] for trace in traces),
        "retrieval_ms": stats(trace["retrieval_ms"] for trace in traces if trace["retrieval_calls"]),
        "model_calls": stats(trace["llm_calls"] for trace in traces),
        "usage_coverage": len(usage), "trace_coverage": len(traces), "usd_per_1000_no_cache": unit,
        "observed_429": sum(sample["status"] == 429 or sample.get("trace", {}).get("observed_429", False)
                            for sample in samples),
        "requests_per_second": round(len(passed) / group["active_seconds"], 3),
    }


async def run(args):
    detection = json.loads(args.detection.read_text(encoding="utf-8").splitlines()[0])["input"]["detection"]
    output = {"base_url": args.url, "started_at": now(), "strategy": "A", "warmup": [], "groups": [],
              "pricing_usd_per_million": {"input_no_cache": args.input_price, "output": args.output_price}}
    timeout = httpx.Timeout(args.timeout, connect=10)
    limits = httpx.Limits(max_connections=max(DEFAULT_WAVES), max_keepalive_connections=max(DEFAULT_WAVES))
    async with httpx.AsyncClient(base_url=args.url, timeout=timeout, limits=limits, trust_env=False) as client:
        for scenario in SCENARIOS:
            sample = await send(client, scenario, 0, detection)
            output["warmup"].append(sample)
            print(f"warmup {scenario}: {sample['error'] or 'OK'}", flush=True)
        for concurrency, waves in DEFAULT_WAVES.items():
            for scenario in SCENARIOS:
                group = {"scenario": scenario, "concurrency": concurrency, "samples": [], "active_seconds": 0}
                print(f"running {scenario} concurrency={concurrency} requests={concurrency * waves}", flush=True)
                for wave in range(waves):
                    started = perf_counter()
                    samples = await asyncio.gather(*(send(client, scenario, wave * concurrency + i + 1, detection)
                                                     for i in range(concurrency)))
                    group["active_seconds"] += perf_counter() - started
                    group["samples"].extend(samples)
                output["groups"].append(group)
                print(f"finished {scenario} concurrency={concurrency}: "
                      f"{sum(not row['error'] for row in group['samples'])}/{len(group['samples'])} OK", flush=True)
                save(args.out, output)
        print("collecting Langfuse observations", flush=True)
        semaphore = asyncio.Semaphore(4)
        await asyncio.gather(*(enrich_trace(client, sample, semaphore)
                               for group in output["groups"] for sample in group["samples"]))
    for group in output["groups"]:
        group["summary"] = summarize(group, args.input_price, args.output_price)
    output["completed_at"] = now()
    save(args.out, output)


def save(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Exercise a separate inspection-agent instance at concurrency 1, 5 and 10.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--detection", type=Path, default=Path("eval/canvas_chat_cases.jsonl"))
    parser.add_argument("--timeout", type=float, default=150)
    parser.add_argument("--input-price", type=float, required=True, help="USD per million uncached input tokens")
    parser.add_argument("--output-price", type=float, required=True, help="USD per million output tokens")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
