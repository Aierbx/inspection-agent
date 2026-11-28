# Exact Identifier Retrieval Implementation Plan

**Goal** Reserve up to two hybrid result positions for complete identifier hits and evaluate the effect on 30 queries.

**Architecture** Share identifier extraction with BM25 tokenization. Select exact hits from scoped BM25 postings using the original query score, then fill the remaining positions from RRF in its existing order.

**Tech stack** Python, Jieba, rank-bm25, Chroma, unittest.

- [x] Reproduce an exact hit missing from the ordinary candidate lists in `tests/test_bm25_index.py`.
- [x] Update `app/rag/tokenize.py`, `app/rag/bm25_index.py`, and `app/rag/retriever.py` and run the regression suite.
- [x] Extend `eval/retrieval_cases.jsonl` from 18 to 30 cases. Compare baseline RRF to exact matching using the same current index and write per-case ranks and aggregate metrics in `eval/retrieval-results-2026-11-24.md`.
