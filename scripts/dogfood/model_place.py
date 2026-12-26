# SPDX-License-Identifier: AGPL-3.0-only
"""Where a local model ran, in the words of the runtime that ran it: one step in the result of every flow that asks a local model.

    watch = Watch(env, profile)    # before the question: what Ollama holds now
    ...the question...
    watch.record(run, page_says)   # after it

The step passes only when Ollama itself names this model with this digest, when its use began or was renewed by the question, and when
the place agrees with what PADOS says. The memory of the whole card (nvidia-smi) is never used: it also holds other programs. The
process that answers at the address of Ollama is named, so that scenarios.py can compare it with the one that it started.
"""
from __future__ import annotations

import json
import urllib.request
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

STEP = "the_model_ran_where_the_page_says"
DEFAULT = "http://127.0.0.1:11434"
GPU, CPU, PARTLY = "GPU", "CPU", "PARTLY_GPU"
# What the page "Models" says about the memory of a measured model, where PADOS records it.
_PAGE = {"OWN_MEMORY": GPU, "OWN_MEMORY_RANGE": GPU, "PROCESSOR_ONLY": CPU}
WEAK = "the profile names the kind of card because the computer has one; it does not say that the model used it"


def place_of(size: int, on_card: int) -> str:
    return CPU if on_card <= 0 else GPU if on_card >= size else PARTLY


def agrees(ran_on: str, said: str) -> bool:
    """PADOS has one word for a model that is wholly or partly on the card."""
    return (said == CPU) == (ran_on == CPU) and said in {GPU, CPU, PARTLY}


def holding(url: str, model: str) -> dict[str, Any] | None:
    """The row of ``/api/ps`` for exactly this name, or nothing."""
    with urllib.request.urlopen(f"{url}/api/ps", timeout=20) as reply:  # noqa: S310 - loopback only
        rows = json.loads(reply.read())["models"]
    return next((dict(row) for row in rows if row.get("name") == model), None)


def process_at(url: str) -> dict[str, Any]:
    """The process that listens at the address, and when it began: a pid alone is used again."""
    import psutil

    port = int(url.rsplit(":", 1)[1].strip("/"))
    for item in psutil.net_connections("tcp"):
        if item.status == psutil.CONN_LISTEN and item.laddr.port == port and item.pid:
            return {"pid": item.pid, "began": psutil.Process(item.pid).create_time()}
    return {}


def page_place(models: list[Mapping[str, Any]], model_ref: str, accelerator: str) -> dict[str, Any]:
    """What PADOS tells a person: the row of the model on the page, else (weaker) the accelerator in its profile."""
    row = next((item for item in models if item.get("model_ref") == model_ref), {})
    basis = (row.get("memory") or {}).get("basis")
    if basis in _PAGE:
        return {"place": _PAGE[basis], "from": f"GET /control/models, {basis}"}
    return {"place": CPU if accelerator == "CPU" else GPU, "from": f"the profile, {accelerator}", "weak": WEAK}


def judged(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None, digest: str, said: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
    if after is None:
        return False, {"why": "MODEL_NOT_LOADED"}
    size, on_card = int(after.get("size") or 0), int(after.get("size_vram") or 0)
    ran_on, found = place_of(size, on_card), str(after.get("digest", "")).removeprefix("sha256:")
    why = ("SIZE_NOT_STATED" if size <= 0 else "OTHER_DIGEST" if found != digest.removeprefix("sha256:")
           # Ollama moves the time at which it lets go of the model with every use of it.
           else "NOT_USED_BY_THIS_QUESTION" if before is not None and before.get("expires_at") == after.get("expires_at")
           else None if agrees(ran_on, str(said.get("place"))) else "ANOTHER_PLACE_THAN_PADOS_SAYS")
    return why is None, {"why": why, "digest": f"sha256:{found}", "size_bytes": size, "size_vram_bytes": on_card, "ran_on": ran_on}


def not_of_this_run(detail: Mapping[str, Any], *, servers: Mapping[int, float], model: str, digest: str, started: float, ended: float) -> str | None:
    """Why a statement is not about the Ollama and the model of this run, or None. ``servers``: its processes and when each began."""
    began = servers.get(int(detail.get("pid") or 0))
    if detail.get("source") != "ollama /api/ps":
        return "NOT_THE_WORDS_OF_THE_RUNTIME"
    if began is None or abs(began - float(detail.get("process_began") or 0)) > 1:
        return "ANOTHER_PROCESS"
    if detail.get("model") != model or not digest or str(detail.get("digest", "")).removeprefix("sha256:") != digest.removeprefix("sha256:"):
        return "ANOTHER_MODEL"
    try:
        seen = datetime.fromisoformat(str(detail.get("observed_at"))).timestamp()
    except ValueError:
        return "NO_TIME"
    return None if started <= seen <= ended else "ANOTHER_TIME"


class Watch:
    def __init__(self, env: Mapping[str, str], profile: Mapping[str, Any]) -> None:
        artifact = profile["artifact"]
        self.url = (env.get("OLLAMA_BASE_URL") or DEFAULT).rstrip("/")
        self.model, self.digest = str(artifact["artifact_ref"]), str(artifact["manifest_digest"])
        self.model_ref = f"{artifact['runtime_family']}/{self.model}@{self.digest}"
        self.accelerator = str(profile["binding"]["accelerator"])
        self.before = holding(self.url, self.model)

    def record(self, run: Any, models: list[Mapping[str, Any]]) -> bool:
        """``models`` are the rows of ``GET /control/models``."""
        said = page_place(models, self.model_ref, self.accelerator)
        passed, detail = judged(self.before, holding(self.url, self.model), self.digest, said)
        server = process_at(self.url)
        return bool(run.record(STEP, passed and bool(server), source="ollama /api/ps", runtime="ollama", model=self.model, **detail, page_says=said,
                               pid=server.get("pid"), process_began=server.get("began"), address=self.url, observed_at=datetime.now(UTC).isoformat()))
