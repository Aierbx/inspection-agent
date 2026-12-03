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

    def test_splits_long_table_preserving_header_in_each_chunk(self):
        header = "| 缺陷类型 | 允许上限-密封面 | 允许上限-非密封面 | 判定规则 |"
        divider = "| --- | --- | --- | --- |"
        rows = [
            f"| 气孔-{i:02d} | 不允许(0 mm) | 直径 <= 0.{i:02d}mm | 按区域分别判定并记录复核结果 |"
            for i in range(1, 20)
        ]
        document = {
            "document_id": "TEST-TABLE-2026",
            "source_path": "data/standards/test_table.md",
            "content": "\n".join(
                [
                    "# 表格切块测试",
                    "## 第 1 章 缺陷验收表",
                    header,
                    divider,
                    *rows,
                ]
            ),
        }

        chunks = split_markdown(document)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertIn(header, chunk["content"])
            self.assertIn(divider, chunk["content"])


if __name__ == "__main__":
    unittest.main()
