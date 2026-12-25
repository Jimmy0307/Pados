# Third-party notices

PADOS-owned source is licensed under `AGPL-3.0-only` (`LICENSE`, `NOTICE`, `LICENSING.md`). **Third-party
components retain their own licenses; nothing here relicenses them.** The compatibility notes below are an
engineering inventory, not legal advice.

PADOS vendors no third-party source code and modifies none. The full inventory is produced by
`scripts/release/dependency_distribution.py` (and `scripts/release/license_inventory.py`), run on the release branch.
Inventory basis for this page: `requirements.lock` and `web/package-lock.json` at the AGPL relicensing commit
(239 locked packages: 36 Python runtime, 4 npm bundled, the rest development/build only); since then `pdfjs-dist` (bundled),
`pypdfium2` (runtime), `axe-core` (tests only) and the optional `@napi-rs/canvas` packages of `pdfjs-dist` (never bundled) were added.

The Windows setup program and the portable ZIP also carry programs of others: PostgreSQL and pgvector with their libraries
(`packages/installer/POSTGRES_NOTICES.md`; two of them, libintl and libiconv, are under LGPL-2.1-or-later), Node.js (MIT) and
the Microsoft Visual C++ runtime. `packages/installer/components.json` names the origin and SHA-256 of each file, and each build
has an SBOM.

## AGPL-3.0 compatibility summary

| License family | Where | Compatible with distributing PADOS under AGPL-3.0-only? |
|---|---|---|
| MIT, BSD-2-Clause, BSD-3-Clause, ISC, PSF-2.0 | Most runtime and all bundled components | Yes (permissive; keep their notices) |
| Apache-2.0 (`tzdata`, `pdfjs-dist`; `structlog` is `MIT OR Apache-2.0`) | Runtime and frontend bundle | Yes, one way: Apache-2.0 code may be combined into a GPLv3/AGPLv3 work, not the reverse |
| LGPL-3.0-only (`psycopg`, `psycopg-binary`) | Runtime, unmodified, imported as a separately installed library | Yes (LGPLv3 is GPLv3-family; dynamic use of an unmodified library) |
| MPL-2.0 (`certifi`) | Runtime, unmodified data files | Yes (MPL-2.0 section 3.3 secondary-license compatibility; MPL file-level terms stay with certifi) |
| GPLv2-only, proprietary, SSPL, BUSL, "Commons Clause" | none found | Would be incompatible; none present |

Development and build tools (below) are not combined with or shipped in any PADOS artifact, so their licenses do
not affect PADOS's outbound license.

## Frontend bundle (`web/dist`): the only PADOS artifact that embeds third-party code

| Component | Version | License | AGPL-3.0 | Notice |
|---|---|---|---|---|
| react | 19.2.8 | MIT | compatible | `THIRD_PARTY_LICENSES/react-19.2.8.LICENSE.txt` |
| react-dom | 19.2.8 | MIT | compatible | `THIRD_PARTY_LICENSES/react-dom-19.2.8.LICENSE.txt` |
| scheduler | 0.27.0 | MIT | compatible | `THIRD_PARTY_LICENSES/scheduler-0.27.0.LICENSE.txt` |
| pdfjs-dist (PDF viewer; with Adobe's character tables, BSD-3-Clause) | 6.5.438 | Apache-2.0 | compatible, one way | `THIRD_PARTY_LICENSES/pdfjs-dist-6.5.438.LICENSE.txt` |
| vite (module-preload helper) | 7.3.8 | MIT | compatible | `THIRD_PARTY_LICENSES/vite-7.3.8.LICENSE.txt` |

The minified bundle carries no license comments of its own (the PDF worker keeps its notice). The fonts, WebAssembly
decoders and sample code of `pdfjs-dist` are not included. Any distribution of `web/dist` must include these notices, and,
because the bundle is part of PADOS Core, the AGPL Corresponding Source (this repository's `web/` sources).

## Python runtime dependencies (installed by pip; not bundled in the `pados` wheel)

| Component | Version | License | AGPL-3.0 |
|---|---|---|---|
| alembic | 1.18.5 | MIT | compatible |
| annotated-doc | 0.0.4 | MIT | compatible |
| annotated-types | 0.7.0 | MIT | compatible |
| anyio | 4.14.1 | MIT | compatible |
| certifi | 2026.6.17 | MPL-2.0 | compatible (see below) |
| click | 8.4.2 | BSD-3-Clause | compatible |
| colorama (Windows only) | 0.4.6 | BSD-3-Clause | compatible |
| fastapi | 0.139.0 | MIT | compatible |
| greenlet | 3.5.3 | MIT AND PSF-2.0 | compatible |
| h11 | 0.16.0 | MIT | compatible |
| httpcore | 1.0.9 | BSD-3-Clause | compatible |
| httpx | 0.28.1 | BSD-3-Clause | compatible |
| idna | 3.18 | BSD-3-Clause | compatible |
| Mako | 1.3.12 | MIT | compatible |
| markdown-it-py | 4.2.0 | MIT | compatible |
| MarkupSafe | 3.0.3 | BSD-3-Clause | compatible |
| mdurl | 0.1.2 | MIT | compatible |
| psutil | 7.2.2 | BSD-3-Clause | compatible |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause | compatible |
| cffi | 2.1.1 | MIT-0 | compatible |
| pycparser | 3.12 | BSD-3-Clause | compatible |
| psycopg | 3.3.4 | LGPL-3.0-only | compatible (see below) |
| psycopg-binary | 3.3.4 | LGPL-3.0-only | compatible (see below) |
| pydantic | 2.13.4 | MIT | compatible |
| pydantic-settings | 2.14.2 | MIT | compatible |
| pydantic_core | 2.46.4 | MIT | compatible |
| Pygments | 2.20.0 | BSD-2-Clause | compatible |
| pypdf | 6.14.2 | BSD-3-Clause | compatible |
| pypdfium2 (with PDFium 161.0.8216.0) | 5.16.0 | BSD-3-Clause, Apache-2.0, and the licenses of the parts of PDFium | compatible (see below) |
| python-dotenv | 1.2.2 | BSD-3-Clause | compatible |
| rich | 15.0.0 | MIT | compatible |
| shellingham | 1.5.4 | ISC | compatible |
| SQLAlchemy | 2.0.51 | MIT | compatible |
| starlette | 1.3.1 | BSD-3-Clause | compatible |
| structlog | 25.5.0 | MIT OR Apache-2.0 | compatible |
| typer | 0.26.8 | MIT | compatible |
| typing-inspection | 0.4.2 | MIT | compatible |
| typing_extensions | 4.16.0 | PSF-2.0 | compatible |
| tzdata (Windows only) | 2026.2 | Apache-2.0 | compatible (one way) |
| uvicorn | 0.51.0 | BSD-3-Clause | compatible |

Notes:

- **psycopg, psycopg-binary (LGPL-3.0-only).** Unmodified library, imported at runtime. An installation from source
  gets it from PyPI. The runtime packages (`@pados-ai/runtime-*`) and the Windows installer **do redistribute** psycopg,
  and on Windows also the `psycopg-binary` wheel with the native libraries inside it (libpq under the PostgreSQL License,
  OpenSSL libcrypto/libssl under Apache-2.0). They carry the source of both (`runtime/sources/`), the texts of LGPL-3.0
  and GPL-3.0 (`runtime/licenses/`), and a list of the native libraries (`runtime/licenses/native/`). The Linux wheel of
  `psycopg-binary` has more native libraries (MIT Kerberos, OpenLDAP, Cyrus SASL, PCRE, libselinux, e2fsprogs libcom_err);
  the Linux runtime package does not contain it. ⚖️ Legal review is required before a public release.
- **pypdfium2 and PDFium.** pypdfium2 may be used under BSD-3-Clause or Apache-2.0. Its wheel contains PDFium, unmodified (`pdfium.dll`,
  `libpdfium.so`; BSD-3-Clause and Apache-2.0), and PDFium contains parts of these projects:

  | Part of PDFium | License |
  |---|---|
  | Abseil, Highway | Apache-2.0 |
  | Anti-Grain Geometry 2.3 | permissive notice of its author |
  | Brotli | MIT |
  | Dragonbox | Apache-2.0 WITH LLVM-exception OR BSL-1.0 |
  | fast_float, Little CMS | MIT |
  | FreeType | FreeType License (FTL) |
  | HarfBuzz | Old MIT |
  | ICU | Unicode-3.0, and those of its own parts |
  | libjpeg-turbo | IJG AND BSD-3-Clause |
  | LLVM libc | Apache-2.0 WITH LLVM-exception |
  | OpenJPEG | BSD-2-Clause |
  | libpng | libpng-2.0 |
  | libtiff | libtiff |
  | libyuv | BSD-3-Clause |
  | simdutf | MIT |
  | zlib | Zlib |

  The runtime packages and the Windows installer carry every license file that the wheel names, including those of builds that PADOS
  does not ship (Android, musl, V8 and XFA). None is a GPL or AGPL text without an exception. Portions of this software are copyright The FreeType Project
  (www.freetype.org). This software is based in part on the work of the Independent JPEG Group.
- **certifi (MPL-2.0).** Unmodified CA bundle; the runtime packages contain it. MPL source availability applies to the
  certifi files only, and they are shipped in source form.
- **The private PostgreSQL of the Windows installer** has its own list, `packages/installer/POSTGRES_NOTICES.md`.

## Optional engines and models (never installed or bundled by PADOS)

Operators may connect optional engines declared in capability packs (for example Tesseract, PaddleOCR, a
MinerU-style parser, Ultralytics-based training backends, local model runtimes) and model weights. They run as
separately installed programs or services and keep their own licenses. Some are themselves AGPL-3.0 (flagged in
the pack metadata as "license review required"). Model weights carry model-specific licenses that PADOS records
but does not grant.

### Search by meaning (downloaded only by `pados model embedding install`)

Not part of any PADOS package. The command shows these files and licences and asks before it downloads them from their
publishers; each file is checked by SHA-256. The licence files of the packages stay in the installed folder, and
`embedding.sbom.cdx.json` next to it is the inventory (CycloneDX).

| Component | Version | Licence | Source |
|---|---|---|---|
| ONNX Runtime | 1.32.0 | MIT | PyPI |
| Tokenizers | 0.23.3 | Apache-2.0 (declared in the package's metadata; its wheel contains no licence file) | PyPI |
| NumPy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0; the wheel also embeds OpenBLAS (BSD-3-Clause) and GCC runtime libraries (GPL-3.0 with the GCC Runtime Library Exception), see its licence files | PyPI |
| snowflake-arctic-embed-m-v2.0, int8 ONNX | revision `95c2741480856aa9666782eb4afe11959938017f` | Apache-2.0 | Hugging Face, `Snowflake/snowflake-arctic-embed-m-v2.0` |

## Development and build only (not shipped)

These include 190+ MIT and other permissive packages, plus:

- `pathspec` (MPL-2.0; lint and type tooling);
- `axe-core` (MPL-2.0; accessibility checks in the browser tests);
- `@napi-rs/canvas` (MIT; an optional package of `pdfjs-dist` for Node.js, installed by npm and not used);
- `caniuse-lite` (CC-BY-4.0; browser data used at build time);
- `typescript` (Apache-2.0).

None of them is contained in any PADOS artifact.

## Copied, adapted and generated material

- No third-party source file is vendored, copied or modified, except the shapes in the architecture pictures below; no tracked PADOS source carries a third-party
  copyright header.
- The eight files once adapted from earlier private projects were replaced by a clean-room reimplementation
  (`docs/product/THIRD_PARTY_PROVENANCE.md`, `docs/clean-room/`); the replacements are PADOS-owned and AGPL-licensed.
- Test fixtures under `tests/fixtures/ocr/` are synthetic and generated by `tests/fixtures/ocr/build_fixtures.py`.
- The architecture pictures `docs/architecture/public/views/*.svg` were drawn with Archify 3.4.0 (Apache-2.0,
  <https://github.com/tt-a1i/archify>) and keep the shapes of its icons and arrows, changed by PADOS. Its licence and notice:
  `docs/architecture/public/views/ARCHIFY_LICENSE.txt`. They contain none of its scripts, fonts or brand marks, and no
  PADOS program contains them.
- The icons in `web/public/` are PADOS project assets (see the trademark section of `LICENSING.md`).

## Container images

- PADOS distributes **no** container image.
- `docker-compose.yml` and the demo *reference* the upstream `pgvector/pgvector` image, which users pull themselves.
