# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a text holds something that looks like a credential. Such text is never given to a model.

It joins the three detectors PADOS already has, because each knows shapes the others do not, and adds names with a
prefix or suffix (``DB_PASSWORD=``, ``AWS_SECRET_ACCESS_KEY=``), which are usual in deployment notes.
"""
from __future__ import annotations

import re

from pados.enterprise.secrets import looks_like_secret
from pados.execution.context import redact
from pados.memory.security import contains_secret

_NAMED = re.compile(r"(?:password|passwd|secret|token|api_?key|access_?key|private_?key)[a-z0-9_]{0,32}[\"']?\s{0,8}[:=]\s{0,8}"
                    r"[\"']?[^\s\"']{4}", re.IGNORECASE)


def is_key_like(text: str) -> bool:
    return contains_secret(text) or looks_like_secret(text) or redact(text) != text or _NAMED.search(text) is not None
