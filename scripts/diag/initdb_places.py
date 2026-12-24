# SPDX-License-Identifier: AGPL-3.0-only
"""Where can initdb make a cluster on this computer, and what does it say when it cannot?"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from pados.install import credentials, local_postgres
from pados.install.local_postgres import Cluster, Component, PostgresError

BUILT = next(path.parent for path in Path("packages/installer/build").rglob(local_postgres.MANIFEST))


def show(*command: str) -> None:
    done = subprocess.run(command, capture_output=True, text=True, errors="replace", check=False)
    print(f"$ {' '.join(command)}\n{done.stdout}{done.stderr}", flush=True)


def attempt(name: str, home: Path) -> None:
    print(f"\n===== {name}: {home}", flush=True)
    show("icacls", str(home))
    try:
        Cluster(home, Component(BUILT.resolve())).create(credentials.file_store(home), local_postgres.free_port())
        print(f"RESULT {name}: CREATED", flush=True)
    except PostgresError as error:
        print(f"RESULT {name}: {error.code}\n--- detail\n{error.detail}\n---", flush=True)
        log = home / "logs" / "postgres-setup.log"
        print("log bytes", log.stat().st_size if log.is_file() else "no log", flush=True)
        show("icacls", str(home / "data" / "postgres"))


print(sys.version, "code page", __import__("locale").getencoding(), "built", BUILT)
show("whoami", "/user")
show("whoami", "/groups")
show("powershell", "-NoProfile", "-Command", "(Get-Acl $env:TEMP).Owner; (Get-Acl .).Owner")
for program in ("initdb", "postgres"):
    show(str(BUILT.resolve() / "bin" / f"{program}.exe"), "--version")
show("icacls", str(BUILT))
private = Path(tempfile.mkdtemp(prefix="pados-0700-"))
attempt("private folder of Python (0700)", private)
plain = Path(os.environ["LOCALAPPDATA"]) / "pados-diag-plain"
plain.mkdir()
attempt("plain folder in LOCALAPPDATA", plain)
granted = Path(tempfile.mkdtemp(prefix="pados-granted-"))
show("icacls", str(granted), "/grant", f"{os.environ['USERNAME']}:(OI)(CI)F")
attempt("private folder with a right of the account itself", granted)
