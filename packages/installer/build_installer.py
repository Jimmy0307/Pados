# SPDX-License-Identifier: AGPL-3.0-only
"""Build the Windows setup program and the portable ZIP from packages that exist already.

    python packages/installer/build_postgres.py                       (the private PostgreSQL, once)
    python packages/scripts/build_runtime.py --platform win32-x64 --web-dist web/dist
    node packages/scripts/pack.js --out dist-npm --packages cli,runtime-win32-x64
    python packages/installer/build_installer.py --packages dist-npm --out dist-installer

Both results hold the same files: ``node/`` (node.exe only), ``cli/`` and ``package/`` (the two npm packages, unchanged),
``postgres/`` and a few small files. The gate in ``native_files.py`` refuses a file that is not whole, not for x64 or has a DLL
missing; ``pados-files.txt`` lists every file for the check before each start; ``digest_chain.py`` compares the files from the
archives to the ZIP. Nothing here is signed. Python 3.12 standard library only; runs on Windows x64.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "src")]

import build_launcher  # noqa: E402
import digest_chain  # noqa: E402
import file_list  # noqa: E402
from components import fetch, pinned, sha256_file, tree_digest, unpack_conda  # noqa: E402
from icon import write_icon  # noqa: E402
from native_files import NativeFileError  # noqa: E402

from pados.release.sbom import Component, SbomInputs, build_cyclonedx, content_uuid  # noqa: E402

POSTGRES = HERE / "build" / "postgres"
FOLDERS = ("node", "cli", "package", "postgres")
BUNDLED = ("postgresql", "pgvector", "vcruntime", "node", "nsis")
RUNTIME = "@pados-ai/runtime-win32-x64"
_DISK_BLOCK = 4096
ZIP_TIME = (2026, 1, 1, 0, 0, 0)
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-[a-z]+\.(\d+))?")

LAUNCH = '@start "" "%~dp0PADOS.exe" {command}\n'
SMALL_FILES = {
    "pados.cmd": '@echo off\n"%~dp0pados-run.exe" cli %*\n',
    "PADOS Terminal.cmd": ('@echo off\ntitle PADOS\nset "PATH=%~dp0;%PATH%"\ncd /d "%USERPROFILE%"\n'
                           'echo Type "pados help" to see the commands.\n"%SystemRoot%\\System32\\cmd.exe" /k\n'),
    "Set up AI.cmd": ('@echo off\ntitle PADOS - AI\ncd /d "%USERPROFILE%"\ncall "%~dp0pados.cmd" ai setup\necho.\npause\n'),
    "Start PADOS.cmd": LAUNCH.format(command="open"),
    "Stop PADOS.cmd": LAUNCH.format(command="stop"),
}
README = """PADOS {version} for Windows (64-bit)

Start:      "PADOS" in the Start menu, or PADOS.exe in the portable folder.
Stop:       "Stop PADOS" in the Start menu, or the file "Stop PADOS.cmd".
Turn on AI: "Set up AI" in the Start menu, or the file "Set up AI.cmd".
Commands:   "PADOS terminal", then: pados help
Your data:  %LOCALAPPDATA%\\PADOS (the portable folder uses the same place)
            To carry the data with the portable folder, make a folder with the name PADOS-Data beside PADOS.exe before the first start.
            Use only your own PADOS-Data: it can run code like a program.
This program is not signed. Compare its SHA-256 with the published one before you start it.
License:    AGPL-3.0-only (LICENSE, NOTICE); other parts: THIRD_PARTY_NOTICES.md

啟動：開始功能表的「PADOS」，或免安裝資料夾裡的「PADOS.exe」。
停止：開始功能表的「停止 PADOS」，或「Stop PADOS.cmd」。
設定 AI：開始功能表的「設定 AI」，或「Set up AI.cmd」。
指令：開啟「PADOS 終端機」，輸入 pados help
資料：%LOCALAPPDATA%\\PADOS（免安裝版也使用同一個位置）
      若要讓資料跟著免安裝資料夾一起移動，請在第一次啟動前，在 PADOS.exe 旁邊建立名為 PADOS-Data 的資料夾。
      只使用您自己的 PADOS-Data：它和程式一樣可以執行程式碼。
本程式沒有數位簽章。啟動前請先比對 SHA-256 與公布的值是否相同。
"""


def unpack_package(packages: Path, prefix: str, target: Path) -> dict[str, Any]:
    """One npm package of ``pack.js``, checked against the digest file next to it."""
    found = sorted(packages.glob(f"{prefix}-[0-9]*.tgz"))
    if len(found) != 1:
        raise SystemExit(f"PACKAGE_NOT_CLEAR {prefix}: {len(found)} files in {packages}")
    expected = found[0].with_name(found[0].name + ".sha256").read_text(encoding="ascii").split()[0]
    if sha256_file(found[0]) != expected:
        raise SystemExit(f"SHA256_MISMATCH {found[0].name}")
    unpacked = target.with_name(target.name + ".unpacked")
    with tarfile.open(found[0]) as archive:
        archive.extractall(unpacked, filter="data")
    (unpacked / "package").replace(target)
    unpacked.rmdir()
    document: dict[str, Any] = json.loads((target / "package.json").read_text(encoding="utf-8"))
    return document


def check_runtime(package: Path) -> str:
    runtime = package / "runtime"
    manifest = json.loads((runtime / "app" / "runtime-manifest.json").read_text(encoding="utf-8"))
    actual = tree_digest(runtime, frozenset({"app/runtime-manifest.json"}))
    if actual["digest"] != manifest["files"]["digest"] or not (runtime / "python" / "pythonw.exe").is_file():
        raise SystemExit("RUNTIME_NOT_COMPLETE")
    return str(actual["digest"])


def check_postgres(folder: Path) -> str:
    """The component must be the one that the pins of this checkout describe."""
    record = json.loads((folder / "component.json").read_text(encoding="utf-8"))
    pins = pinned()
    same = all(record[name]["sha256"] == pins[name]["sha256"] for name in ("postgresql", "pgvector", "vcruntime"))
    actual = tree_digest(folder, frozenset({"component.json"}))
    notices = (folder / "licenses" / "NOTICES.md").read_bytes() == (HERE / "POSTGRES_NOTICES.md").read_bytes()
    if not same or not notices or actual["digest"] != record["files"]["digest"]:
        raise SystemExit("POSTGRES_COMPONENT_NOT_CURRENT: run packages/installer/build_postgres.py")
    return str(actual["digest"])


def stage_node(target: Path) -> None:
    archive = fetch("node")
    target.mkdir()
    with zipfile.ZipFile(archive) as bundle:
        top = bundle.namelist()[0].split("/")[0]
        for name in ("node.exe", "LICENSE"):
            (target / name).write_bytes(bundle.read(f"{top}/{name}"))


def notices(stage: Path) -> str:
    runtime = (stage / "package" / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    postgres = (HERE / "POSTGRES_NOTICES.md").read_text(encoding="utf-8")
    rows = "\n".join(f"| {name} | {item['version']} | {item['license']} | {item['homepage']} |"
                     for name, item in sorted(pinned().items()) if name in {"node", "nsis"})
    others = f"# Other parts\n\n| Part | Version | License | Homepage |\n|---|---|---|---|\n{rows}\n\nThe license of Node.js, " \
             "with those of the parts inside it, is `node/LICENSE`. The setup program itself was made with NSIS.\n"
    return "\n\n".join(text.replace("\r\n", "\n").strip() for text in (runtime, postgres, others)) + "\n"


def stage_all(packages: Path, stage: Path) -> tuple[str, dict[str, str]]:
    stage.mkdir(parents=True)
    cli = unpack_package(packages, "pados-ai-cli", stage / "cli")
    runtime = unpack_package(packages, "pados-ai-runtime-win32-x64", stage / "package")
    if cli["version"] != runtime["version"] or runtime["name"] != RUNTIME:
        raise SystemExit("PACKAGES_DO_NOT_MATCH")
    version = str(cli["version"])
    if version in json.loads((ROOT / "packages" / "released-versions.json").read_text(encoding="utf-8"))["versions"]:
        raise SystemExit(f"VERSION_ALREADY_RELEASED {version}: raise it first (packages/scripts/pack.js has the same rule)")
    shutil.copytree(POSTGRES, stage / "postgres")
    stage_node(stage / "node")
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(stage / "cli" / name, stage / name)
    for name, text in SMALL_FILES.items():
        (stage / name).write_text(text, encoding="ascii", newline="\r\n")
    (stage / "README.txt").write_text(README.format(version=version), encoding="utf-8-sig", newline="\r\n")
    (stage / "THIRD_PARTY_NOTICES.md").write_text(notices(stage), encoding="utf-8", newline="\n")
    write_icon(stage / "pados.ico")
    seal(stage)
    return version, {"runtime": check_runtime(stage / "package"), "postgres": check_postgres(stage / "postgres")}


def seal(stage: Path) -> None:
    """The start programs, the gate for native files, and the list that every start compares the files with."""
    launchers = build_launcher.current()
    for name in build_launcher.PROGRAMS:
        shutil.copyfile(launchers / name, stage / name)
    try:
        windows = file_list.windows_parts(stage) | build_launcher.windows_parts()
    except NativeFileError as error:
        raise SystemExit(f"PROGRAM_NOT_COMPLETE\n{error}") from None
    file_list.write(stage, windows)


def installer_sbom(stage: Path, version: str, timestamp: str) -> dict[str, Any]:
    """The parts of the installer, followed by the inventory that the runtime package carries itself."""
    parts = tuple(Component(ecosystem="generic", name=name, version=item["version"], purl=f"pkg:generic/{name}@{item['version']}",
                            bom_ref=f"pkg:generic/{name}@{item['version']}", license=item["license"], scope="required",
                            hashes=(("SHA-256", item["sha256"]),), download=item["url"])
                  for name, item in sorted(pinned().items()) if name in BUNDLED)
    inner = json.loads((stage / "package" / "sbom.cdx.json").read_text(encoding="utf-8"))
    runtime = inner["metadata"]["component"]
    root = Component(ecosystem="generic", name="pados-windows", version=version, purl=f"pkg:generic/pados-windows@{version}",
                     bom_ref=f"pkg:generic/pados-windows@{version}", license="AGPL-3.0-only")
    outer = build_cyclonedx(SbomInputs(root=root, components=parts, source_digests=(),
                                       root_depends_on=tuple(part.bom_ref for part in parts)), timestamp=timestamp)
    first, *rest = outer["dependencies"]
    known = {part.bom_ref for part in parts}  # the C++ runtime is a part of the runtime package, too
    document = {**outer, "components": [*outer["components"], runtime, *(item for item in inner["components"] if item["bom-ref"] not in known)],
                "dependencies": [{**first, "dependsOn": sorted([*first["dependsOn"], runtime["bom-ref"]])}, *rest,
                                 *(item for item in inner["dependencies"] if item["ref"] not in known)]}
    bare = {key: value for key, value in document.items() if key != "serialNumber"}
    bare["metadata"] = {key: value for key, value in bare["metadata"].items() if key != "timestamp"}
    return {**document, "serialNumber": f"urn:uuid:{content_uuid(bare)}"}


def write_zip(stage: Path, target: Path, folder: str) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in sorted(item for item in stage.rglob("*") if item.is_file()):
            info = zipfile.ZipInfo(f"{folder}/{path.relative_to(stage).as_posix()}", ZIP_TIME)
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            with path.open("rb") as source, bundle.open(info, "w") as out:
                shutil.copyfileobj(source, out, 1 << 20)


def windows_version(version: str) -> str:
    match = VERSION.fullmatch(version)
    if match is None:
        raise SystemExit(f"VERSION_NOT_USABLE {version}")
    return ".".join(part or "0" for part in match.groups())


def home_limit(stage: Path, version: str) -> int:
    """How long PADOS_HOME may be: the copy of the runtime in it has the longest names (packages/cli/lib/runtime.js)."""
    runtime = stage / "package" / "runtime"
    inner = max((len(path.relative_to(runtime).as_posix()) for path in runtime.rglob("*") if path.is_file()), default=0)
    return longest_home(version, inner)


def longest_home(version: str, inner: int) -> int:
    """``inner``: characters of the longest name in the runtime."""
    return file_list.WINDOWS_MAX_PATH - len(f"\\runtime\\{version}+{'0' * 12}.partial-{'0' * 7}\\") - inner


def needed_megabytes(stage: Path) -> int:
    """What the files take on a disk, which gives them whole blocks."""
    blocks = sum(-(-path.stat().st_size // _DISK_BLOCK) for path in stage.rglob("*") if path.is_file())
    return -(-blocks * _DISK_BLOCK // 2**20)


def write_setup(stage: Path, target: Path, version: str, work: Path, *, fast: bool = False) -> None:
    maker = unpack_conda(fetch("nsis"), work / "nsis")
    programs = list(maker.rglob("makensis.exe"))
    program = next(path for path in programs if path.parent.name.lower() == "bin") if len(programs) > 1 else programs[0]
    files = work / "files.nsh"
    names = sorted(path.name for path in stage.iterdir() if path.is_file())
    each = "".join(f'  !insertmacro ${{ACTION}} "{name}"\n' for name in names)
    files.write_text(f"!macro EachFile ACTION\n{each}!macroend\n", encoding="utf-8", newline="\n")
    build = sha256_file(stage / file_list.NAME)[:8]
    values = {"STAGE": stage, "OUT": target, "VERSION": version, "VERSION4": windows_version(version), "ICON": stage / "pados.ico",
              "TEXTS": HERE / "texts.nsh", "FILES": files, "STRAYS": HERE / "strays.nsh", "COMMON": HERE / "common.nsh", "REMOVAL": HERE / "removal.nsh",
              "COPYING": HERE / "copying.nsh",
              "GUARD": HERE / "guard.ps1", "LAUNCHER": stage / "PADOS.exe",
              "BUILD": build, "PROGRAM_MAX": file_list.longest_folder(stage) - len(f"\\new-{build}"), "HOME_MAX": home_limit(stage, version),
              "NEEDED_MB": needed_megabytes(stage)}
    command = [str(program), "/NOCONFIG", "/V2", "/WX", "/INPUTCHARSET", "UTF8", *(["/DFAST"] if fast else []),
               *(f"/D{key}={value}" for key, value in values.items()),
               str(HERE / "pados.nsi")]
    done = subprocess.run(command, cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if done.returncode != 0:
        raise SystemExit(f"SETUP_NOT_BUILT\n{done.stdout[-4000:]}\n{done.stderr[-2000:]}")


def _commit() -> dict[str, Any]:
    def git(*arguments: str) -> str:
        return subprocess.run(["git", *arguments], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()

    return {"commit": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain", "--untracked-files=no"))}


def package_digests(packages: Path) -> dict[str, str]:
    """The two packages that a setup is made of."""
    return {path.name: sha256_file(path) for name in ("cli", "runtime-win32-x64")
            for path in sorted(packages.glob(f"pados-ai-{name}-[0-9]*.tgz"))}


def quick_setup(packages: Path, out: Path) -> Path:
    """Only the setup program, made quickly: for the other versions that the acceptance run needs."""
    version, _ = stage_all(packages, out / ".work" / "stage")
    setup = out / f"PADOS-Setup-{version}-x64.exe"
    write_setup(out / ".work" / "stage", setup, version, out / ".work", fast=True)
    shutil.rmtree(out / ".work")
    return setup


def build(packages: Path, out: Path) -> dict[str, Any]:
    if sys.platform != "win32":
        raise SystemExit("WINDOWS_ONLY")
    out.mkdir(parents=True, exist_ok=True)
    work = out / ".work"
    if work.exists():
        shutil.rmtree(work)
    version, digests = stage_all(packages, work / "stage")
    if not {path.name for path in (work / "stage").iterdir() if path.is_dir()} == set(FOLDERS):
        raise SystemExit("STAGE_NOT_AS_EXPECTED")
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    setup, portable = out / f"PADOS-Setup-{version}-x64.exe", out / f"PADOS-{version}-windows-x64.zip"
    sbom = out / f"PADOS-{version}-windows-x64.cdx.json"
    write_zip(work / "stage", portable, f"PADOS-{version}")
    chain = digest_chain.compare(packages, work / "stage", portable)
    write_setup(work / "stage", setup, version, work)
    sbom.write_text(json.dumps(installer_sbom(work / "stage", version, now), indent=2, sort_keys=True) + "\n", encoding="utf-8",
                    newline="\n")
    results = [{"file": path.name, "bytes": path.stat().st_size, "sha256": sha256_file(path)} for path in (setup, portable, sbom)]
    (out / "SHA256SUMS-windows-installer.txt").write_text(
        "".join(f"{item['sha256']}  {item['file']}\n" for item in results), encoding="ascii", newline="\n")
    report = {"schema": "pados.installer.report.v1", "version": version, "built_at": now, "source": _commit(), "signed": False,
              "packages": package_digests(packages),
              "digests": {**digests, "files": sha256_file(work / "stage" / file_list.NAME)}, "digest_chain": chain, "components": {name: pinned()[name] for name in BUNDLED}, "files": results}
    (out / "installer-report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    shutil.rmtree(work)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--packages", type=Path, help="folder with the .tgz files of pack.js")
    parser.add_argument("--fetch", action="store_true", help="only fetch the pinned NSIS, which the tests of the setup need")
    parser.add_argument("--out", type=Path, default=ROOT / "dist-installer")
    options = parser.parse_args()
    if options.fetch:
        sys.stdout.write(f"{fetch('nsis')}\n")
        return 0
    if options.packages is None:
        parser.error("--packages is required")
    sys.stdout.write(json.dumps(build(options.packages.resolve(), options.out.resolve())["files"], indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
