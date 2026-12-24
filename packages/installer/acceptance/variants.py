# SPDX-License-Identifier: AGPL-3.0-only
"""Two more versions of the packages for the acceptance run: an older one, whose operational schema is one revision behind,
and a newer one, whose migration fails. Both are made from the real packages; they are test material, never a release."""
from __future__ import annotations

import hashlib
import json
import sys
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import file_list  # noqa: E402
from components import sha256_file, tree_digest  # noqa: E402

HEAD, BEFORE = "20261224_0027_schedules", "20261224_0026"
BROKEN = "20991231_9999"
OLDER_VERSION, BROKEN_VERSION = "0.0.9-alpha.1", "0.9.0-alpha.1"
MIGRATION = f'''"""A migration that fails, for the acceptance run."""
from alembic import op

revision = "{BROKEN}"
down_revision = "{HEAD}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE left_by_the_broken_update (id integer)")
    op.get_bind().commit()
    op.execute("SELECT 1 / 0")


def downgrade() -> None:
    raise RuntimeError
'''


def _new_head(app: Path, old: str, new: str) -> None:
    config = app / "src" / "pados" / "config.py"
    text = config.read_text(encoding="utf-8")
    line = f'OPERATIONAL_REVISION_DEFAULT = "{old}"'
    if text.count(line) != 1:
        raise SystemExit("OPERATIONAL_HEAD_CHANGED: adjust HEAD and BEFORE in variants.py")
    config.write_text(text.replace(line, f'OPERATIONAL_REVISION_DEFAULT = "{new}"'), encoding="utf-8", newline="\n")
    for compiled in (config.parent / "__pycache__").glob("config.*.pyc"):
        compiled.unlink()  # the packaged bytecode is used without a look at the source


def _older(app: Path) -> None:
    _new_head(app, HEAD, BEFORE)
    for path in (app / "migrations" / "versions").glob(f"{HEAD}*.py"):
        path.unlink()


def _broken(app: Path) -> None:
    _new_head(app, HEAD, BROKEN)
    (app / "migrations" / "versions" / f"{BROKEN}_broken.py").write_text(MIGRATION, encoding="utf-8", newline="\n")


def _repack(source: Path, target: Path, version: str, change: Callable[[Path], None] | None) -> None:
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        with tarfile.open(source) as archive:
            archive.extractall(folder, filter="data")
        package = Path(folder) / "package"
        document = json.loads((package / "package.json").read_text(encoding="utf-8"))
        document["version"] = version
        if change is not None:
            app = package / "runtime" / "app"
            change(app)
            manifest_file = app / "runtime-manifest.json"
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            manifest["package_version"] = version
            runtime, own = package / "runtime", "app/runtime-manifest.json"
            each = {name: [size, digest] for name, (size, digest) in file_list.entries(runtime).items() if name != own}
            manifest["files"] = {**tree_digest(runtime, frozenset({own})), "each": each}
            manifest_file.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
        else:
            document["optionalDependencies"] = {name: version for name in document["optionalDependencies"]}
        (package / "package.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8", newline="\n")
        with tarfile.open(target, "w:gz", compresslevel=1) as archive:
            archive.add(package, "package")
    target.with_name(target.name + ".sha256").write_text(f"{sha256_file(target)}  {target.name}\n", encoding="ascii")


def make(packages: Path, out: Path, name: str) -> Path:
    """The two packages as version ``older`` or ``broken``, in ``out``."""
    version, change = {"older": (OLDER_VERSION, _older), "broken": (BROKEN_VERSION, _broken)}[name]
    out.mkdir(parents=True)
    for prefix, edit in (("pados-ai-cli", None), ("pados-ai-runtime-win32-x64", change)):
        source = next(iter(packages.glob(f"{prefix}-[0-9]*.tgz")))
        _repack(source, out / f"{prefix}-{version}.tgz", version, edit)
    return out


def fingerprint(folder: Path) -> str:
    """Names, sizes and times below ``folder``: shows that a test did not touch it. Reads no content."""
    if not folder.is_dir():
        return "ABSENT"
    index = hashlib.sha256()
    for path in sorted(folder.iterdir()):
        status = path.stat()
        index.update(f"{path.name}\0{status.st_size}\0{status.st_mtime_ns}\n".encode())
    return index.hexdigest()
