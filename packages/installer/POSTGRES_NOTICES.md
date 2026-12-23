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
Their source is published by the GNU project: <https://ftp.gnu.org/gnu/gettext/> and <https://ftp.gnu.org/gnu/libiconv/>.

The license texts are next to this file. `PostgreSQL-third-party-licenses.txt` is the collection that EnterpriseDB ships.
