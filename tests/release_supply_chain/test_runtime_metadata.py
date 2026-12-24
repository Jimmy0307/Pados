# SPDX-License-Identifier: AGPL-3.0-only
"""The packaged runtime copies PADOS's source, so the build itself must write the metadata Core's port reads."""
from __future__ import annotations

import importlib.util
import sys
import tomllib
from importlib.metadata import PathDistribution
from pathlib import Path
from types import ModuleType

import pytest

from pados.project_knowledge import tools

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packages" / "scripts" / "build_runtime.py"


@pytest.fixture
def build(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("build_runtime", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_runtime_gets_the_entry_points_of_pyproject(build: ModuleType, tmp_path: Path) -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    written = PathDistribution(build.write_distribution_metadata(tmp_path / "src"))
    assert (written.name, written.version) == (project["name"], project["version"])
    found = {(item.group, item.name, item.value) for item in written.entry_points}
    assert found == {("console_scripts", "pados", project["scripts"]["pados"]),
                     (tools.GROUP, "pados", project["entry-points"][tools.GROUP]["pados"])}


def test_the_runtime_has_every_file_of_the_language_server_pack(build: ModuleType, tmp_path: Path) -> None:
    """Two of them are not imported but copied into the sandbox as source."""
    build.copy_app(tmp_path)
    names = {path.name for path in (ROOT / "src/pados/packs/language_servers").glob("*.py")}
    there = tmp_path / "src/pados/packs/language_servers"
    assert {"inside.py", "protocol.py"} <= names == {path.name for path in there.iterdir()}
    assert (tmp_path / "src/pados/cli/language_server.py").is_file()


def test_the_port_accepts_the_metadata_of_the_runtime(build: ModuleType, tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    build.write_distribution_metadata(tmp_path)
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    tools.load_tools.cache_clear()
    (provider,) = tools._providers()  # noqa: SLF001
    assert provider.dist is not None and Path(str(provider.dist.locate_file(""))) == tmp_path
    assert isinstance(tools.load_tools(), tools.KnowledgeTools)


def test_the_build_checks_the_port_in_the_finished_runtime() -> None:
    main = SCRIPT.read_text(encoding="utf-8").partition("def main()")[2]
    assert 'write_distribution_metadata(app / "src")' in main and "load_tools()" in main
