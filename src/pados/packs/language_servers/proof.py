# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a copy of a language server works here, in the sandbox: a small example whose answers are known."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from pados.packs.language_servers.answer import TOO_MANY
from pados.packs.language_servers.project import read_project
from pados.packs.language_servers.session import allowed_of, ask, no_answer
from pados.work_kinds.language_servers import AllowedServer, ServerNotUsable

_PYTHON = {"one.py": "# 你好 😀\ndef greet(name: str) -> str:\n    return name\n", "two.py": "from one import greet\n\ncount: int = greet('a')\n"}
_SCRIPT = {"one.ts": "// 你好 😀\nexport function greet(name: string): string { return name }\n", "two.ts": "import { greet } from './one'\n\nexport const count: number = greet('a')\n"}


def prove(server: AllowedServer, copy: Path, area: Path) -> None:
    """Raises ``ServerNotUsable`` or ``ToolRefused`` unless definition, uses and problems are all answered correctly."""
    given = allowed_of({**server.bound(), "folder": str(copy), "area": str(area)})
    files = _PYTHON if ".py" in given.server.languages else _SCRIPT
    ending = next(iter(given.server.languages))
    with TemporaryDirectory(prefix="pados-language-server-") as folder:
        root = Path(folder).resolve()
        for name, text in files.items():
            (root / name).write_text(text, encoding="utf-8", newline="\n")
        project = read_project(root, given.server.languages)
        before = files[f"two{ending}"].split("\n")[2].partition("greet")[0]
        places = ask(root, given, project, {"places": {"file": f"two{ending}", "line": 2, "before": before, "open": [f"one{ending}"]}})
        problems = ask(root, given, project, {"problems": {"files": sorted(files)}})
    for answer in (places.answer, problems.answer):
        if answer.detail == TOO_MANY:
            raise no_answer(answer)
    defined, _, bad = places.reader.places(places.answer.definition)
    used, _, _ = places.reader.places(places.answer.references)
    reported = {path: len(found) for path, found in problems.answer.problems.items()}
    right = [(item.path, item.line) for item in defined] == [(f"one{ending}", 2)] and len(used) == 3 and not bad
    if not right or reported != {f"one{ending}": 0, f"two{ending}": 1} or {places.answer.state, problems.answer.state} != {"DONE"}:
        raise ServerNotUsable("LANGUAGE_SERVER_DOES_NOT_WORK", places.answer.detail or problems.answer.detail)
