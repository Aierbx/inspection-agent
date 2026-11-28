import copy
import unittest

from app.chat_context import build_chat_context, estimate_tokens


class ChatContextTests(unittest.TestCase):
    def test_round_limit_keeps_complete_tool_chain(self):
        history = [
            {"role": "user", "content": "old"},
            {"role": "assistant", "content": "old answer"},
            {"role": "user", "content": "latest"},
            {"role": "assistant", "tool_calls": [{"id": "call1"}]},
            {"role": "tool", "tool_call_id": "call1", "content": "evidence"},
            {"role": "assistant", "content": "answer"},
        ]
        new = [{"role": "user", "content": "followup"}]
        original = copy.deepcopy(history)
        result = build_chat_context(history, new, "system", [], 1, 12000)
        self.assertEqual(result, history[2:] + new)
        self.assertEqual(history, original)

    def test_budget_removes_whole_round(self):
        history = [
            {"role": "user", "content": "x" * 3000},
            {"role": "assistant", "tool_calls": [{"id": "call1"}]},
            {"role": "tool", "tool_call_id": "call1", "content": "evidence"},
            {"role": "assistant", "content": "answer"},
            {"role": "user", "content": "latest"},
            {"role": "assistant", "content": "ok"},
        ]
        new = [{"role": "user", "content": "next"}]
        result = build_chat_context(history, new, "system", [], 10, 200)
        self.assertEqual(result, history[4:] + new)

    def test_latest_round_too_large_discards_older_history_too(self):
        history = [
            {"role": "user", "content": "old"},
            {"role": "assistant", "content": "old answer"},
            {"role": "user", "content": "latest"},
            {"role": "assistant", "content": "x" * 3000},
        ]
        new = [{"role": "user", "content": "next"}]
        self.assertEqual(build_chat_context(history, new, "", [], 10, 200), new)

    def test_system_tools_and_new_input_must_fit(self):
        for prompt, tools, new in (
            ("x" * 3000, [], []),
            ("", [{"description": "x" * 3000}], []),
            ("", [], [{"role": "user", "content": "x" * 3000}]),
        ):
            with self.subTest(prompt_length=len(prompt), tools=bool(tools)):
                with self.assertRaises(ValueError):
                    build_chat_context([], new, prompt, tools, 10, 200)

    def test_zero_turn_limit_and_empty_history(self):
        new = [{"role": "user", "content": "hello"}]
        history = [{"role": "user", "content": "old"}]
        self.assertEqual(build_chat_context(history, new, "", [], 0, 200), new)
        self.assertEqual(build_chat_context([], new, "", [], 10, 200), new)
        self.assertGreater(estimate_tokens({"content": "中文"}), 0)


if __name__ == "__main__":
    unittest.main()
