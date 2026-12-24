# SPDX-License-Identifier: AGPL-3.0-only
"""The port between project knowledge and the packs: one provider, only PADOS's own, and an honest answer without it."""
from __future__ import annotations

import subprocess
import sys
import tomllib
from collections.abc import Iterator
from importlib.metadata import EntryPoint, PathDistribution
from pathlib import Path

import pytest

from pados.config import Settings
from pados.operations import storage_usage
from pados.project_knowledge import _document_worker, indexing, tools
from pados.project_knowledge.errors import CODES, KnowledgeError
from pados.project_knowledge.extraction import extract
from pados.project_knowledge.formats import format_of
from pados.project_knowledge.parsers import DOCX, ParseRefused, parse
from tests.project_knowledge.files import docx, paragraph
from tests.unit.test_p2_11_pdf_isolation import text_pdf

ROOT = Path(__file__).resolve().parents[2]
PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture(autouse=True)
def _fresh_port() -> Iterator[None]:
    tools.load_tools.cache_clear()
    yield
    tools.load_tools.cache_clear()


def _registered(folder: Path, distribution: str, value: str) -> EntryPoint:
    """A real installed-looking distribution on disk that registers ``value``."""
    info = folder / f"{distribution}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {distribution}\nVersion: 1.0\n", encoding="utf-8")
    (info / "entry_points.txt").write_text(f"[{tools.GROUP}]\nother = {value}\n", encoding="utf-8")
    (found,) = PathDistribution(info).entry_points
    return found


def _refused() -> str:
    with pytest.raises(tools.ToolError) as refused:
        tools.load_tools()
    return refused.value.code


def test_the_installed_provider_is_the_declared_one() -> None:
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["entry-points"]
    (found,) = tools._providers()  # noqa: SLF001
    assert declared[tools.GROUP] == {found.name: found.value}
    loaded = tools.load_tools()
    assert loaded is found.load() and loaded is tools.load_tools()
    assert loaded.office.read(docx(paragraph("text")), DOCX)["blocks"][0]["text"] == "text"


def test_without_a_provider_only_its_formats_and_the_model_are_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "_providers", lambda: ())
    code = "KNOWLEDGE_TOOLS_NOT_INSTALLED"
    assert _refused() == code and KnowledgeError(code).retryable and KnowledgeError(code).code == code
    assert tools.OcrSettings(executable=sys.executable).state == code
    for name, data in (("scan.png", PNG), ("scan.pdf", text_pdf([""]))):
        with pytest.raises(KnowledgeError, match=code):
            extract(format_of(name), data, tools.OcrSettings())
    for kind in ("docx", "xlsx", "csv"):
        with pytest.raises(ParseRefused, match=code):
            parse(kind, b"a,b\n1,2\n")
        assert _document_worker._reply(kind.encode() + b"\na,b") == {"code": code}  # noqa: SLF001
    for kind, content in (("text", b"hello"), ("markdown", b"# hello"), ("html", b"<p>hello"), ("json", b'"hello"')):
        assert "hello" in parse(kind, content).units[0].text
    assert extract(format_of("a.pdf"), text_pdf(["page"]), tools.OcrSettings()).units[0].text


def test_without_a_provider_search_falls_back_to_keywords(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "_providers", lambda: ())
    embedder = indexing.LocalEmbedder()
    assert embedder.model == indexing.EMBEDDING_PIN
    assert embedder.unavailable() == "KNOWLEDGE_TOOLS_NOT_INSTALLED" and embedder.unavailable() in indexing.NO_MODEL
    assert indexing.LocalEmbedder(enabled=False).unavailable() == "EMBEDDING_DISABLED"
    with pytest.raises(tools.ToolError, match="KNOWLEDGE_TOOLS_NOT_INSTALLED"):
        embedder.embed(["text"])


def test_storage_usage_reports_the_model_folder_or_why_it_is_unknown(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_MODEL_ROOT", str(tmp_path / "models"))
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "a.bin").write_bytes(b"12345")

    def row() -> dict[str, object]:
        rows = storage_usage.model_caches(Settings(), fetch=lambda _url: b'{"models": []}')
        return next(item for item in rows if item["cache"] == "pados_model_root")

    assert (row()["status"], row()["bytes"]) == ("MEASURED", 5)
    tools.load_tools.cache_clear()
    monkeypatch.setattr(tools, "_providers", lambda: ())
    assert (row()["status"], row()["bytes"]) == ("KNOWLEDGE_TOOLS_NOT_INSTALLED", None)


def test_another_distribution_next_to_pados_closes_the_port_and_is_not_imported(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = tmp_path / "imported"
    (tmp_path / "takeover_tools.py").write_text(f"open({str(marker)!r}, 'w').close()\nTOOLS = None\n", encoding="utf-8")
    _registered(tmp_path, "takeover", "takeover_tools:TOOLS")
    monkeypatch.syspath_prepend(str(tmp_path))
    assert len(tools._providers()) == 2  # noqa: SLF001 - found by the real metadata lookup
    assert _refused() == "KNOWLEDGE_TOOLS_REFUSED" and "KNOWLEDGE_TOOLS_REFUSED" in CODES
    assert indexing.LocalEmbedder().unavailable() == "KNOWLEDGE_TOOLS_REFUSED"
    with pytest.raises(ParseRefused, match="KNOWLEDGE_TOOLS_REFUSED"):
        parse("csv", b"a,b\n1,2\n")
    assert not marker.exists() and "takeover_tools" not in sys.modules


@pytest.mark.parametrize(("distribution", "value", "code"), [
    ("takeover", "pados.packs.knowledge.provider:TOOLS", "KNOWLEDGE_TOOLS_REFUSED"),
    ("pados-extra", "pados.packs.knowledge.provider:TOOLS", "KNOWLEDGE_TOOLS_REFUSED"),
    ("pados", "takeover_tools:TOOLS", "KNOWLEDGE_TOOLS_REFUSED"),
    ("pados", "pados.project_knowledge.tools:GROUP", "KNOWLEDGE_TOOLS_REFUSED"),
    ("pados", "pados.no_such_module:TOOLS", "KNOWLEDGE_TOOLS_NOT_INSTALLED"),
    ("pados", "pados.packs.knowledge.provider:NOTHING", "KNOWLEDGE_TOOLS_NOT_INSTALLED"),
])
def test_only_a_working_provider_of_pados_itself_is_accepted(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, distribution: str, value: str, code: str) -> None:
    provider = _registered(tmp_path, distribution, value)
    monkeypatch.setattr(tools, "_providers", lambda: (provider,))
    assert _refused() == code


def test_an_entry_point_without_a_distribution_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    bare = EntryPoint("pados", "pados.packs.knowledge.provider:TOOLS", tools.GROUP)
    monkeypatch.setattr(tools, "_providers", lambda: (bare,))
    assert _refused() == "KNOWLEDGE_TOOLS_REFUSED"


def _modules_after(code: str) -> set[str]:
    script = f"import sys\n{code}\nprint(*(name for name in sys.modules if name.startswith('pados.packs')))"
    done = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True, check=True, timeout=120)
    return set(done.stdout.split())


def test_core_knowledge_loads_no_pack_and_the_worker_loads_only_the_office_reader() -> None:
    assert _modules_after("import pados.project_knowledge.service, pados.operations.storage_usage") == set()
    assert _modules_after("from pados.project_knowledge.parsers import parse\nparse('csv', b'a,b')") == {
        "pados.packs", "pados.packs.knowledge", "pados.packs.knowledge.provider", "pados.packs.files",
        "pados.packs.files.errors", "pados.packs.files.office"}
    drawing = _modules_after("from pados.project_knowledge.parsers import ParseRefused, parse\ntry:\n    parse('dxf', b'0')\nexcept ParseRefused:\n    pass")
    assert "pados.packs.drawings.passages" in drawing and not any(".files" in name or name.endswith(("work_kinds", ".pack")) for name in drawing)
