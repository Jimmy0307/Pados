# SPDX-License-Identifier: AGPL-3.0-only
"""Is the similarity limit of search by meaning right? Chooses on one half of ``knowledge_paraphrase_set``, reports on the other.

    python scripts/benchmarks/knowledge_similarity_limit_benchmark.py --out <file.json>

Needs the installed embedding model (``PADOS_MODEL_ROOT`` names another folder) and runs on the processor. "Found" means that the
right passage is above the limit and among the first five; a "false hit" is a question without an answer that gets any passage.
The rule, fixed before the first run: on the even places take the lowest limit that has no more false hits than the present one.
It replaces the present limit only if on the odd places it finds more and has no more false hits there either.
"""
from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from knowledge_paraphrase_set import ANSWERED, UNANSWERED

from pados.project_knowledge.indexing import EMBEDDING_PIN, MINIMUM_SIMILARITY, LocalEmbedder

FIRST = 5
LIMITS = tuple(round(0.10 + step / 100, 2) for step in range(41))
Row = tuple[str, float, bool]  # group, similarity, whether the right passage is among the first (or there is none)


def _unit(vector: Sequence[float]) -> list[float]:
    norm = sum(value * value for value in vector) ** 0.5
    return [value / norm for value in vector]


def measure() -> tuple[list[Row], list[Row]]:
    embedder = LocalEmbedder()
    if reason := embedder.unavailable():
        raise SystemExit(f"NO_MODEL {reason}")
    stored = [_unit(embedder.embed([passage])[0]) for _, passage, _ in ANSWERED]

    def scores(question: str) -> list[float]:
        asked = _unit(embedder.embed_query(question))
        return [sum(a * b for a, b in zip(asked, vector, strict=True)) for vector in stored]

    right, wrong = [], []
    for place, (group, _, question) in enumerate(ANSWERED):
        found = scores(question)
        right.append((group, found[place], sorted(found, reverse=True).index(found[place]) < FIRST))
    for group, kind, question in UNANSWERED:
        wrong.append((f"{group}/{kind}", max(scores(question)), True))
    return right, wrong


def count(rows: Sequence[Row], limit: float, group: str = "") -> int:
    return sum(first and value >= limit for name, value, first in rows if name.startswith(group))


def table(right: Sequence[Row], wrong: Sequence[Row], limit: float) -> dict[str, Any]:
    names = {name: name for name in ("zh", "en", "across")}
    return {"limit": limit, "found": count(right, limit), "of": len(right), "false_hits": count(wrong, limit), "of_unanswered": len(wrong),
            "found_by_group": {name: count(right, limit, name) for name in names},
            "false_by_group": {name: count(wrong, limit, name) for name in sorted({row[0] for row in wrong})}}


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    right, wrong = measure()
    choose, report = (right[::2], wrong[::2]), (right[1::2], wrong[1::2])
    chosen = min(limit for limit in LIMITS if count(choose[1], limit) <= count(choose[1], MINIMUM_SIMILARITY))
    now, then = table(*report, MINIMUM_SIMILARITY), table(*report, chosen)
    result = {"model": EMBEDDING_PIN, "present": MINIMUM_SIMILARITY, "chosen_on_even": chosen,
              "replace": then["found"] > now["found"] and then["false_hits"] <= now["false_hits"],
              "even": [table(*choose, limit) for limit in LIMITS], "odd_present": now, "odd_chosen": then,
              "odd_without_a_limit": table(*report, -1.0),
              "scores": {"right": [[name, round(value, 3), first] for name, value, first in right],
                         "unanswered": [[name, round(value, 3)] for name, value, _ in wrong]}}
    args.out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("present", "chosen_on_even", "replace", "odd_present", "odd_chosen", "odd_without_a_limit")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
