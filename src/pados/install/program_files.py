# SPDX-License-Identifier: AGPL-3.0-only
"""Accept a program file that the owner replaced on purpose: ``python -I -B -m pados.install.program_files PATH``.

Every start compares the program with ``pados-files.txt`` (packages/installer/launcher/check.c) and refuses a changed file. The
licenses of some libraries (LGPL: psycopg, libintl, libiconv) let everybody use an own build of them. This writes the size and the
hash of one such file into the lists. The lists protect against damage; they are no signature and no protection against the owner.
Standard library only, so that it runs whatever was replaced.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

LIST = "pados-files.txt"
RUNTIME = "package/runtime/"
MANIFEST = f"{RUNTIME}app/runtime-manifest.json"
POSTGRES = "postgres/"
COMPONENT = f"{POSTGRES}component.json"


class ProgramFilesError(ValueError):
    pass


def _state(path: Path) -> tuple[int, str]:
    data = path.read_bytes()
    return len(data), hashlib.sha256(data).hexdigest()


def _replace(path: Path, content: str) -> None:
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def _update_manifest(root: Path, name: str) -> None:
    """The runtime has a list of its own; its digest is how ``pados update`` sees that the content is another one."""
    path = root / MANIFEST
    manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    each, inner = manifest["files"]["each"], name.removeprefix(RUNTIME)
    if inner not in each:
        raise ProgramFilesError("NOT_A_FILE_OF_PADOS")
    each[inner] = list(_state(root / name))
    index = hashlib.sha256()
    for key, (size, digest) in each.items():
        index.update(f"{key}\0{size}\0{digest}\n".encode())
    manifest["files"] |= {"digest": index.hexdigest(), "bytes": sum(size for size, _ in each.values())}
    _replace(path, json.dumps(manifest, indent=1) + "\n")


def _update_component(root: Path, rows: dict[str, str]) -> None:
    """The private database is checked by itself, too (``local_postgres.Component.verify``)."""
    index = hashlib.sha256()
    for item in sorted(item.removeprefix(POSTGRES) for item in rows if item.startswith(POSTGRES) and item != COMPONENT):
        digest, size, _ = rows[f"{POSTGRES}{item}"].split(" ", 2)
        index.update(f"{item}\0{size}\0{digest}\n".encode())
    document = json.loads((root / COMPONENT).read_text(encoding="utf-8"))
    document["files"]["digest"] = index.hexdigest()
    _replace(root / COMPONENT, json.dumps(document, indent=2, sort_keys=True) + "\n")


def accept(root: Path, name: str) -> None:
    """``name``: the path of a listed file below ``root``. Nothing else is looked at or changed."""
    lines = (root / LIST).read_text(encoding="utf-8").splitlines()
    head = [line for line in lines[:-1] if line == lines[0] or line.startswith("system ")]
    rows = {line.split(" ", 3)[3]: " ".join(line.split(" ", 3)[:3]) for line in lines[len(head):-1]}  # name -> "hash size kind"

    def write(item: str) -> None:
        size, digest = _state(root / item)
        rows[item] = f"{digest} {size} {rows[item].split(' ')[2]}"

    if name not in rows or name in {MANIFEST, COMPONENT}:
        raise ProgramFilesError("NOT_A_FILE_OF_PADOS")
    write(name)
    if name.startswith(RUNTIME):
        _update_manifest(root, name)
        write(MANIFEST)
    elif name.startswith(POSTGRES):
        _update_component(root, rows)
        write(COMPONENT)
    body = "".join(f"{line}\n" for line in (*head, *(f"{row} {item}" for item, row in rows.items())))
    _replace(root / LIST, f"{body}end {hashlib.sha256(body.encode()).hexdigest()}\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -I -B -m pados.install.program_files")
    parser.add_argument("path", type=Path, help="the program file that you replaced")
    options = parser.parse_args(argv)
    root = Path(sys.executable).resolve().parents[3]
    try:
        accept(root, options.path.resolve().relative_to(root).as_posix())
    except (OSError, ValueError, KeyError) as error:
        sys.stderr.write(f"The file was not accepted: {error}\n")
        return 1
    sys.stdout.write("The file was accepted. Start PADOS again.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
