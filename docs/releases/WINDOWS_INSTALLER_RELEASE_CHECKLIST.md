# Release checklist: Windows setup program and portable ZIP

Every line needs a record (a CI run, an evidence file or a name with a date). A line that nobody checked stays open; it is not "passed".

The ticks below are for the development build of commit c00412e, not for a published release. The records are in
[the audit document](../audits/P0_WINDOWS_RUNTIME_IMAGE_2026-12-24.md) (hashes, runs, limits). Another commit starts again with an empty list.

## Build

- [x] Built from a clean commit: `installer-report.json` has the commit and `"dirty": false`.
- [ ] The version is not in `packages/released-versions.json` yet, and is added after the release.
- [x] The gate for native files passed: all x64, whole, and every DLL is in the package or on the explicit list of Windows parts.
- [x] `digest_chain` in the report: archive, npm package, setup payload and ZIP are equal in every step.
- [x] `SHA256SUMS-windows-installer.txt`, the SBOM and the notices belong to this build.

## Acceptance (`packages/installer/acceptance/run.py`)

- [x] `"result": "PASSED"` for the released files (compare the SHA-256 in the evidence), on a developer computer.
- [x] The same on a hosted Windows runner (the second, clean computer).
- [x] The guard found no Windows error window (event "Application Popup" 26) and no step reached its limit.
- [x] Damage: cut, empty, one byte changed, 32-bit and missing files; at first start, upgrade, uninstall and in the data folder.
- [x] A damaged PADOS that runs is stopped from the Start menu, the terminal, the setup and the uninstaller **while the file stays damaged**.
- [x] `required_tests.py` in the CI job: no test of the setup was skipped.
- [x] A folder with letters that neither code page knows (Thai and Korean): program, data, private PostgreSQL and command line.
- [x] Folders with blanks and with Chinese characters; a path that is too long is refused before anything is copied.
- [x] The setup program alone is ended while it replaces the program; a start and a second setup at that moment leave one whole version.
- [x] Stop, setup and uninstaller refuse with `PADOS_BUSY` while an update, a backup or a restore is at work.
- [x] The page opens at `localhost`, and at `127.0.0.1` when another program holds that name on the port.
- [x] Three runs at the same time, and a second setup on the same folder is refused.
- [x] The loaded files of the running processes come from PADOS or Windows only. DLLs that other software pushes in are listed.

## By hand

- [ ] A person installs it on a computer without developer tools, starts it from the Start menu and uses it.
- [ ] A real security key (Windows Hello or USB) is registered, confirmed with `pados key confirm` and accepts a result.
- [ ] The messages are readable in Chinese and English.
- [ ] SmartScreen and the virus scanner: what they say is written in the guide. The files are **not signed** until the owner has a certificate.

## Publish

- [ ] The SHA-256 values are published at another place than the files.
- [ ] CHANGELOG, `docs/install/WINDOWS_INSTALLER.md` and the Chinese guide fit this version.
- [ ] The owner approved the release.
