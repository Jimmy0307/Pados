# SPDX-License-Identifier: AGPL-3.0-only
"""A token estimate for budgets and for calls whose runtime reported no count. Always labelled ESTIMATED."""
from __future__ import annotations

MESSAGE_OVERHEAD = 8  # role markers and separators of the chat template


def estimate_tokens(text: str) -> int:
    """About one token per CJK character and one per three other characters; it rounds up, so budgets stay safe."""
    wide = sum(1 for char in text if ord(char) >= 0x2E80)
    return wide + (len(text) - wide + 2) // 3


def estimate_messages(messages: list[dict[str, str]]) -> int:
    return sum(estimate_tokens(item["content"]) + MESSAGE_OVERHEAD for item in messages)
