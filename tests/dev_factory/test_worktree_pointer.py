# SPDX-License-Identifier: AGPL-3.0-only
"""The ``.git`` file of a linked worktree is read, and a ``.git`` that stands for another file of the computer is not."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from factory_support import git, make_repository

from pados.dev_factory import tree


def test_a_linked_worktree_leads_to_its_checkout(tmp_path: Path) -> None:
    main = make_repository(tmp_path / "main")
    git(main, "worktree", "add", "--quiet", str(tmp_path / "linked"))
    assert (tmp_path / "linked" / ".git").is_file()
    assert tree.project_folders(tmp_path / "linked") == (tmp_path / "linked", main)
    assert tree.project_folders(main) == (main,) and tree.project_folders(tmp_path) == (tmp_path,)


@pytest.mark.parametrize("kind", ["link", "second-name"])
def test_a_pointer_that_is_another_file_is_not_read(tmp_path: Path, kind: str) -> None:
    diary, project = tmp_path / "diary.txt", tmp_path / "project"
    project.mkdir()
    diary.write_text(f"gitdir: {tmp_path / 'other' / '.git' / 'worktrees' / 'x'}", encoding="utf-8")
    if kind == "link":
        try:
            (project / ".git").symlink_to(diary)
        except OSError as error:  # Windows without the right to make one
            pytest.skip(f"SYMLINK_PRIVILEGE_UNAVAILABLE: {error}")
    else:
        os.link(diary, project / ".git")
    assert tree.project_folders(project) == (project,)  # what the file says would add the other folder


def test_a_pointer_without_end_is_read_only_in_part(tmp_path: Path) -> None:
    said = f"gitdir: {tmp_path / 'other' / '.git' / 'worktrees' / 'x'}"
    (tmp_path / ".git").write_text(" " * tree.MAX_POINTER_BYTES + said, encoding="utf-8")
    assert tree.project_folders(tmp_path) == (tmp_path,)
