# SPDX-License-Identifier: AGPL-3.0-only
"""Texts that end the worker of the search model, so that one of them does not end it again and again for everybody.

Only their SHA-256 is kept, in a small file beside the model, which goes with the model. The search finds such a text by
its words. A text is named here only after it ended the worker twice while it was alone and another text was read
between, so a computer that has too little memory for a while accuses none. A text that was too slow or needed too much
memory is named for an hour only and not in the file: that also happens to a good text on a busy computer.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from pados.logging_config import get_logger
from pados.packs.document_intelligence.embedding_component import REFUSED_TEXTS as FILE

_MAX_TEXTS: Final = 2000
_BUSY_SECONDS: Final = 3600.0
_LOG = get_logger("pados.knowledge")


class RefusedTexts:
    def __init__(self, folder: Path, model: str) -> None:
        self._path, self._model = folder / FILE, model
        self._lock = threading.Lock()
        self._known: OrderedDict[str, None] | None = None
        self._suspects: OrderedDict[str, None] = OrderedDict()
        self._for_now: OrderedDict[str, float] = OrderedDict()  # until when
        self._clock = time.monotonic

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
            if not known and not self._for_now:
                return False
            keys, now = [self._key(text) for text in texts], self._clock()
            return any(key in known or self._for_now.get(key, 0.0) > now for key in keys)

    def suspected(self, text: str, *, for_now: bool) -> bool:
        """Whether this text ended the worker before in the same way. It is remembered from now on."""
        with self._lock:
            key = f"{self._key(text)}{'?' if for_now else ''}"
            before = key in self._suspects
            self._suspects[key] = None
            while len(self._suspects) > _MAX_TEXTS:
                self._suspects.popitem(last=False)
            return before

    def add_for_now(self, text: str) -> None:
        with self._lock:
            key = self._key(text)
            self._for_now[key] = self._clock() + _BUSY_SECONDS
            self._suspects.pop(f"{key}?", None)  # afterwards it has two tries again
            while len(self._for_now) > _MAX_TEXTS:
                self._for_now.popitem(last=False)
        _LOG.warning("knowledge.text_too_much_for_now")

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
