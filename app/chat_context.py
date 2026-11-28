import json
from math import ceil


def estimate_tokens(value: object) -> int:
    """按序列化后的 UTF-8 字节数估算 token，实际数量取决于模型。"""
    text = json.dumps(value, ensure_ascii=False)
    return ceil(len(text.encode("utf-8")) / 3)


def build_chat_context(
    history: list[dict],
    new_messages: list[dict],
    system_prompt: str,
    tools: list[dict],
    max_turns: int,
    token_budget: int,
) -> list[dict]:
    fixed_cost = (
        estimate_tokens({"role": "system", "content": system_prompt})
        + estimate_tokens(tools)
        + sum(estimate_tokens(message) + 8 for message in new_messages)
    )
    if fixed_cost > token_budget:
        raise ValueError("当前消息与系统指令超过上下文预算，请缩短本次输入")

    turns: list[list[dict]] = []
    for message in history:
        if message["role"] == "user":
            turns.append([])
        if turns and message["role"] != "system":
            turns[-1].append(message)

    selected = []
    used_tokens = fixed_cost
    for turn in reversed(turns[-max_turns:] if max_turns else []):
        cost = sum(estimate_tokens(message) + 8 for message in turn)
        if used_tokens + cost > token_budget:
            break
        selected.append(turn)
        used_tokens += cost

    return [message for turn in reversed(selected) for message in turn] + new_messages
