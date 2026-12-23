# SPDX-License-Identifier: AGPL-3.0-only
"""A text that is over its budget is shortened, not dropped."""
from __future__ import annotations

import pytest

from pados.graph.context import _estimate_tokens, _fit_records, _fit_text


@pytest.mark.parametrize("budget", [1, 2, 160, 1000])
def test_a_shortened_text_is_within_its_budget(budget: int) -> None:
    text, shortened = _fit_text("abcdefghij " * 2000, budget)
    assert shortened and text.endswith("…") and 0 < _estimate_tokens(text) <= budget


def test_a_record_over_the_budget_is_kept_in_short_form_and_reported() -> None:
    records = [{"id": 1, "excerpt": "short"}, {"id": 2, "excerpt": "long " * 500}, {"id": 3, "excerpt": "late"}]
    kept, left, truncated = _fit_records(records, budget=50, text_key="excerpt")
    assert [item["id"] for item in kept] == [1, 2] and truncated and left == 0
    assert kept[1]["excerpt"].startswith("long long") and kept[1]["excerpt"].endswith("…")
    assert _fit_records(records[:1], budget=50, text_key="excerpt") == ([{"id": 1, "excerpt": "short"}], 48, False)
