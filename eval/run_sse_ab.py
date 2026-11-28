"""Compare SSE strategies through the FastAPI route using paired requests."""

import argparse
import json
import random
from pathlib import Path
from statistics import median
from time import perf_counter
import httpx
import numpy as np
from scipy.stats import permutation_test


def measure(client, case, strategy):
    started = perf_counter()
    first_delta = None
    done = None
    with client.stream(
        "POST", "/chat/stream", params={"strategy": strategy}, json=case["input"]
    ) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            event = json.loads(line[6:])
            if event["type"] == "delta" and event.get("text") and first_delta is None:
                first_delta = (perf_counter() - started) * 1000
            elif event["type"] == "done":
                done = event
            elif event["type"] == "error":
                raise RuntimeError(event.get("message", "SSE error"))
    if done is None or first_delta is None:
        raise RuntimeError("Missing delta or done event")
    return {**done["metrics"], "client_ttft_ms": first_delta, "steps": done["steps"]}


def summarize(pairs):
    results = []
    for scenario in sorted({pair["scenario"] for pair in pairs}):
        for metric in ("client_ttft_ms", "total_tokens", "llm_calls"):
            values = [
                (pair["A"][metric], pair["B"][metric])
                for pair in pairs
                if pair["scenario"] == scenario
                and all(side in pair and pair[side].get(metric) is not None for side in ("A", "B"))
            ]
            if not values:
                continue
            a, b = map(np.asarray, zip(*values))
            difference = b - a
            p = None
            if metric != "llm_calls" and len(values) >= 2:
                p = 1.0 if not np.any(difference) else float(permutation_test(
                    (difference,), np.median, permutation_type="samples", alternative="two-sided",
                    n_resamples=9999, random_state=42,
                ).pvalue)
            results.append({
                "scenario": scenario, "metric": metric, "pairs": len(values),
                "median_A": median(a.tolist()), "median_B": median(b.tolist()),
                "median_B_minus_A": median(difference.tolist()), "p": p,
            })
    tested = sorted((row for row in results if row["p"] is not None), key=lambda row: row["p"])
    adjusted = 0.0
    for index, row in enumerate(tested):
        adjusted = max(adjusted, min(1.0, row["p"] * (len(tested) - index)))
        row["p_holm"] = adjusted
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:9000")
    args = parser.parse_args()
    cases = json.loads(Path(__file__).with_name("sse-ab-cases.json").read_text(encoding="utf-8"))
    rng = random.Random(42)
    pairs = []
    with httpx.Client(base_url=args.base_url, timeout=90, trust_env=False) as client, args.output.open("x", encoding="utf-8") as output:
        operation = client.get("/openapi.json").raise_for_status().json()["paths"]["/chat/stream"]["post"]
        if not any(parameter["name"] == "strategy" for parameter in operation.get("parameters", [])):
            raise SystemExit("The running server has not loaded the A/B strategy parameter.")
        for case in cases:
            order = rng.sample(["A", "B"], 2)
            pair = {"case_id": case["case_id"], "scenario": case["scenario"], "order": order}
            for strategy in order:
                try:
                    pair[strategy] = measure(client, case, strategy)
                except Exception as exc:
                    pair[f"{strategy}_error"] = str(exc) or type(exc).__name__
            print(json.dumps(pair, ensure_ascii=False), file=output, flush=True)
            pairs.append(pair)
    print(json.dumps(summarize(pairs), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
