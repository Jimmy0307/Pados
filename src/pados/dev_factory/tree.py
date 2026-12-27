# SPDX-License-Identifier: AGPL-3.0-only
"""Candidates as Git objects. No worktree of the repository exists, and no agent output is ever read from a disk.

A worker's answer becomes blobs, the blobs a tree, and the tree is what gets checked, reviewed and committed. A tree id
names its complete content, so nothing that happens afterwards to any directory can change what is committed.

Git runs without the repository's hooks, without a file-system monitor, without user or system configuration and with
a fixed set of environment variables. Every setting of the repository that names a command (merge drivers, filters, an SSH
command and so on) is overridden, and nothing is fetched. Files are exported by reading blobs, never by a checkout: attributes, filters and
line-ending rules are not applied, and links are written as plain files.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from pados.dev_factory.plan import FactoryError
from pados.dev_factory.process import trusted_program
from pados.operability.host_program import search_path
from pados.release.secret_scan import scan_text

BRANCH_PREFIX = "pados-factory"
MAX_DIFF_CHARS = 60_000
MAX_PATH = 400
MAX_POINTER_BYTES = 64 * 1024
MAX_EXPORT_BYTES = 2 * 1024**3
_FILE, _PROGRAM, _LINK, _MODULE = "100644", "100755", "120000", "160000"
_CONFIG = ("safe.bareRepository=explicit", "log.showSignature=false", "core.hooksPath=/dev/null/none", "core.fsmonitor=false", "core.quotepath=false", "core.protectNTFS=true",
           "core.protectHFS=true", "gc.auto=0", "maintenance.auto=false", "commit.gpgsign=false",
           "user.name=PADOS development factory", "user.email=factory@local.invalid")
# Settings whose value Git runs, or that lead it to another computer. ``exit 1`` makes a merge driver report a conflict.
_NAMES_A_COMMAND = re.compile(
    r"merge\..+\.driver|filter\..+\.(clean|smudge|process)|diff\.external|diff\..+\.(command|textconv)|hook\..+\.(command|event)"
    r"|core\.(sshcommand|gitproxy|askpass|editor|pager|alternaterefscommand)|gpg\.(.+\.)?program|gpg\.ssh\.defaultkeycommand"
    r"|credential\.(.+\.)?helper|remote\..+\.(uploadpack|receivepack|vcs|proxy)|uploadpack\.packobjectshook|sequence\.editor|pager\..+",
    re.IGNORECASE | re.DOTALL)
_PASSED = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "TMPDIR", "PATHEXT")
_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9]|conin\$|conout\$)(\..*)?$", re.IGNORECASE)
_DOT_GIT = re.compile(r"^\.?git(~[0-9]+)?$", re.IGNORECASE)


def safe_path(path: str) -> bool:
    """A relative path that means the same file on every system and never a Git directory."""
    parts = path.split("/")
    return bool(path) and len(path) <= MAX_PATH and not any(ord(char) < 32 or char in '\\:*?"<>|' for char in path) and all(
        part not in ("", ".", "..") and len(part.encode("utf-8", "replace")) <= 255 and part == part.rstrip(". ") and not _RESERVED.match(part)
        and not (_DOT_GIT.match(part) and part.lower() != "git") for part in parts)


@dataclass(frozen=True)
class Entry:
    path: str
    mode: str
    blob: str


@dataclass(frozen=True)
class Export:
    """One directory holding exactly one tree. ``manifest`` is the SHA-256 over every path, mode and content."""

    directory: Path
    tree: str
    manifest: str


@dataclass(frozen=True)
class Repository:
    git_dir: Path
    branch: str
    index: Path  # the factory's own index file, beside the run's records
    environment: Mapping[str, str] = field(repr=False, default_factory=dict)
    project: tuple[Path, ...] = ()  # the folders whose content the project controls

    @classmethod
    def open(cls, root: Path, run_id: str, records: Path) -> Repository:
        if any(is_link(item) for item in (root, *root.parents)):
            raise FactoryError("REPOSITORY_PATH_IS_A_LINK")  # it could point elsewhere after the approval
        project = project_folders(root)
        env = {key: value for key, value in os.environ.items() if key.upper() in _PASSED} | {
            "PATH": search_path(os.environ.get("PATH", ""), project), "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_ATTR_NOSYSTEM": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_INDEX_FILE": str(records / "index"), "LC_ALL": "C"}
        asking = cls(root, "", records / "index", env, project)
        found = asking._git("rev-parse", "--path-format=absolute", "--git-common-dir", at=root)
        # Git would otherwise search the parent directories and open a repository nobody named.
        if asking._git("rev-parse", "--show-cdup", at=root).strip():
            raise FactoryError("REPOSITORY_IS_NOT_THE_TOP_DIRECTORY")
        git_dir = Path(found.decode("utf-8").strip())
        env |= asking._without_commands()
        return cls(git_dir, f"{BRANCH_PREFIX}/{run_id}/main", records / "index", env, project)

    def _without_commands(self) -> dict[str, str]:
        """Environment entries that override every setting of the repository that names a command. Listing runs nothing."""
        listed = self._git("config", "--list", "--name-only", "-z", at=self.git_dir).decode("utf-8", "surrogateescape").split("\0")
        named = [key for key in dict.fromkeys(listed) if _NAMES_A_COMMAND.fullmatch(key)]
        settings = [(key, "exit 1" if key.lower().startswith("merge.") else "") for key in named]
        settings += [(f"{key.rpartition('.')[0]}.enabled", "false") for key in named if key.lower().startswith("hook.")]
        if not settings:
            return {}
        return {"GIT_CONFIG_COUNT": str(len(settings)), **{f"GIT_CONFIG_{part}_{number}": pair[place] for number, pair in enumerate(settings)
                                                           for place, part in enumerate(("KEY", "VALUE"))}}

    def _git(self, *arguments: str, data: bytes = b"", at: Path | None = None, ok: tuple[int, ...] = (0,)) -> bytes:
        config = [part for item in _CONFIG for part in ("-c", item)]
        where = [] if at else [f"--git-dir={self.git_dir}"]
        try:
            # From inside the Git directory: no work tree is found, and no file of one is read.
            done = subprocess.run([trusted_program("git", self.project), *config, *where, *arguments], cwd=at or self.git_dir, env=dict(self.environment),
                                  input=data, capture_output=True, check=False, timeout=300)
        except (OSError, subprocess.TimeoutExpired):
            raise FactoryError("GIT_UNAVAILABLE") from None
        if done.returncode not in ok:
            raise FactoryError(f"GIT_{arguments[0].upper().replace('-', '_')}_FAILED")
        return done.stdout

    # -- reading ---------------------------------------------------------------------------------------------------
    def tree_of(self, commit: str) -> str:
        return self._git("rev-parse", "--verify", "--end-of-options", f"{commit}^{{tree}}").decode().strip()

    def commit_of(self, name: str, checkout: Path) -> str:
        """What ``name`` (such as HEAD) means in one checkout of the repository."""
        return self._git("rev-parse", "--verify", "--end-of-options", f"{name}^{{commit}}", at=checkout).decode().strip()

    def entries(self, tree: str) -> tuple[Entry, ...]:
        """Every file of a tree. Refused as a whole if one path could mean something else on this system."""
        found = []
        for line in self._git("ls-tree", "-r", "-z", "--full-tree", tree).decode("utf-8", "surrogateescape").split("\0"):
            if line:
                facts, _, path = line.partition("\t")
                mode, _kind, blob = facts.split()
                found.append(Entry(path, mode, blob))
        if not all(safe_path(item.path) for item in found) or _collides([item.path for item in found]):
            raise FactoryError("TREE_PATH_UNSAFE")
        return tuple(found)

    def blobs(self, names: Sequence[str]) -> dict[str, bytes]:
        """Contents by object id, each checked against its id."""
        if not names:
            return {}
        raw, at, result = self._git("cat-file", "--batch", data="\n".join(names).encode() + b"\n"), 0, {}
        for name in names:
            end = raw.index(b"\n", at)
            header = raw[at:end].split()
            if len(header) != 3 or header[1] != b"blob":
                raise FactoryError("GIT_OBJECT_MISSING")
            size = int(header[2])
            content = raw[end + 1:end + 1 + size]
            if blob_id(content, like=name) != name:
                raise FactoryError("GIT_OBJECT_DAMAGED")
            result[name], at = content, end + size + 2
        return result

    # -- writing ---------------------------------------------------------------------------------------------------
    def candidate(self, base: str, changes: Mapping[str, bytes | None]) -> str:
        """The tree ``base`` becomes with ``changes`` (None deletes). Existing files keep their mode; new ones are plain."""
        modes = {item.path: item.mode for item in self.entries(base)}
        lines = []
        for path, content in changes.items():
            if not safe_path(path) or modes.get(path, _FILE) not in (_FILE, _PROGRAM):
                raise FactoryError("CHANGE_PATH_UNSAFE")
            if content is None:
                lines.append(f"0 {'0' * len(base)}\t{path}")
            else:
                blob = self._git("hash-object", "-w", "--no-filters", "--stdin", data=content).decode().strip()
                lines.append(f"{modes.get(path, _FILE)} {blob}\t{path}")
        self._git("read-tree", "--empty")
        self._git("read-tree", base)
        self._git("update-index", "-z", "--index-info", data="".join(line + "\0" for line in lines).encode("utf-8"))
        tree = self._git("write-tree").decode().strip()
        self.entries(tree)  # also refuses names that differ only in case
        return tree

    def changed(self, base: str, tree: str) -> tuple[str, ...]:
        raw = self._git("diff-tree", "-r", "-z", "--no-renames", "--name-only", base, tree).decode("utf-8", "surrogateescape")
        return tuple(sorted(item for item in raw.split("\0") if item))

    def diff(self, base: str, tree: str) -> str:
        """The complete change. ``--text``: neither a NUL byte nor an attribute may turn it into "binary files differ"."""
        return self._git("diff-tree", "-r", "-p", "--text", "--no-renames", "--no-textconv", "--no-ext-diff", "--no-color",
                         "--src-prefix=a/", "--dst-prefix=b/", "--unified=3", base, tree).decode("utf-8", "replace")

    def commit(self, tree: str, parent: str, message: str) -> str:
        made = self._git("commit-tree", tree, "-p", parent, "-F", "-", data=message.encode("utf-8")).decode().strip()
        if self.tree_of(made) != tree:
            raise FactoryError("COMMIT_NOT_THE_CANDIDATE")
        return made

    def merged(self, onto: str, commit: str) -> str | None:
        """The tree of ``commit``'s change on top of ``onto``, or None if they conflict."""
        try:
            made = self._git("merge-tree", "--write-tree", "--no-messages", f"--merge-base={commit}^", onto, commit)
        except FactoryError:
            return None
        return made.decode("utf-8").strip()

    def commits_between(self, base: str, commit: str) -> tuple[str, ...]:
        return tuple(self._git("rev-list", "--reverse", f"{base}..{commit}").decode().split())

    def message(self, commit: str) -> bytes:
        return self._git("log", "-1", "--format=%B", "--end-of-options", commit)

    def origin(self, checkout: Path) -> str:
        """The address of the remote ``origin``, as text. Nothing is contacted."""
        return self._git("config", "--local", "--get", "remote.origin.url", at=checkout, ok=(0, 1)).decode("utf-8", "replace").strip()

    def ref(self, name: str) -> str | None:
        found = self._git("rev-parse", "--verify", "--quiet", f"refs/heads/{name}", ok=(0, 1)).decode().strip()
        return found or None

    def point(self, name: str, commit: str, *, expected: str | None) -> None:
        """Move one of the run's branches, only from where the factory left it."""
        if not name.startswith(f"{BRANCH_PREFIX}/"):
            raise FactoryError("BRANCH_NOT_OWNED")
        self._git("update-ref", f"refs/heads/{name}", commit, expected or "0" * len(commit))

    # -- exporting -------------------------------------------------------------------------------------------------
    def export(self, tree: str, directory: Path) -> Export:
        """Write a tree into an existing empty directory, then prove from the disk that it is that tree."""
        entries = self.entries(tree)
        contents = self.blobs(tuple(dict.fromkeys(item.blob for item in entries if item.mode != _MODULE)))
        if sum(len(contents[item.blob]) for item in entries if item.mode != _MODULE) > MAX_EXPORT_BYTES:
            raise FactoryError("TREE_TOO_LARGE")
        if any(directory.iterdir()):
            raise FactoryError("EXPORT_NOT_EMPTY")
        for item in entries:
            target = directory / PurePosixPath(item.path)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if item.mode == _MODULE:
                    target.mkdir()
                    continue
                with target.open("xb") as stream:  # never through an existing file or link
                    stream.write(contents[item.blob])
                if item.mode == _PROGRAM:
                    target.chmod(0o755)
            except OSError:  # for example a path too long for this system
                raise FactoryError("EXPORT_NOT_WRITTEN") from None
        return Export(directory, tree, self.verified(tree, directory))

    def verified(self, tree: str, directory: Path) -> str:
        """The manifest digest of ``directory`` if it holds exactly ``tree``; refused otherwise."""
        expected = {item.path: item for item in self.entries(tree) if item.mode != _MODULE}
        digest, seen = hashlib.sha256(), 0
        for folder, names, files in os.walk(directory):
            if any(is_link(Path(folder, name)) for name in names):  # os.walk goes into a junction
                raise FactoryError("EXPORT_NOT_THE_CANDIDATE")
            for name in files:
                path = Path(folder) / name
                item = expected.get(path.relative_to(directory).as_posix())
                if item is None or path.is_symlink() or path.stat().st_nlink != 1:
                    raise FactoryError("EXPORT_NOT_THE_CANDIDATE")
                seen += 1
        if seen != len(expected):
            raise FactoryError("EXPORT_NOT_THE_CANDIDATE")
        for relative, item in sorted(expected.items()):
            content = (directory / PurePosixPath(relative)).read_bytes()
            if blob_id(content, like=item.blob) != item.blob:
                raise FactoryError("EXPORT_NOT_THE_CANDIDATE")
            digest.update(f"{item.mode} {hashlib.sha256(content).hexdigest()} {relative}\n".encode())
        return digest.hexdigest()

    def unchanged(self, tree: str, directory: Path) -> bool:
        """Whether every file of ``tree`` still has its content after a check ran there. New files are allowed."""
        for item in self.entries(tree):
            if item.mode == _MODULE:
                continue
            path = directory / PurePosixPath(item.path)
            try:
                facts = path.lstat()
                if facts.st_nlink != 1 or any(is_link(directory / PurePosixPath(up)) for up in PurePosixPath(item.path).parents):
                    return False
                if not stat.S_ISREG(facts.st_mode) or facts.st_size > MAX_EXPORT_BYTES or blob_id(path.read_bytes(), like=item.blob) != item.blob:
                    return False
            except OSError:
                return False
        return True



def is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _pointer(path: Path) -> str:
    """The text of a ``.git`` file. A link, or a file with a second name, can be any file of this computer: it is not read."""
    seen = os.lstat(path)
    if is_link(path) or not stat.S_ISREG(seen.st_mode):
        return ""
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (seen.st_dev, seen.st_ino) or opened.st_nlink != 1:
            return ""
        return stream.read(MAX_POINTER_BYTES).decode("utf-8")


def project_folders(root: Path) -> tuple[Path, ...]:
    """``root`` and, when it is a linked worktree, the checkout it belongs to. Read from the files; Git is not started."""
    try:
        said = _pointer(root / ".git").removeprefix("gitdir:").strip()
        if not said or said.startswith(("//", "\\\\")):
            return (root,)
        main = next((item.parent for item in (root / said).parents if item.name.lower() == ".git"), None)
    except (OSError, ValueError):
        return (root,)
    return (root, main) if main else (root,)


def _collides(paths: Sequence[str]) -> bool:
    """Whether two files, or the directories they are in, differ only in case: one name on some systems."""
    spelled: dict[str, str] = {}
    for path in paths:
        parts = path.split("/")
        for end in range(1, len(parts) + 1):
            name = "/".join(parts[:end])
            if spelled.setdefault(name.casefold(), name) != name:
                return True
    return False


def blob_id(content: bytes, *, like: str) -> str:
    """Git's name for ``content``, in the hash the repository uses."""
    data = f"blob {len(content)}\0".encode() + content
    return hashlib.sha1(data, usedforsecurity=False).hexdigest() if len(like) == 40 else hashlib.sha256(data).hexdigest()


def outside(changed: Sequence[str], paths: Sequence[str]) -> tuple[str, ...]:
    """Changed files the task was not allowed to touch."""
    return tuple(item for item in changed
                 if not any(item == path or (path.endswith("/") and item.startswith(path)) for path in paths))


def secret_shaped(contents: Sequence[bytes]) -> bool:
    """Whether new file contents hold text shaped like a credential."""
    return any(scan_text("candidate", content.decode("utf-8", "replace")) for content in contents)
