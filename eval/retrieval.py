import argparse
import asyncio
import json
import math
import re
from pathlib import Path
from statistics import median
from time import perf_counter

from app.rag.retriever import search_knowledge_base, settings


STRATEGIES = ("vector", "bm25", "hybrid", "hybrid_rerank")
LABELS = ("向量", "BM25", "Hybrid", "Hybrid + Rerank")


def evidence_rank(case: dict, hits: list[dict]) -> int | None:
    for rank, hit in enumerate(hits, start=1):
        metadata = hit["metadata"]
        heading = metadata["section_id"] or metadata["chapter_id"]
        section = re.match(r"(?:第\s*)?([0-9]+(?:\.[0-9]+)*)", heading)
        if (metadata["document_id"] == case["expect_doc"] and section
                and section[1] == case["expect_section"]
                and all(term in hit["text"] for term in case["expect_text"])):
            return rank
    return None


async def run(cases: list[dict], on_progress=None) -> tuple[list[dict], dict[str, list[float]]]:
    async def retrieve(case, strategy):
        return await search_knowledge_base(
            case["query"], case["mode"], top_k=5, strategy=strategy,
            manual_family=case["manual_family"],
        )

    for strategy in STRATEGIES:
        await retrieve(cases[0], strategy)

    rows = []
    latencies = {strategy: [] for strategy in STRATEGIES}
    for i, case in enumerate(cases, start=1):
        ranks = {}
        for strategy in STRATEGIES:
            start = perf_counter()
            result = await retrieve(case, strategy)
            latencies[strategy].append((perf_counter() - start) * 1000)
            ranks[strategy] = evidence_rank(case, result["top_k_chunks"])
        rows.append({**case, "ranks": ranks})
        if on_progress is not None:
            on_progress(i, rows[-1])
        else:
            print(f"{i}/{len(cases)} {case['query']}: {list(ranks.values())}", flush=True)
    return rows, latencies


def report(rows: list[dict], latencies: dict[str, list[float]], cases_path: Path) -> str:
    def hit_rate(strategy, cases):
        hits = sum(case["ranks"][strategy] is not None for case in cases)
        return f"{hits}/{len(cases)} ({hits / len(cases):.1%})" if cases else "—"

    lines = [
        "# 四路检索对比", "",
        f"使用 `{cases_path.as_posix()}` 中的 {len(rows)} 条用例。各策略返回前 5 条。"
        "命中要求同一文档块满足文档 ID、章节编号和全部证据关键词。"
        "MRR@5 对首个证据命中取排名倒数，未命中记 0。", "",
        f"Hybrid 使用两路各 10 条候选。Hybrid + Rerank 使用两路各 {settings.RERANK_CANDIDATE_K} 条，"
        f"融合去重后最多对 {settings.RERANK_CANDIDATE_K} 个块使用 `{settings.RERANK_MODEL_NAME}` 在 CPU 上打分。"
        "两条混合策略均保留编号精确命中。延迟为预热后串行调用的检索耗时。", "",
        f"| 指标 | {' | '.join(LABELS)} |", "| --- | ---: | ---: | ---: | ---: |",
        f"| Hit Rate@5 | {' | '.join(hit_rate(strategy, rows) for strategy in STRATEGIES)} |",
    ]
    mrr = [sum(1 / row["ranks"][strategy] for row in rows if row["ranks"][strategy]) / len(rows)
           for strategy in STRATEGIES]
    lines.append(f"| MRR@5 | {' | '.join(f'{score:.4f}' for score in mrr)} |")
    for label, category in (("编号题", "案例事实"), ("流程题", "流程条款"), ("数值题", "数值条款")):
        subset = [row for row in rows if row["type"] == category]
        lines.append(f"| {label} Hit@5 | {' | '.join(hit_rate(s, subset) for s in STRATEGIES)} |")
    p50 = [median(latencies[s]) for s in STRATEGIES]
    p95 = [sorted(latencies[s])[math.ceil(0.95 * len(rows)) - 1] for s in STRATEGIES]
    lines.extend([
        f"| P50 延迟（ms） | {' | '.join(f'{ms:.0f}' for ms in p50)} |",
        f"| P95 延迟（ms） | {' | '.join(f'{ms:.0f}' for ms in p95)} |", "",
        "## 逐题首个证据块名次", "",
        f"| 序号 | 查询 | {' | '.join(LABELS)} |", "| ---: | --- | ---: | ---: | ---: | ---: |",
    ])
    for i, row in enumerate(rows, start=1):
        ranks = " | ".join(str(row["ranks"][strategy] or "—") for strategy in STRATEGIES)
        query = row["query"].replace("|", r"\|")
        lines.append(f"| {i} | {query} | {ranks} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="Compare four retrieval strategies on labeled evidence.")
    parser.add_argument("--cases", type=Path, default=Path("eval/retrieval_cases.jsonl"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cases = [json.loads(line) for line in args.cases.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not cases:
        parser.error("the case file must contain at least one case")
    rows, latencies = asyncio.run(run(cases))
    args.output.write_text(report(rows, latencies, args.cases), encoding="utf-8")


if __name__ == "__main__":
    main()
