import unittest
from unittest.mock import Mock, patch

from app.rag import ingest, retriever


class HistoricalIndexTests(unittest.IsolatedAsyncioTestCase):
    async def test_product_scope_frontmatter_is_preserved_in_every_indexed_chunk(self):
        for family, product in [('PIPE', 'carbon-steel-pressure-piping-spool'), ('CAST', 'cast-steel-pressure-valve-body')]:
            path = f'data/standards/HX-QIM-{family}-2025.md'
            plan = dict(requires_rebuild=True, all_source_files=[path])
            collection = Mock()
            with patch.object(ingest, 'reset_collection', return_value=collection), patch.object(ingest, 'create_embeddings', side_effect=lambda texts: [[1.0]] * len(texts)):
                manifest = await ingest.apply_change_plan(plan, ingest.create_empty_manifest(), ingest.load_catalog())
            self.assertEqual(manifest['documents'][path]['applicable_product'], product)
            self.assertTrue(all(m['applicable_product'] == product for m in collection.upsert.call_args.kwargs['metadatas']))

    async def test_schema_four_without_product_scope_requires_rebuild(self):
        manifest = ingest.create_empty_manifest()
        manifest['schema'] = 4
        plan = await ingest.build_change_plan([], manifest, ingest.load_catalog())
        self.assertTrue(plan['requires_rebuild'])

    async def test_reset_collection_can_initialize_an_empty_chroma_directory(self):
        client = Mock()
        client.delete_collection.side_effect = ingest.chromadb.errors.NotFoundError("Collection does not exist")
        with patch.object(ingest.chromadb, "PersistentClient", return_value=client):
            self.assertIs(ingest.reset_collection(), client.get_or_create_collection.return_value)

    async def test_archived_manual_is_indexed_without_current_citation_permission(self):
        document = ingest.parse_document(ingest.BASE_DIR / "data/standards/HX-QIM-PIPE-2024.md")
        path = document["source_path"]
        plan = {"requires_rebuild": False, "new_files": [path], "changed_files": [],
                "eligibility_changed_files": [], "deleted_files": []}
        collection = Mock()
        with patch.object(ingest, "get_or_create_collection", return_value=collection), \
             patch.object(ingest, "create_embeddings", side_effect=lambda texts: [[1.0, 0.0]] * len(texts)):
            manifest = await ingest.apply_change_plan(plan, ingest.create_empty_manifest(), ingest.load_catalog())
        self.assertTrue(manifest["documents"][path]["chunk_ids"], "Old manuals must have searchable chunks")
        data = collection.upsert.call_args.kwargs
        self.assertTrue(any("3.0 mm" in text for text in data["documents"]))
        self.assertTrue(all(m["citation_eligible"] is False and m["version_status"] == "archived"
                            and m["manual_family"] == "HX-QIM-PIPE" for m in data["metadatas"]))

    async def test_previous_manifest_requires_rebuild_even_with_unchanged_files(self):
        manifest = ingest.create_empty_manifest()
        manifest["schema"] = 3
        plan = await ingest.build_change_plan([], manifest, ingest.load_catalog())
        self.assertTrue(plan["requires_rebuild"], "Old manifests skipped historical document bodies")

    async def test_rebuild_replaces_old_empty_historical_records(self):
        path = "data/standards/HX-QIM-PIPE-2024.md"
        plan = {"requires_rebuild": True, "all_source_files": [path]}
        collection = Mock()
        with patch.object(ingest, "reset_collection", return_value=collection), \
             patch.object(ingest, "create_embeddings", side_effect=lambda texts: [[1.0]] * len(texts)):
            manifest = await ingest.apply_change_plan(plan, ingest.create_empty_manifest(), ingest.load_catalog())
        self.assertTrue(manifest["documents"][path]["chunk_ids"])


class RetrievalScopeTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_historical_manual_restricts_both_routes_to_that_document(self):
        collection, bm25 = Mock(), Mock()
        collection.query.return_value = {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}
        bm25.search.return_value = []
        with patch.object(retriever, "get_or_create_collection", return_value=collection), \
             patch.object(retriever, "create_embeddings", return_value=[[1.0]]), \
             patch.object(retriever.BM25Index, "load", return_value=bm25):
            await retriever.search_knowledge_base("查 hx-qim-pipe-2024 的气孔限值", "history", strategy="hybrid")
        expected = {"document_id": "HX-QIM-PIPE-2024"}
        self.assertEqual(collection.query.call_args.kwargs["where"], expected)
        self.assertEqual(bm25.search.call_args.kwargs["where"], expected)

    async def test_multi_version_comparison_is_not_restricted_to_one_manual(self):
        bm25 = Mock()
        bm25.search.return_value = []
        with patch.object(retriever.BM25Index, "load", return_value=bm25):
            await retriever.search_knowledge_base("比较 HX-QIM-PIPE-2024 与 HX-QIM-PIPE-2025", "history", strategy="bm25")
        self.assertIsNone(bm25.search.call_args.kwargs["where"])

    async def test_both_routes_respect_current_and_history_filters(self):
        for mode in ("current", "history"):
            for family in (None, "HX-QIM-PIPE"):
                with self.subTest(mode=mode, family=family):
                    collection, bm25 = Mock(), Mock()
                    collection.query.return_value = {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}
                    bm25.search.return_value = []
                    with patch.object(retriever, "get_or_create_collection", return_value=collection), \
                         patch.object(retriever, "create_embeddings", return_value=[[1.0]]), \
                         patch.object(retriever.BM25Index, "load", return_value=bm25):
                        await retriever.search_knowledge_base("old manual", mode, strategy="hybrid", manual_family=family)
                    filters = {}
                    if mode == "current":
                        filters["citation_eligible"] = True
                    if family:
                        filters["manual_family"] = family
                    expected = filters or None
                    self.assertEqual(bm25.search.call_args.kwargs["where"], expected)
                    chroma = {"$and": [{k: v} for k, v in filters.items()]} if len(filters) > 1 else expected
                    self.assertEqual(collection.query.call_args.kwargs["where"], chroma)


if __name__ == "__main__":
    unittest.main()
