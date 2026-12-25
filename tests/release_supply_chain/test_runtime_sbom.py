# SPDX-License-Identifier: AGPL-3.0-only
"""The npm runtime package's SBOM lists what the package carries."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages" / "scripts"))

from runtime_sbom import runtime_sbom  # noqa: E402

PYTHON = {"version": "3.12.15", "sha256": "a" * 64, "distribution": "python-build-standalone x"}
ROWS = [{"name": "Typing_Extensions", "version": "4.1", "wheel": "x.whl", "wheel_sha256": "b" * 64}]


def test_every_carried_component_is_listed_with_its_digest() -> None:
    document = runtime_sbom({"name": "@pados-ai/runtime-x", "version": "1.0.0"}, PYTHON, ROWS, {"Typing_Extensions": "PSF-2.0"},
                            web=True, timestamp="2026-12-23T00:00:00Z",
                            pdfium={"version": "1.0.2.3", "license": "BSD-3-Clause AND Apache-2.0", "sha256": "c" * 64})
    found = {item["purl"]: item for item in document["components"]}
    assert found["pkg:pypi/typing-extensions@4.1"]["hashes"] == [{"alg": "SHA-256", "content": "b" * 64}]
    assert found["pkg:generic/cpython@3.12.15"]["hashes"][0]["content"] == "a" * 64
    assert found["pkg:generic/pdfium@1.0.2.3"]["hashes"] == [{"alg": "SHA-256", "content": "c" * 64}]
    names = {item["name"] for item in document["components"]}
    assert {"react", "react-dom"} <= names and not names & {"vite", "vitest", "typescript"}  # build tools are not shipped
    assert document["metadata"]["component"]["purl"].startswith("pkg:npm/%40pados-ai/runtime-x@1.0.0")


def test_without_the_web_interface_no_web_package_is_claimed() -> None:
    document = runtime_sbom({"name": "r", "version": "1"}, PYTHON, ROWS, {}, web=False, timestamp="2026-12-23T00:00:00Z")
    assert {item["name"] for item in document["components"]} == {"cpython", "Typing_Extensions"}
