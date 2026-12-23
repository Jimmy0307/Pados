# SPDX-License-Identifier: AGPL-3.0-only
"""Maintenance: compute what ``embedding_component.ENGINES`` pins for one platform, from wheels in a folder.

Nothing is downloaded or installed. Get the wheels first, for example with ``pip download --no-deps --only-binary=:all:
--platform win_amd64 --python-version 3.12 numpy==... onnxruntime==... tokenizers==...``, compare their SHA-256 with the
ones PyPI publishes, and run:

    python scripts/models/lock_embedding_engine.py <folder with exactly the wheels of one platform>
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path

from pados.packs.document_intelligence.engine_bundle import tree_state, unpack


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        raise SystemExit((__doc__ or "").strip())
    wheels = sorted(Path(argv[0]).glob("*.whl"))
    with tempfile.TemporaryDirectory(prefix="pados-engine-lock-") as folder:
        unpack(wheels, Path(folder))
        state = tree_state(Path(folder))
    rows = [{"wheel": path.name, "size": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in wheels]
    print(json.dumps({"wheels": rows, "tree_sha256": state.digest, "files": state.files, "unpacked_bytes": state.size},
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
