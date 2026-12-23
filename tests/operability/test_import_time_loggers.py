# SPDX-License-Identifier: AGPL-3.0-only
"""Modules create their logger when they are imported, before logging is configured. Redaction must reach it anyway."""
from __future__ import annotations

import json
import subprocess
import sys

SCRIPT = """
from pados.logging_config import configure_logging, get_logger
early = get_logger("module", part="p")
configure_logging("WARNING")
early.info("hidden", password="synthetic-value-1")
early.warning("shown", password="synthetic-value-1")
"""


def test_a_logger_made_at_import_is_redacted_and_follows_the_level() -> None:
    done = subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True, check=True)
    lines = [json.loads(line) for line in done.stdout.splitlines()]
    assert [line["event"] for line in lines] == ["shown"]
    assert lines[0]["part"] == "p" and "synthetic-value-1" not in done.stdout + done.stderr


def test_request_addresses_of_the_http_client_are_not_logged_even_at_debug() -> None:
    script = ("import logging\nfrom pados.logging_config import configure_logging\nconfigure_logging('DEBUG')\n"
              "logging.getLogger('httpx').info('GET http://x/?code=synthetic-value-2')\n")
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    assert "synthetic-value-2" not in done.stdout + done.stderr
