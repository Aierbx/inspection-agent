import unittest

from scripts.load_test import nearest_rank, trace_metrics


class LoadTestMetricsTests(unittest.TestCase):
    def test_nearest_rank_does_not_invent_tail_values(self):
        self.assertEqual(nearest_rank([3, 1, 2], 0.95), 3)
        self.assertEqual(nearest_rank(range(1, 21), 0.95), 19)
        self.assertIsNone(nearest_rank([], 0.95))

    def test_sums_usage_across_generations_and_keeps_missing_usage_unknown(self):
        sample = [
            {"type": "GENERATION", "latency": 1.25, "usageDetails": {"input": 100, "output": 15}},
            {"type": "TOOL", "name": "search_knowledge_base_tool", "latency": 0.4},
            {"type": "GENERATION", "latency": 2.0, "usageDetails": {"input": 200, "output": 25}},
        ]
        measured = trace_metrics(sample)
        self.assertEqual((measured["model_ms"], measured["retrieval_ms"]), (3250, 400))
        self.assertEqual((measured["input_tokens"], measured["output_tokens"]), (300, 40))
        del sample[0]["usageDetails"]
        self.assertIsNone(trace_metrics(sample)["input_tokens"])
