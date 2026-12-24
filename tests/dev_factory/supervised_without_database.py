# SPDX-License-Identifier: AGPL-3.0-only
"""``pados.dev_factory.supervised`` as the server starts it, on a computer without a database.

A file ``RAISED`` beside the run stands for a person who raised the project's level."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from pados.config import Settings
from pados.dev_factory import project_level, supervised
from pados.enterprise.classification import DataClassification


def projects(settings: Settings) -> tuple[project_level.Project, ...]:
    assert settings.db_password == "synthetic-from-the-server"
    here = Path.cwd()
    repository = json.loads((here / "plan.json").read_text(encoding="utf-8"))["repository"]
    level = DataClassification.CONFIDENTIAL if (here / "RAISED").exists() else DataClassification.PUBLIC
    return (project_level.Project("p1", repository, level, False),)


project_level.read_projects = projects
raise SystemExit(supervised.main(sys.argv[1:]))
