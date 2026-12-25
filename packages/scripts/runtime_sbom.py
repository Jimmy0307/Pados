# SPDX-License-Identifier: AGPL-3.0-only
"""The SBOM of one npm runtime package (CycloneDX 1.5): what the package actually carries, not what the project locks.

Components: the bundled CPython, every installed wheel with the SHA-256 of the wheel file, and the packages compiled
into the web interface. It is inventory evidence, not trust and not authority.
"""
from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from pados.release.sbom import Component, SbomInputs, build_cyclonedx, npm_components, npm_purl, pypi_purl  # noqa: E402

FILE = "sbom.cdx.json"


def _wheel(row: Mapping[str, str], licenses: Mapping[str, str]) -> Component:
    purl = pypi_purl(row["name"], row["version"])
    return Component(ecosystem="pypi", name=row["name"], version=row["version"], purl=purl, bom_ref=purl,
                     license=licenses.get(row["name"]), hashes=(("SHA-256", row["wheel_sha256"]),), scope="required")


def runtime_sbom(package: Mapping[str, Any], python: Mapping[str, str], installed: Sequence[Mapping[str, str]],
                 licenses: Mapping[str, str], *, web: bool, timestamp: str,
                 cpp: Mapping[str, Any] | None = None, pdfium: Mapping[str, Any] | None = None) -> dict[str, Any]:
    root_ref = npm_purl(package["name"], package["version"])
    cpython = Component(ecosystem="generic", name="cpython", version=python["version"], license="PSF-2.0", scope="required",
                        purl=f"pkg:generic/cpython@{python['version']}", bom_ref=f"pkg:generic/cpython@{python['version']}",
                        hashes=(("SHA-256", python["sha256"]),), properties=(("pados:distribution", python["distribution"]),))
    components = [cpython, *(_wheel(row, licenses) for row in installed)]
    for title, item in (("vcruntime", cpp), ("pdfium", pdfium)):
        if item:
            name = f"pkg:generic/{title}@{item['version']}"
            components.append(Component(ecosystem="generic", name=title, version=str(item["version"]), purl=name, bom_ref=name,
                                        license=str(item["license"]), hashes=(("SHA-256", str(item["sha256"])),), scope="required"))
    if web:
        lock = json.loads((ROOT / "web" / "package-lock.json").read_text(encoding="utf-8"))
        components += [item for item in npm_components(lock)[0] if item.scope == "required"]
    root = Component(ecosystem="npm", name=package["name"], version=package["version"], purl=root_ref, bom_ref=root_ref,
                     license="AGPL-3.0-only")
    refs = {item.bom_ref for item in components}
    return build_cyclonedx(SbomInputs(root=root, components=tuple(components), root_depends_on=tuple(sorted(refs)),
                                      source_digests=()), timestamp=timestamp)
