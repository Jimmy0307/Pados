# SPDX-License-Identifier: AGPL-3.0-only
"""What may be kept of values that a gateway chose itself: numbers, times and known words, never its text.

A gateway can write anything into a quota header or a finish reason, also an account name or a token. Receipts and the
status view promise to hold no such text, so a value is read as what it should be and dropped when it is not that.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

_NUMBER = re.compile(r"\d{1,15}(\.\d{1,6})?", re.ASCII)
_DURATION = re.compile(r"(?=\d)(\d{1,6}h)?(\d{1,6}m(?!s))?(\d{1,6}(\.\d{1,9})?s)?(\d{1,9}(\.\d{1,9})?ms)?", re.ASCII)
# Why an answer ended, in the words of the known APIs. Another word can be anything, also a name, and is left out.
_FINISHED = frozenset("""
    stop end end_turn stop_sequence eos eos_token complete completed done length max_tokens max_output_tokens model_length
    model_context_window_exceeded tool_calls tool_use tool_call function_call pause_turn content_filter content_filtered
    safety recitation blocklist prohibited_content refusal error cancelled canceled abort aborted timeout""".split())
MOST_TOKENS = 1_000_000_000  # of one answer; a larger count is no count


def quota_number(raw: str) -> str | None:
    value = raw.strip()
    return value if _NUMBER.fullmatch(value) else None


def _moment(value: str) -> datetime | None:
    for read in (datetime.fromisoformat, parsedate_to_datetime):
        try:
            return read(value)
        except (ValueError, TypeError, IndexError, OverflowError):
            continue
    return None


def quota_reset(raw: str) -> str | None:
    """Seconds, a duration such as ``6m0s``, or a moment, which is written again in one form."""
    value = raw.strip()
    if quota_number(value) is not None or _DURATION.fullmatch(value):
        return value
    found = _moment(value) if len(value) <= 40 else None
    if found is None:
        return None
    try:
        return (found if found.tzinfo is not None else found.replace(tzinfo=UTC)).astimezone(UTC).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        return None


def finish_word(raw: object) -> str | None:
    """``stop``, ``end_turn`` and the like, in small letters; None for a word that is not known."""
    word = raw.lower() if isinstance(raw, str) else ""
    return word if word in _FINISHED else None


def token_count(raw: object) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= MOST_TOKENS else None
