# Hybrid Rerank Implementation Plan

**Goal** Add CrossEncoder reranking and compare all four retrieval strategies on the same 30 cases.

**Architecture** Preserve hybrid RRF as a baseline. For `hybrid_rerank`, build a 20-chunk pool, score it on CPU, preserve exact-ID priority, and return five hits through the normal Agent tool.

- [x] Add a regression test for candidates outside the existing five-result cutoff and for exact-ID priority after model scoring.
- [x] Add the CPU reranker and strategy setting. Verify the default through real Agent tool dispatch and run all 42 unit tests.
- [x] Run the four strategies against the real index and model and record evidence ranks and latency in `eval/retrieval-results-2026-11-25.md`.
