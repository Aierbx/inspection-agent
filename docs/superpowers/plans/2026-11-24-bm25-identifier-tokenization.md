# BM25 Identifier Tokenization Implementation Plan

**Goal** Preserve inspection identifiers as whole terms in BM25 searches.

**Architecture** `app/rag/tokenize.py` detects identifiers and sends surrounding text through Jieba. `app/rag/bm25_index.py` uses the same tokenizer for corpus and queries, and rebuilds legacy models from their stored chunks on load.

**Tech stack** Python, Jieba, rank-bm25, unittest.

- [x] Add regression coverage in `tests/test_bm25_index.py` for whole terms, near-match exclusion, and loading a legacy index. Run `python -m unittest discover -s tests -p test_bm25_index.py -v` and confirm the original behavior fails.
- [x] Implement shared tokenization and version the persisted BM25 model. Run `python -m unittest discover -s tests -v`.
- [x] Call `app.rag.ingest.rebuild_bm25_index()` against the current local collection. Verify `W-21`, `CW-3A-207`, and `W-21 完整处置` against the rebuilt index.
