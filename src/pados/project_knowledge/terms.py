# SPDX-License-Identifier: AGPL-3.0-only
"""The words of a question that keyword search looks for.

A long question keeps its end: every distinct term is a candidate, whatever its place. Function words and terms that
occur nowhere, or nearly everywhere in a large project, say nothing about where the answer is, so they are left out. If
there are still too many, the rarest are used, because a rare term separates passages best.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass

MAX_TERMS = 48  # looked for in every passage
MAX_COUNTED = 400  # considered at all; beyond it the middle of the question is left out
EVERYWHERE = 0.9  # a term in more than this share of the passages does not separate them,
CROWDED = 2000  # but in a small project it may still find what is there, and it costs nothing
CJK = r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff"
_TOKEN = re.compile(rf"[{CJK}]+|[^\W_{CJK}]+", re.UNICODE)
_WIDE = re.compile(rf"[{CJK}]+")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|[\n\u3002\uff01\uff1f]+")
_FUNCTION_WORDS = frozenset(
    "a about an and any are as at be been but by can could did do does for from had has have how i if in into is it its "
    "me my no not of on or our please shall should so some than that the their them then there these they this those to "
    "us was we were what when where which who whose why will with would you your".split()) | frozenset(
    "請問 什麼 甚麼 怎麼 怎樣 如何 為何 為什 是否 哪些 哪個 哪裡 這個 那個 這些 那些 我們 你們 他們 可以 應該 還是 以及 "
    "因為 所以 但是 如果 時候 一個 有沒 沒有 的話 请问 什么 怎么 怎样 为何 为什 哪个 哪里 这个 那个 这些 我们 你们 他们 "
    "应该 还是 因为 时候 一个 有没 没有 的话".split())


@dataclass(frozen=True)
class Choice:
    terms: tuple[str, ...]
    limited: bool = False  # a term that might have helped was left out


def tokens(value: str) -> list[str]:
    """Words, and overlapping character pairs for scripts written without spaces."""
    found: list[str] = []
    for match in _TOKEN.finditer(unicodedata.normalize("NFKC", value).casefold()):
        run = match.group()
        if re.match(rf"[{CJK}]", run) and len(run) > 1:
            found.extend(run[i:i + 2] for i in range(len(run) - 1))
        else:
            found.append(run)
    return found


def candidates(question: str) -> Choice:
    """The distinct terms in their order, without function words unless there is nothing else."""
    distinct = tuple(dict.fromkeys(tokens(question)))
    kept = tuple(term for term in distinct if term not in _FUNCTION_WORDS) or distinct
    if len(kept) <= MAX_COUNTED:
        return Choice(kept)
    half = MAX_COUNTED // 2
    return Choice((*kept[:half], *kept[-half:]), limited=True)


def informative(found: Choice, holding: Mapping[str, int], *, counted: int, total: int) -> Choice:
    """At most ``MAX_TERMS`` terms. ``holding`` says how many of the ``counted`` passages contain each term.

    When only a part of the passages was counted, a term that was not seen may still exist and would then be very rare:
    a quarter of the places is for such terms, the longest first.
    """
    seen = [term for term in found.terms if holding.get(term)]
    telling = [term for term in seen if total <= CROWDED or holding[term] <= counted * EVERYWHERE] or seen
    unseen = [] if counted >= total else [term for term in found.terms if not holding.get(term)]
    unsure = sorted(unseen, key=len, reverse=True)[:max(MAX_TERMS // 4, MAX_TERMS - len(telling))]
    chosen = {*sorted(telling, key=lambda term: holding[term])[:MAX_TERMS - len(unsure)], *unsure}
    return Choice(tuple(term for term in found.terms if term in chosen),
                  found.limited or len(chosen) < len(telling) + len(unseen))


def parts(question: str, size: int, most: int) -> Choice:
    """The question in pieces the embedding model can read. Of a very long one, the beginning and the end.

    A person often tells the circumstances first. The last sentence is then a piece of its own, because one vector for
    all of it would be about the circumstances.
    """
    pieces = [piece for start in range(0, len(question), size) if (piece := question[start:start + size]).strip()]
    limited = len(pieces) > most
    if limited:
        pieces = [pieces[0], *pieces[len(pieces) - most + 1:]]
    sentences = [item.strip() for item in _SENTENCE.split(question) if len(tokens(item)) > 2]
    last = [sentences[-1][-size:]] if sentences and sentences[-1] != question.strip() else []
    return Choice(tuple(dict.fromkeys([*pieces, *last])), limited)


def mostly_wide(value: str) -> bool:
    """Chinese, Japanese or Korean rather than words with spaces between them."""
    wide = sum(len(run) for run in _WIDE.findall(value))
    return 2 * wide > sum(1 for char in value if char.isalnum())
