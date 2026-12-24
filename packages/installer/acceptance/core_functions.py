# SPDX-License-Identifier: AGPL-3.0-only
"""Functions that need more than the server: they run in the installed program, with its own Python and packages only."""
from __future__ import annotations

import zipfile
from io import BytesIO
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from hard_cases import check

if TYPE_CHECKING:
    from run import Run

_WRITE = """
import sys
from pathlib import Path
from pados.packs.files import blocks, excel, slides, word
from pados.pictures import contract, probe
folder, picture = Path(sys.argv[1]), Path(sys.argv[2])
made = blocks.parse("# Plan\\n\\nThe harbour opens in May. \u6e2f\u53e3\u4e94\u6708\u958b\u653e\u3002\\n\\n| a | b |\\n|---|---|\\n| 1 | 2 |\\n").blocks
(folder / "plan.docx").write_bytes(word.docx("Plan", made))
(folder / "plan.pptx").write_bytes(slides.pptx("Plan", slides.slides_of("Plan", made)))
(folder / "plan.xlsx").write_bytes(excel.xlsx("Plan", [excel.Sheet("Numbers", ((excel.Cell("a"), excel.Cell("b")), (excel.Cell("1"), excel.Cell("2"))))]))
drawn = probe.draw(probe.new_digits())
picture.write_bytes(drawn.data)
read = contract.prepare(picture.read_bytes())
assert (read.media_type, read.width, read.height) == (drawn.media_type, drawn.width, drawn.height)
"""


def _office_files(run: Run) -> list[str]:
    folder = run.root / "documents"
    folder.mkdir()
    python = run.program / "package" / "runtime" / "python" / "python.exe"
    done = run.call([str(python), "-I", "-B", "-X", "utf8", "-c", _WRITE, str(folder), str(run.root / "digits.png")], 120)
    check(done.returncode == 0, f"Office files and a picture are made: {done.stderr[-800:]!r}")
    check((run.root / "digits.png").read_bytes().startswith(b"\x89PNG"), "the picture is a PNG file")
    for path in folder.iterdir():
        with zipfile.ZipFile(BytesIO(path.read_bytes())) as package:
            check(package.testzip() is None and "[Content_Types].xml" in package.namelist(), f"{path.name} is whole")
    (folder / "\u4fe1.txt").write_text("The lighthouse is painted in June.", encoding="utf-8")
    return sorted(path.name for path in folder.iterdir())


def used(run: Run) -> dict[str, Any]:
    """Making a key and a Remote console needs a person at a terminal, so of these only the state before is asked for."""
    address = urlsplit(run.open()["address"])
    check(address.hostname == "localhost", f"the page has the name that a security key needs: {address.hostname}")
    check(run.pados("key", "list") == {"keys": []}, "no key yet")
    check(run.pados("remote", "status")["state"] == "NOT_SET_UP", "the Remote console is off")
    names = _office_files(run)
    _, listed = run.browser.request("GET", "/control/projects")
    project = next(item for item in listed["projects"] if item["name"] == "Before the upgrade")
    command = ("knowledge", "import-folder", str(run.root / "documents"), "--project", str(project["id"]), "--yes")
    first = run.pados(*command)
    check(sorted(item["path"] for item in first["results"] if item["status"] == "SUCCEEDED") == names, f"imported: {first['results']}")
    check(run.pados(*command)["results"] == [], "a second import brings nothing twice")
    return {"page": address.hostname, "files_made_and_imported": names, "picture_made_and_read": True}
