# SPDX-License-Identifier: AGPL-3.0-only
"""Which copies of uploads belong to nobody any more, because PADOS ended between writing the copy and recording its job.

Each upload has a small file ``<job id>.upload`` beside its copy, locked by the operating system from before the first
byte until the job is recorded. The lock ends with the process, however it ended. So a mark that can be locked belongs
to no running upload, and the name of the database inside it says who may know its job. A copy without a mark, or with
the mark of another database, is never touched.
"""
from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from pados.connectivity.storage import StoreLockTimeout, try_lock, unlock
from pados.identity.private_folders import make_private_folder

SUFFIX = ".upload"
_FLAGS = os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
_OWNER_BYTES = 64
_WAIT_SECONDS = 5.0  # for a clean-up that looks at the new, still empty mark at this moment


def _mark(root: Path, job: UUID) -> Path:
    return root / f"{job}{SUFFIX}"


def _lock(descriptor: int) -> None:
    until = time.monotonic() + _WAIT_SECONDS
    while not try_lock(descriptor):
        if time.monotonic() > until:
            raise StoreLockTimeout(StoreLockTimeout.code)
        time.sleep(0.01)


def _remove(mark: Path) -> None:
    with contextlib.suppress(OSError):  # a clean-up has it open just now, and removes it itself
        mark.unlink(missing_ok=True)


@contextmanager
def marked(root: Path, job: UUID, owner: str) -> Iterator[None]:
    """Around one upload, until its job is recorded or its copy is gone."""
    make_private_folder(root, parents=True, exist_ok=True)
    mark, recorded = _mark(root, job), False
    descriptor = os.open(mark, _FLAGS | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        _lock(descriptor)
        try:
            os.write(descriptor, owner.encode("ascii"))
            yield
            recorded = True
        finally:
            unlock(descriptor)
    finally:
        os.close(descriptor)
        if recorded or not (root / str(job)).exists():
            _remove(mark)


def _job_of(mark: Path) -> UUID | None:
    try:
        job = UUID(mark.stem)
    except ValueError:
        return None
    return job if mark.name == f"{job}{SUFFIX}" and not mark.is_symlink() else None


def _settled(mark: Path, job: UUID, owner: str, settle: Callable[[UUID], bool]) -> bool:
    descriptor = os.open(mark, _FLAGS)
    try:
        if not try_lock(descriptor):
            return False  # its upload is running
        try:
            return os.read(descriptor, _OWNER_BYTES + 1) == owner.encode("ascii") and settle(job)
        finally:
            unlock(descriptor)
    finally:
        os.close(descriptor)


def clean_up(root: Path, owner: str, settle: Callable[[UUID], bool]) -> None:
    """``settle`` gets each job whose upload ended without this process or another one, and says whether its mark may go.
    Behind a link there can be the folder of another installation, with a database of the same name: nothing is removed there."""
    if root.is_symlink() or root.is_junction():
        return
    for mark in sorted(root.glob(f"*{SUFFIX}")):
        job = _job_of(mark)
        try:
            if job is not None and _settled(mark, job, owner, settle):
                _remove(mark)
        except FileNotFoundError:
            continue  # its upload ended just now
