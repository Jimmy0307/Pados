# SPDX-License-Identifier: AGPL-3.0-only
"""PDFium in the packaged runtime: the library inside the ``pypdfium2`` wheel, which turns the pages of a scanned PDF into pictures.

It is a program of its own with a version and licenses of its own, so the notices and the SBOM name it beside the wheel.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

LIBRARIES = ("pdfium.dll", "libpdfium.so", "libpdfium.dylib")
LICENSE = "BSD-3-Clause AND Apache-2.0"
TEXTS = "licenses/BUILD_LICENSES"


def record(site: Path) -> dict[str, Any] | None:
    folder = site / "pypdfium2_raw"
    if not folder.is_dir():
        return None
    found = [folder / name for name in LIBRARIES if (folder / name).is_file()]
    if len(found) != 1:
        raise SystemExit("PDFIUM_LIBRARY_MISSING")
    version = json.loads((folder / "version.json").read_text(encoding="utf-8"))
    return {"name": "pdfium", "version": ".".join(str(version[part]) for part in ("major", "minor", "build", "patch")),
            "license": LICENSE, "file": found[0].name, "sha256": hashlib.sha256(found[0].read_bytes()).hexdigest()}


def notice(item: dict[str, Any] | None, distribution: str) -> list[str]:
    if item is None:
        return []
    return ["", "## PDFium", "",
            f"`{item['file']}` in the `pypdfium2` wheel is PDFium {item['version']} (BSD-3-Clause and Apache-2.0), unmodified, with parts of",
            "Abseil, Anti-Grain Geometry 2.3, Brotli, Dragonbox, fast_float, FreeType, HarfBuzz, Highway, ICU, Little CMS, libjpeg-turbo,",
            "LLVM libc, OpenJPEG, libpng, libtiff, libyuv, simdutf and zlib. All of them have permissive licenses. Their texts are in",
            f"`runtime/licenses/python-packages/{distribution}/{TEXTS}/`, as the wheel has them; its folders `android`, `cibw_musl`,",
            "`pbin_musl` and `v8_xfa` are for builds that are not in this package.",
            "Portions of this software are copyright The FreeType Project (www.freetype.org). This software is based in part on the",
            "work of the Independent JPEG Group."]
