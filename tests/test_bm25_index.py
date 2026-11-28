import pickle
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

import jieba
from rank_bm25 import BM25Okapi

from app.agent import tools
from app.rag.bm25_index import BM25Index
from app.rag import retriever


class BM25IdentifierTests(TestCase):
    def test_tokenize_keeps_identifiers_whole_in_chinese_text(self):
        self.assertEqual(
            BM25Index._tokenize("检查W-21、CW-3A-207、HX-QIM-PIPE-2025、A-4.2"),
            ["检查", "w-21", "、", "cw-3a-207", "、", "hx-qim-pipe-2025", "、", "a-4.2"],
        )

    def test_search_matches_complete_identifier_case_insensitively(self):
        index = BM25Index()
        index.build([
            {"text": "W-210", "metadata": {}},
            {"text": "P-21", "metadata": {}},
            {"text": "w-21", "metadata": {}},
        ])

        self.assertEqual([hit["text"] for hit in index.search("W-21")], ["w-21"])

    def test_loading_legacy_index_retokenizes_stored_chunks(self):
        chunks = [{"text": "W-21", "metadata": {}}]
        old_model = BM25Okapi([jieba.lcut("w-21")])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bm25_index.pkl"
            path.write_bytes(pickle.dumps({"chunks": chunks, "model": old_model}))

            index = BM25Index.load(path)

        self.assertEqual(index.model.doc_freqs, [{"w-21": 1}])
        self.assertEqual([hit["text"] for hit in index.search("W-21")], ["W-21"])


class HybridIdentifierTests(IsolatedAsyncioTestCase):
    async def test_tool_dispatch_applies_configured_strategy_and_accepts_explicit_override(self):
        arguments = {"query": "W-21", "mode": "current"}
        with patch.object(tools, "search_knowledge_base", return_value={"success": True}) as search, \
             patch.object(tools.settings, "RETRIEVE_STRATEGY", "hybrid_rerank"):
            await tools.dispatch_tool("search_knowledge_base_tool", arguments)
            search.assert_awaited_once_with("W-21", "current", 5, strategy="hybrid_rerank")
            search.reset_mock()
            await tools.dispatch_tool("search_knowledge_base_tool", {**arguments, "strategy": "hybrid"})
            search.assert_awaited_once_with("W-21", "current", 5, strategy="hybrid")

    async def test_rerank_scores_twenty_unique_candidates_and_keeps_exact_match(self):
        index = BM25Index()
        index.build([
            {"chunk_id": str(i), "text": "W-21" if i == 0 else "inspection",
             "metadata": {"citation_eligible": True}}
            for i in range(20)
        ])
        collection = Mock()
        collection.query.return_value = {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}

        def score(query, hits, **kwargs):
            self.assertEqual(query, "W-21 inspection")
            self.assertEqual(len({hit["chunk_id"] for hit in hits}), 20)
            return [dict(hit, rerank_score=float(hit["chunk_id"]))
                    for hit in sorted(hits, key=lambda hit: int(hit["chunk_id"]), reverse=True)]

        with patch.object(retriever, "create_embeddings", return_value=[[1.0]]), \
             patch.object(retriever, "get_or_create_collection", return_value=collection), \
             patch.object(BM25Index, "load", return_value=index), \
             patch.object(retriever, "rerank_chunks", side_effect=score):
            result = await retriever.search_knowledge_base("W-21 inspection", "current", strategy="hybrid_rerank")

        self.assertEqual([hit["chunk_id"] for hit in result["top_k_chunks"]], ["0", "19", "18", "17", "16"])

    async def test_hybrid_reserves_slot_for_exact_hit_outside_both_candidate_lists(self):
        def chunk(chunk_id, text, eligible=True, family="PIPE"):
            return {
                "chunk_id": chunk_id,
                "text": text,
                "metadata": {
                    "source_path": "report.md", "chapter_id": "2", "section_id": "2",
                    "version_status": "current", "citation_eligible": eligible,
                    "manual_family": family,
                },
            }

        words = "alpha bravo charlie delta"
        distractors = [chunk(str(i), f"W-210 {words}") for i in range(10)]
        index = BM25Index()
        index.build([
            *distractors,
            chunk("exact", "w-21 filler filler filler filler"),
            chunk("archived", f"W-21 {words}", eligible=False),
            chunk("other-family", f"W-21 {words}", family="CAST"),
            *(chunk(f"filler-{i}", "filler") for i in range(100)),
        ])
        query = f"W-21 {words}"
        scope = {"citation_eligible": True, "manual_family": "PIPE"}
        self.assertNotIn("exact", [hit["chunk_id"] for hit in index.search(query, 10, scope)])
        collection = Mock()
        collection.query.return_value = {
            "ids": [[hit["chunk_id"] for hit in distractors]],
            "documents": [[hit["text"] for hit in distractors]],
            "metadatas": [[hit["metadata"] for hit in distractors]],
            "distances": [[0.1] * len(distractors)],
        }
        with patch.object(retriever, "create_embeddings", return_value=[[1.0]]), \
             patch.object(retriever, "get_or_create_collection", return_value=collection), \
             patch.object(BM25Index, "load", return_value=index):
            result = await retriever.search_knowledge_base(query, "current", manual_family="PIPE")

        self.assertEqual([hit["chunk_id"] for hit in result["top_k_chunks"]], ["exact", "0", "1", "2", "3"])
