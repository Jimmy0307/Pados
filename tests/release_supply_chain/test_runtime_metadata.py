# SPDX-License-Identifier: AGPL-3.0-only
"""The packaged runtime copies PADOS's source, so the build itself must write the metadata Core's port reads."""
from __future__ import annotations

import hashlib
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
    assert "import pypdfium2" in main


def _wheel(folder: Path, names: list[str], *, missing: str = "") -> Path:
    dist = folder / "site" / "some-1.0.dist-info"
    for name in names:
        if name != missing:
            (dist / "licenses" / name).parent.mkdir(parents=True, exist_ok=True)
            (dist / "licenses" / name).write_text(name, encoding="utf-8")
    (dist / "METADATA").write_text("Name: some\nVersion: 1.0\n" + "".join(f"License-File: {name}\n" for name in names), encoding="utf-8")
    return dist


def test_every_license_that_a_wheel_names_is_shipped_whatever_its_name_is(build: ModuleType, tmp_path: Path) -> None:
    names = ["LICENSES/BSD-3-Clause.txt", "BUILD_LICENSES/freetype.txt", "BUILD_LICENSES/libjpeg_turbo.ijg", "LICENSE"]
    _wheel(tmp_path, names)
    notes = build.collect_licenses(tmp_path, {"site": "site", "stdlib": "Lib"}, None, tmp_path)
    shipped = tmp_path / "licenses" / "python-packages" / "some-1.0" / "licenses"
    assert {path.relative_to(shipped).as_posix() for path in shipped.rglob("*") if path.is_file()} == set(names)
    assert not [note for note in notes if "some-1.0" in note]


def test_a_license_that_is_named_and_missing_stops_the_build(build: ModuleType, tmp_path: Path) -> None:
    dist = _wheel(tmp_path, ["LICENSE", "BUILD_LICENSES/icu.txt"], missing="BUILD_LICENSES/icu.txt")
    with pytest.raises(SystemExit, match="LICENSE_FILE_MISSING some-1.0.dist-info: BUILD_LICENSES/icu.txt"):
        build.license_files(dist)


def test_both_runtimes_have_the_renderer_for_scanned_pdf_files(build: ModuleType) -> None:
    for platform in ("win32-x64", "linux-x64"):
        assert "pypdfium2" in build.parse_hashed_lock(build.hashed_lock_path(platform))


def test_pdfium_is_named_with_its_version_and_digest(build: ModuleType, tmp_path: Path) -> None:
    assert build.pdfium.record(tmp_path) is None
    folder = tmp_path / "pypdfium2_raw"
    folder.mkdir()
    (folder / "version.json").write_text('{"major": 1, "minor": 0, "build": 23, "patch": 4}', encoding="utf-8")
    with pytest.raises(SystemExit, match="PDFIUM_LIBRARY_MISSING"):
        build.pdfium.record(tmp_path)
    (folder / "pdfium.dll").write_bytes(b"library")
    item = build.pdfium.record(tmp_path)
    assert item["version"] == "1.0.23.4" and item["sha256"] == hashlib.sha256(b"library").hexdigest()
    text = "\n".join(build.pdfium.notice(item, "pypdfium2-9"))
    assert "1.0.23.4" in text and "FreeType Project" in text and "Independent JPEG Group" in text
