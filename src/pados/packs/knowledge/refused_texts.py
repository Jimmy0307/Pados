# SPDX-License-Identifier: AGPL-3.0-only
"""Texts that end the worker of the search model, so that one of them does not end it again and again for everybody.

Only their SHA-256 is kept, in a small file beside the model, which goes with the model. The search finds such a text by
its words. A text is named here only after it ended the worker twice while it was alone and another text was read
between, so a computer that has too little memory for a while accuses none.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import OrderedDict
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from pados.logging_config import get_logger
from pados.packs.document_intelligence.embedding_component import REFUSED_TEXTS as FILE

_MAX_TEXTS: Final = 2000
_LOG = get_logger("pados.knowledge")


class RefusedTexts:
    def __init__(self, folder: Path, model: str) -> None:
        self._path, self._model = folder / FILE, model
        self._lock = threading.Lock()
        self._known: OrderedDict[str, None] | None = None
        self._suspects: OrderedDict[str, None] = OrderedDict()

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self._model}\0{text}".encode("utf-8", "surrogatepass")).hexdigest()

    def _texts(self) -> OrderedDict[str, None]:
        if self._known is None or (self._known and not self._path.exists()):  # the model was removed
            self._known = OrderedDict()
            try:
                found = json.loads(self._path.read_text(encoding="utf-8"))
                if found["model"] == self._model:
                    self._known = OrderedDict.fromkeys(str(item) for item in found["texts"][-_MAX_TEXTS:])
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                pass  # none yet, or a damaged file: a text is found out again
        return self._known

    def any_of(self, texts: Sequence[str]) -> bool:
        with self._lock:
            known = self._texts()
            return bool(known) and any(self._key(text) in known for text in texts)

    def suspected(self, text: str) -> bool:
        """Whether this text ended the worker before. It is remembered from now on."""
        with self._lock:
            key = self._key(text)
            before = key in self._suspects
            self._suspects[key] = None
            while len(self._suspects) > _MAX_TEXTS:
                self._suspects.popitem(last=False)
            return before

    def add(self, text: str) -> None:
        with self._lock:
            known = self._texts()
            known[self._key(text)] = None
            while len(known) > _MAX_TEXTS:
                known.popitem(last=False)
            building = self._path.with_name(f"{FILE}.{os.getpid()}.tmp")
            try:
                building.write_text(json.dumps({"model": self._model, "texts": list(known)}), encoding="utf-8")
                building.replace(self._path)
            except OSError as exc:  # it holds until PADOS ends
                _LOG.warning("knowledge.refused_text_not_kept", error_type=type(exc).__name__)
        _LOG.warning("knowledge.text_ends_the_model")
