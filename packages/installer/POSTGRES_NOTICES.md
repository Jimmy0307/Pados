# Third-party parts of the private PostgreSQL

PADOS redistributes these parts unmodified, except pgvector: the PADOS build compiles it from its published source and
adds the line `trusted = true` to `vector.control`, so that a database owner who is no superuser can add the extension.

| Part | Version | License | Where it comes from |
|---|---|---|---|
| PostgreSQL (server and client programs) | 18.7 | PostgreSQL License | EnterpriseDB Windows binaries |
| pgvector | 0.8.7 | PostgreSQL License | github.com/pgvector/pgvector, commit `f37c13f68b57d2c3472b2214fbcff699d6d34876` |
| ICU | 77.1 | Unicode-3.0 | in the EnterpriseDB binaries |
| OpenSSL | 3.5.9 | Apache-2.0 | in the EnterpriseDB binaries |
| libxml2 | 2.15.4 | MIT | in the EnterpriseDB binaries |
| LZ4 (library) | 1.11.1 | BSD-2-Clause | in the EnterpriseDB binaries |
| Zstandard | 1.5.7 | BSD-3-Clause | in the EnterpriseDB binaries |
| zlib | 1.x | Zlib | in the EnterpriseDB binaries |
| GNU libintl (gettext) | 0.19.8 | LGPL-2.1-or-later | in the EnterpriseDB binaries |
| GNU libiconv | 1.19 | LGPL-2.1-or-later | in the EnterpriseDB binaries |
| Microsoft Visual C++ runtime | 14.44.35211 | Microsoft redistributable terms | conda-forge `vc14_runtime` |

`libintl-9.dll` and `libiconv-2.dll` are separate, unmodified library files: you may replace them with your own build.
PADOS checks its files before each start; accept your file with `python.exe -I -B -m pados.install.program_files FILE` (see the guide).
Their license is `LGPL-2.1.txt`. The GNU project publishes the source of exactly these versions:

- <https://ftp.gnu.org/gnu/gettext/gettext-0.19.8.tar.xz>
  (SHA-256 `9c1781328238caa1685d7bc7a2e1dcf1c6c134e86b42ed554066734b621bd12f`)
- <https://ftp.gnu.org/gnu/libiconv/libiconv-1.19.tar.gz>
  (SHA-256 `88dd96a8c0464eca144fc791ae60cd31cd8ee78321e67397e25fc095c4a19aa6`)

The versions are those that the two files report. EnterpriseDB compiled them; PADOS did not check whether EnterpriseDB changed
anything before it did.

The license texts are next to this file. `PostgreSQL-third-party-licenses.txt` is the collection that EnterpriseDB ships.
