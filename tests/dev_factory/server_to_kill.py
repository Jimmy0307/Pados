# SPDX-License-Identifier: AGPL-3.0-only
"""The factory supervisor in a process of its own, for a test that ends it without a warning."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from pados.config import Settings
from pados.factory_desk import supervisor

supervisor.PROGRAM = (str(Path(__file__).with_name("supervised_without_database.py")),)
settings = Settings(_env_file=None, PADOS_DB_PASSWORD="synthetic-from-the-server")
root = Path(sys.argv[1])
supervisor.FactorySupervisor(lambda: root, scan_seconds=0.1, start_process=lambda directory: supervisor.spawn(directory, settings)).start()
(root / "server.pid").write_text(str(os.getpid()), encoding="utf-8")
time.sleep(600)
