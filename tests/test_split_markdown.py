import unittest

from app.rag.ingest import settings, split_markdown


class SplitMarkdownTests(unittest.TestCase):
    def test_splits_long_section_with_overlap(self):
        document = {
            "document_id": "TEST-MANUAL-2025",
            "source_path": "data/standards/test.md",
            "content": (
                "# Test Manual\n\n"
                "## Chapter One\n\n"
                "### 1.1 Long Section\n\n"
                + "A" * (settings.RAG_CHUNK_MAX_CHARS * 2)
            ),
        }

        chunks = split_markdown(document)

        self.assertIsInstance(chunks, list)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(
            all(chunk["chapter_id"] == "Chapter One" for chunk in chunks)
        )
        self.assertTrue(
            all(chunk["section_id"] == "1.1 Long Section" for chunk in chunks)
        )

        first_body = chunks[0]["content"].split("\n\n", 1)[1]
        second_body = chunks[1]["content"].split("\n\n", 1)[1]

        self.assertEqual(
            first_body[-settings.RAG_CHUNK_OVERLAP_CHARS :],
            second_body[: settings.RAG_CHUNK_OVERLAP_CHARS],
        )


if __name__ == "__main__":
    unittest.main()
