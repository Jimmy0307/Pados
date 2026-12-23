# SPDX-License-Identifier: AGPL-3.0-only
"""Build the private PostgreSQL + pgvector of the Windows installer into packages/installer/build/postgres/.

Takes the pinned EnterpriseDB binaries (only the programs, libraries and extensions PADOS uses), compiles pgvector from
its pinned source with Microsoft Visual C++, and puts the Visual C++ runtime next to the programs, because a new Windows
does not have it. The build ends when a program would need a library that is neither in the package nor part of Windows.

Must run on Windows x64 with the Visual C++ build tools (hosted ``windows-latest`` runners have them).
Usage: python packages/installer/build_postgres.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

from components import HERE, fetch, pinned, sha256_file, tree_digest, unpack_conda

OUTPUT = HERE / "build" / "postgres"
LGPL_TEXT = HERE.parent / "scripts" / "vendor" / "licenses" / "LGPL-2.1.txt"
MANIFEST = "component.json"
PROGRAMS = ("postgres", "initdb", "pg_ctl", "pg_dump", "pg_restore", "psql", "pg_isready", "pg_controldata")
LIBRARIES = ("icudt77", "icuin77", "icuuc77", "libcrypto-3-x64", "libiconv-2", "libintl-9", "liblz4", "libpq",
             "libssl-3-x64", "libxml2", "libzstd", "zlib1")
MODULES = ("dict_snowball", "libpqwalreceiver", "pgcrypto", "pgoutput", "plpgsql")
EXTENSIONS = ("pgcrypto", "plpgsql")
CRT = ("msvcp140", "vcruntime140", "vcruntime140_1")
SHARE_LEFT_OUT = {"doc", "locale", "extension"}  # messages stay English; codes and logs do not depend on them
WINDOWS_OWN = re.compile(r"^(api-ms-win-|(kernel32|user32|advapi32|ws2_32|shell32|crypt32|bcrypt|secur32|wldap32|"
                         r"netapi32|dbghelp|ole32|gdi32)\.dll$)")
VSWHERE = Path("C:/Program Files (x86)/Microsoft Visual Studio/Installer/vswhere.exe")


def visual_studio() -> Path:
    found = subprocess.run(
        [str(VSWHERE), "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
         "-property", "installationPath"], capture_output=True, text=True, check=True).stdout.strip()
    if not found:
        raise SystemExit("MSVC_NOT_FOUND: install the Visual C++ build tools")
    return Path(found.splitlines()[0])


def compiler_environment(studio: Path) -> dict[str, str]:
    batch = studio / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    output = subprocess.run(f'"{batch}" >nul && set', shell=True, capture_output=True, text=True, check=True).stdout  # noqa: S602
    environment = dict(line.split("=", 1) for line in output.splitlines() if "=" in line[1:])
    # The same compiler makes the same file: no time stamps in it.
    return {**environment, "CL": "/Brepro", "LINK": "/Brepro"}


def build_pgvector(postgres: Path, work: Path, environment: dict[str, str]) -> Path:
    with tarfile.open(fetch("pgvector")) as bundle:
        bundle.extractall(work, filter="data")
    (source,) = work.glob("pgvector-*")
    done = subprocess.run(["nmake", "/NOLOGO", "/F", "Makefile.win", f"PGROOT={postgres}"], cwd=source,
                          env=environment, shell=True, capture_output=True, text=True, check=False)  # noqa: S602
    if done.returncode != 0 or not (source / "vector.dll").is_file():
        raise SystemExit(f"PGVECTOR_BUILD_FAILED\n{done.stdout[-3000:]}{done.stderr[-1000:]}")
    return source


def copy_postgres(source: Path, target: Path) -> None:
    for name in ("bin", "lib", "share/extension"):
        (target / name).mkdir(parents=True)
    for name in PROGRAMS:
        shutil.copy2(source / "bin" / f"{name}.exe", target / "bin")
    for name in LIBRARIES:
        shutil.copy2(source / "bin" / f"{name}.dll", target / "bin")
    conversions = [path for path in (source / "lib").glob("*_and_*.dll")]  # client encodings of dumps and drivers
    for path in [*(source / "lib" / f"{name}.dll" for name in MODULES), *conversions]:
        shutil.copy2(path, target / "lib")
    for path in (source / "share").iterdir():
        if path.name not in SHARE_LEFT_OUT:
            shutil.copytree(path, target / "share" / path.name) if path.is_dir() else shutil.copy2(path, target / "share")
    for name in EXTENSIONS:
        for path in (source / "share" / "extension").glob(f"{name}*"):
            shutil.copy2(path, target / "share" / "extension")


def add_pgvector(source: Path, target: Path) -> None:
    shutil.copy2(source / "vector.dll", target / "lib")
    # "trusted": the owner of a database may add the extension. So PADOS works without a superuser.
    control = (source / "vector.control").read_text(encoding="utf-8")
    if "trusted" in control:
        raise SystemExit("PGVECTOR_CONTROL_CHANGED: check whether PADOS still has to add 'trusted'")
    (target / "share" / "extension" / "vector.control").write_text(
        control.rstrip("\n") + "\ntrusted = true\n", encoding="utf-8", newline="\n")
    for path in (source / "sql").glob("vector--*.sql"):
        shutil.copy2(path, target / "share" / "extension")


def add_licenses(postgres: Path, pgvector: Path, crt: Path, target: Path) -> None:
    licenses = target / "licenses"
    licenses.mkdir()
    shutil.copy2(postgres / "server_license.txt", licenses / "PostgreSQL-LICENSE.txt")
    shutil.copy2(postgres / "commandlinetools_3rd_party_licenses.txt", licenses / "PostgreSQL-third-party-licenses.txt")
    shutil.copy2(pgvector / "LICENSE", licenses / "pgvector-LICENSE.txt")
    shutil.copy2(crt / "info" / "licenses" / "LICENSE.TXT", licenses / "Microsoft-VC-Runtime-LICENSE.txt")
    shutil.copy2(LGPL_TEXT, licenses / LGPL_TEXT.name)
    shutil.copy2(HERE / "POSTGRES_NOTICES.md", licenses / "NOTICES.md")


def check_dependencies(target: Path, studio: Path) -> None:
    (dumpbin, *_) = sorted((studio / "VC" / "Tools" / "MSVC").glob("*/bin/Hostx64/x64/dumpbin.exe"), reverse=True)
    present = {path.name.lower() for path in (target / "bin").iterdir()}
    for path in [*(target / "bin").iterdir(), *(target / "lib").glob("*.dll")]:
        listing = subprocess.run([str(dumpbin), "/nologo", "/dependents", str(path)], capture_output=True, text=True,
                                 check=True).stdout
        needed = {line.strip().lower() for line in listing.splitlines() if re.match(r"^\s+\S+\.(dll|exe)\s*$", line, re.I)}
        missing = {name for name in needed - present if not WINDOWS_OWN.match(name)}
        if missing:
            raise SystemExit(f"LIBRARY_MISSING {path.name} needs {', '.join(sorted(missing))}")


def check_signature(program: Path) -> str:
    """EnterpriseDB publishes no digest, so its signature is checked as well as our own pin."""
    script = "$s = Get-AuthenticodeSignature -LiteralPath $env:PADOS_CHECK_FILE; \"$($s.Status)|$($s.SignerCertificate.Subject)\""
    # Without PSModulePath: one that PowerShell 7 left behind makes Windows PowerShell load modules it cannot use.
    environment = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
    answer = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], check=True,
                            capture_output=True, text=True, env={**environment, "PADOS_CHECK_FILE": str(program)}).stdout.strip()
    status, _, subject = answer.partition("|")
    if status != "Valid" or "O=EnterpriseDB Corporation" not in subject:
        raise SystemExit(f"SIGNATURE_REFUSED {program.name}: {answer}")
    return subject


def write_manifest(target: Path, signer: str) -> dict[str, object]:
    items = pinned()
    manifest: dict[str, object] = {
        "schema": "pados.installer.postgres.v1", "platform": "win32-x64",
        "postgresql": {key: items["postgresql"][key] for key in ("version", "url", "sha256")} | {"signed_by": signer},
        "pgvector": {key: items["pgvector"][key] for key in ("version", "url", "sha256")}
        | {"vector_dll_sha256": sha256_file(target / "lib" / "vector.dll")},
        "vcruntime": {key: items["vcruntime"][key] for key in ("version", "url", "sha256")},
        "files": tree_digest(target, frozenset({MANIFEST})),
    }
    (target / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return manifest


def build(output: Path = OUTPUT) -> dict[str, object]:
    if sys.platform != "win32":
        raise SystemExit("WINDOWS_ONLY")
    studio = visual_studio()
    with tempfile.TemporaryDirectory(prefix="pados-pg-", ignore_cleanup_errors=True) as scratch:
        work = Path(scratch)
        with zipfile.ZipFile(fetch("postgresql")) as archive:
            wanted = [name for name in archive.namelist()
                      if name.startswith(("pgsql/bin/", "pgsql/lib/", "pgsql/share/", "pgsql/include/"))
                      or name in {"pgsql/server_license.txt", "pgsql/commandlinetools_3rd_party_licenses.txt"}]
            archive.extractall(work, wanted)
        postgres = work / "pgsql"
        signer = check_signature(postgres / "bin" / "postgres.exe")
        pgvector = build_pgvector(postgres, work, compiler_environment(studio))
        crt = unpack_conda(fetch("vcruntime"), work / "crt")
        shutil.rmtree(output, ignore_errors=True)
        copy_postgres(postgres, output)
        add_pgvector(pgvector, output)
        for name in CRT:
            shutil.copy2(crt / f"{name}.dll", output / "bin")
        add_licenses(postgres, pgvector, crt, output)
    check_dependencies(output, studio)
    return write_manifest(output, signer)


if __name__ == "__main__":
    sys.stdout.write(json.dumps(build(), indent=2) + "\n")
