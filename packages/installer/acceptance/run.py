# SPDX-License-Identifier: AGPL-3.0-only
"""Installer acceptance on this computer, for real: install, first start, pair, use, restart, upgrade, failed upgrade, backup,
restore, uninstall, and the portable ZIP. Everything happens in one new folder, with its own PADOS_HOME and its own name in the
Start menu and in the list of programs. The run never starts or stops anything that it did not install.

    python packages/installer/acceptance/run.py --packages dist-npm --work EMPTY_FOLDER --evidence FILE [--setup SETUP.exe --zip ZIP]
"""
from __future__ import annotations

import argparse
import contextlib
import faulthandler
import hashlib
import http.client
import itertools
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import winreg
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import about_run  # noqa: E402
import build_installer  # noqa: E402
import core_functions  # noqa: E402
import damage_cases  # noqa: E402
import hard_cases  # noqa: E402
import held_files  # noqa: E402
import limits_and_costs  # noqa: E402
import loaded_modules  # noqa: E402
import same_moment  # noqa: E402
import same_start  # noqa: E402
import start_menu  # noqa: E402
import variants  # noqa: E402
from error_windows import ErrorWindowGuard, run_limited  # noqa: E402
from processes import names_below, running  # noqa: E402

# Seconds for each kind of command; far more than it needs. At the limit its processes are ended and the run fails.
LIMITS = {"setup": 1200, "open": 1800, "start": 1800, "command": 1800}
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
SYSTEM_ROOT = Path(os.environ.get("SystemRoot", "C:/Windows"))
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
STARTUP = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


class AcceptanceFailed(RuntimeError):
    pass


def check(condition: object, text: str) -> None:
    if not condition:
        raise AcceptanceFailed(text)


def _clean_environment() -> dict[str, str]:
    dropped = ("PADOS", "PYTHON", "NODE", "PG", "VIRTUAL_ENV")
    kept = {key: value for key, value in os.environ.items() if not key.upper().startswith(dropped)}
    # Nothing of this computer's Node, Python or PostgreSQL: an ordinary user has none of them. C:\Windows can hold the "py" launcher.
    return {**kept, "PATH": r"C:\Windows\System32"}


def machine_state() -> dict[str, str]:
    """What the run must leave as it was."""
    script = "(Get-Service | Where-Object Name -like '*postgres*' | ForEach-Object { $_.Name + '=' + $_.Status + '=' + $_.StartType }) -join ';'"
    services = subprocess.run([POWERSHELL, "-NoProfile", "-Command", script], capture_output=True, text=True, check=True).stdout.strip()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            path = str(winreg.QueryValueEx(key, "Path")[0])
        except FileNotFoundError:
            path = ""
    return {"postgresql_services": services, "user_path": hashlib.sha256(path.encode()).hexdigest(),
            **variants.entries("own_home", Path(os.environ["LOCALAPPDATA"]) / "PADOS"),
            **variants.entries("own_program", Path(os.environ["LOCALAPPDATA"]) / "Programs" / "PADOS")}


def unchanged(before: dict[str, str], after: dict[str, str]) -> None:
    """Tests of somebody else can write there, too: so the failure names what changed."""
    changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    check(not changed, f"changed, by this run or by another program: {', '.join(changed)}")


def processes_below(folder: Path) -> list[str]:
    marker = folder.name.casefold()
    return [f"{process.pid}|{path}" for process, _, path in running() if marker in path.casefold()]


class Browser:
    """What the page does with the link of the Start menu entry, with a cookie and the CSRF value of one session."""

    def __init__(self) -> None:
        self.cookie, self.csrf, self.host = "", "", ""

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        connection = http.client.HTTPConnection(self.host, timeout=60)
        headers = {"Accept": "application/json", "Origin": f"http://{self.host}"}
        if self.cookie:
            headers |= {"Cookie": self.cookie, "X-PADOS-CSRF": self.csrf}
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        content = response.read()
        if response.getheader("Set-Cookie"):
            self.cookie = str(response.getheader("Set-Cookie")).split(";")[0]
        connection.close()
        kind = response.getheader("Content-Type") or ""
        return response.status, json.loads(content) if "json" in kind else content.decode("utf-8", "replace")

    def pair(self, address: str) -> None:
        parts = urlsplit(address)
        self.host, self.cookie, self.csrf = parts.netloc, "", ""
        check(parts.fragment.startswith("pair="), "the link has a pairing code")
        status, page = self.request("GET", parts.path)
        check(status == 200 and "/ui/assets/" in page, "the page is served")
        body = {"pairing_code": parts.fragment.removeprefix("pair="), "device_label": "Acceptance"}
        status, answer = self.request("POST", "/identity/v1/pair", body)
        check(status == 200, f"pairing works ({status})")
        self.csrf = answer["csrf_token"]
        again, _ = Browser.request(self._other(), "POST", "/identity/v1/pair", body)
        check(again in {400, 401, 403, 409, 422}, f"the code works once ({again})")

    def _other(self) -> Browser:
        other = Browser()
        other.host = self.host
        return other

    def follow(self, address: str) -> None:
        self.host = urlsplit(address).netloc

    def create_project(self, name: str) -> None:
        status, answer = self.request("POST", "/control/projects", {"name": name, "idempotency_key": secrets.token_hex(8)})
        check(status in {200, 201}, f"a project is created ({status} {str(answer)[:200]})")

    def projects(self) -> list[str]:
        status, answer = self.request("GET", "/control/projects")
        check(status == 200, f"the session still works ({status} {str(answer)[:200]})")
        return sorted(item["name"] for item in answer["projects"])


OWN_FOLDERS = ("factory", "factory-drafts", "factory-work", "factory-toolchains", "language-servers", "project-checks", "exclusive-inference")
DATA_GONE = ("The PADOS data has already been deleted", "PADOS 的資料已依您的選擇刪除")  # texts.nsh, TextDataGone
DATA_SAFE = ("Your data is not affected.", "您的資料沒有受到影響。")  # texts.nsh, TextDataSafe


class Run:
    def __init__(self, work: Path, packages: Path, options: argparse.Namespace) -> None:
        self.work, self.packages = work, packages
        self.app_id = f"PADOS-acceptance-{secrets.token_hex(4)}"
        self.root = work / f"{self.app_id}{options.folder}"
        self.guard = ErrorWindowGuard(self.app_id)
        self.program, self.home, self.backups = self.root / "Program Files", self.root / "home", self.root / "backups"
        self.browser = Browser()
        self.setups: dict[str, Path] = {}
        self.hosted: bool = options.hosted
        self.built: dict[str, Any] = {}
        self.given = (options.setup and options.setup.resolve(), options.zip and options.zip.resolve())
        self.others: Path | None = options.variants and options.variants.resolve()
        self.portable = Path()
        self.steps: list[dict[str, Any]] = []
        self.evidence: Path = options.evidence
        self.outside: dict[str, dict[str, str]] = {}  # what the last step compares, before and after
        self.sizes: dict[str, int] = {}
        self.now = ""  # the step at work
        self.held: list[dict[str, Any]] = []  # files that another program had open when the test changed them
        self.scene: dict[str, Any] = {}  # of a failure, before anything is removed

    # ---- programs -------------------------------------------------------------------------------------------------

    def call(self, command: str | list[str], seconds: float, **more: str) -> subprocess.CompletedProcess[bytes]:
        code, out, err = run_limited(command, seconds, cwd=self.root, env={**_clean_environment(), **more}, output=self.work / "output",
                                     ended=self.guard.note_end)
        self.guard.check()
        return subprocess.CompletedProcess(command, code, out, err)

    def launcher(self, *arguments: str, program: Path | None = None, **more: str) -> subprocess.CompletedProcess[bytes]:
        return self.call([str((program or self.program) / "pados-run.exe"), *arguments], LIMITS.get(arguments[0], 600), **more)

    def install(self, name: str, *options: str) -> int:
        line = f'"{self.setups[name]}" /S /APPID={self.app_id} {" ".join(options)}'.rstrip()
        return self.call(line, LIMITS["setup"]).returncode

    def desktop(self, *arguments: str, program: Path | None = None, expect: int = 0, **more: str) -> dict[str, Any]:
        done = self.launcher(*arguments, "--json", program=program, **more)
        check(done.returncode == expect, f"desktop {arguments[0]}: {done.stdout[-600:]!r} {done.stderr[-1500:]!r}")
        answer: dict[str, Any] = json.loads(done.stdout)
        return answer

    def open(self, **more: Any) -> dict[str, Any]:
        return self.desktop("open", "--no-browser", "--yes", **more)

    def pados(self, *arguments: str) -> dict[str, Any]:
        """Through ``pados.cmd``, as in the PADOS terminal."""
        done = self.call([str(self.program / "pados.cmd"), *arguments, "--json"], LIMITS["command"])
        check(done.returncode == 0, f"pados {arguments[0]}: {done.stdout[-800:]!r} {done.stderr[-800:]!r}")
        answer: dict[str, Any] = json.loads(done.stdout)
        return answer

    def uninstall(self, *options: str) -> int:
        # _?= keeps the uninstaller in its folder, so that this call waits for it; it then cannot delete itself.
        return self.call(f'"{self.program}\\uninstall.exe" /S {" ".join(options)} _?={self.program}', LIMITS["setup"]).returncode

    def registered(self) -> dict[str, str]:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{UNINSTALL}\\{self.app_id}") as key:
                return {name: str(winreg.QueryValueEx(key, name)[0]) for name in ("DisplayVersion", "InstallLocation")}
        except FileNotFoundError:
            return {}

    # ---- steps ----------------------------------------------------------------------------------------------------

    def step(self, name: str, action: Callable[[], dict[str, Any] | None]) -> None:
        sys.stdout.write(f"{name} ... ")
        sys.stdout.flush()
        self.now, started = name, time.monotonic()
        try:
            facts = action() or {}
            self.guard.check()
        except BaseException as error:
            self.steps.append({"step": name, "result": "FAILED", "error": str(error).replace(str(self.work), "<work>")})
            sys.stdout.write("FAILED\n")
            self.keep_scene()
            raise
        self.steps.append({"step": name, "result": "PASSED", "seconds": round(time.monotonic() - started, 1), "facts": facts})
        sys.stdout.write(f"passed ({self.steps[-1]['seconds']} s)\n")
        self.write_evidence("NOT_FINISHED")  # so that a run that is ended from outside leaves it, too

    def keep_scene(self) -> None:
        """It must never hide the failure itself."""
        try:
            self.scene = held_files.scene(self.app_id, [self.program / name for name in damage_cases.FILES])
        except (OSError, ValueError) as error:
            self.scene = {"not_kept": repr(error)}
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            self.write_evidence("NOT_FINISHED")

    def outside_unchanged(self) -> None:
        self.outside["after"] = machine_state()
        unchanged(self.outside["before"], self.outside["after"])

    def write_evidence(self, result: str) -> None:
        document = {"schema": "pados.installer.acceptance.v1", "result": result,
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "windows": sys.getwindowsversion().build,
                    "source": self.built.get("source"), "tested_from": build_installer._commit(), "began_at": about_run.began(),
                    "folders": {"program": about_run.folder(self.program), "data": about_run.folder(self.home)},
                    "packages": self.built.get("packages"),
                    "steps": self.steps, "held_files": self.held, "at_the_failure": self.scene,
                    "error_windows_of_other_programs": [popup.caption for popup in self.guard.of_others],
                    "outside": self.outside}
        self.evidence.parent.mkdir(parents=True, exist_ok=True)
        self.evidence.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")

    def build(self) -> dict[str, Any]:
        for name in ("older", "broken"):
            if self.others is not None:
                (self.setups[name],) = (self.others / f"setup-{name}").glob("*.exe")
                continue
            packages = variants.make(self.packages, self.work / f"packages-{name}", name)
            self.setups[name] = build_installer.quick_setup(packages, self.work / f"setup-{name}")
        setup, portable = self.given
        if setup is None or portable is None:
            made = build_installer.build(self.packages, self.work / "setup-current")
            setup, portable = (self.work / "setup-current" / made["files"][index]["file"] for index in (0, 1))
        self.setups["current"], self.portable = setup, portable
        self.built = self.report_of(setup, portable)
        return {"setup": {"file": setup.name, "bytes": setup.stat().st_size, "sha256": build_installer.sha256_file(setup)},
                "zip": {"file": portable.name, "bytes": portable.stat().st_size, "sha256": build_installer.sha256_file(portable)}}

    def report_of(self, setup: Path, portable: Path) -> dict[str, Any]:
        """What the build wrote beside the setup. The evidence names the commit and the packages from there, never those of this checkout."""
        report: dict[str, Any] = json.loads((setup.parent / "installer-report.json").read_text(encoding="utf-8"))
        made = {item["file"]: item["sha256"] for item in report["files"]}
        check(all(made.get(path.name) == build_installer.sha256_file(path) for path in (setup, portable)), "the report is that of this setup and ZIP")
        check(report["packages"] == build_installer.package_digests(self.packages), "the setup was made of these packages")
        return report

    def refuse_foreign_folder(self) -> dict[str, Any]:
        self.program.mkdir(parents=True)
        (self.program / "letter.txt").write_text("not PADOS", encoding="ascii")
        check(self.install("older", f"/D={self.program}") == 2, "a folder with other files is refused")
        check([path.name for path in self.program.iterdir()] == ["letter.txt"] and not self.registered(), "nothing was written")
        shutil.rmtree(self.program)
        return {"a folder that other accounts can change": self.refuse_open_folder()}

    def refuse_open_folder(self) -> str:
        """Outside the profile a folder that every account of the computer can change is refused, before anything is written."""
        open_to_all = Path(os.environ["PUBLIC"]) / self.app_id
        try:
            open_to_all.mkdir()
        except OSError as error:
            check(not self.hosted, f"on the hosted computer {open_to_all.parent} can be written: {type(error).__name__}")
            return f"not tried: {type(error).__name__}"
        try:
            check(self.install("older", f"/D={open_to_all / 'PADOS'}") == 2, "a folder that others can change is refused")
            check(not any(open_to_all.iterdir()) and not self.registered(), "nothing was written there")
        finally:
            with contextlib.suppress(OSError):  # only when it is empty
                open_to_all.rmdir()
        return "refused"

    def clean_install(self) -> dict[str, Any]:
        check(self.install("older", f"/HOME={self.home}", f"/D={self.program}") == 0, "the setup succeeds")
        check(self.registered()["DisplayVersion"] == variants.OLDER_VERSION, "it is in the list of programs")
        menu = sorted(path.name for path in (STARTUP / self.app_id).iterdir())
        check(len(menu) == 5 and "PADOS.lnk" in menu, "it is in the Start menu")
        check(not (STARTUP / "Startup" / f"{self.app_id}.lnk").exists(), "it does not start at sign-in unless chosen")
        check(not self.home.exists(), "the setup makes no data")
        return {"start_menu_entries": len(menu)}

    def first_start(self) -> dict[str, Any]:
        check(self.desktop("status")["status"] == "NOT_SET_UP", "status before the first start")
        with socket.socket() as other:  # another program has the usual port, as on many computers
            other.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            with contextlib.suppress(OSError):  # somebody has it already, which is the same
                other.bind(("127.0.0.1", 8088))
                other.listen()
            answer = self.open()
        check(urlsplit(answer["address"]).port != 8088, "it takes another port")
        self.browser.pair(answer["address"])
        self.browser.create_project("Before the upgrade")
        secret = self._password()
        found = [path.name for folder in ("config", "state", "logs") for path in (self.home / folder).rglob("*")
                 if path.is_file() and secret.encode() in path.read_bytes()]
        check(not found, f"the database password is in no file: {found}")
        return {"address": "loopback", "password_in_files": 0, "native_files_loaded": loaded_modules.of_running(self, SYSTEM_ROOT)}

    def _password(self) -> str:
        python = self.program / "package" / "runtime" / "python" / "python.exe"
        code = ("import sys; from pathlib import Path; from pados.enterprise import key_store as k; "
                "sys.stdout.write(k.InstallationSecrets(Path(sys.argv[1])).get(k.DATABASE) or '')")
        password = self.call([str(python), "-I", "-B", "-c", code, str(self.home)], 120).stdout.decode()
        check(len(password) >= 24, "the password is in the key store of the system")
        return password

    def restart(self) -> dict[str, Any]:
        self.desktop("stop")
        check(processes_below(self.root) == [], "nothing of PADOS runs after the stop")
        check(self.desktop("status")["status"] == "STOPPED", "status says stopped")
        self.browser.follow(self.open()["address"])
        check(self.browser.projects() == ["Before the upgrade"], "the browser is still paired and the project is there")
        return {"session_kept": True}

    def upgrade(self) -> dict[str, Any]:
        earlier = len(list((self.home / "backups").iterdir()))
        check(self.install("current") == 0, "the setup upgrades a running PADOS where it is")
        check(self.desktop("start")["status"] == "WAITS_FOR_THE_OWNER", "sign-in does not migrate data")
        answer = self.open()
        check(answer["update_problem"] is None, f"the update works: {answer['update_problem']}")
        self.browser.follow(answer["address"])
        check(self.browser.projects() == ["Before the upgrade"], "the data is there after the migration")
        self.browser.create_project("After the upgrade")
        check(len(list((self.home / "backups").iterdir())) == earlier + 1, "the update made one backup")
        return {"from": variants.OLDER_VERSION, "to": self.desktop("status")["version"], "backup_made": True}

    def failed_upgrade(self) -> dict[str, Any]:
        before = self.desktop("status")["version"]
        check(self.install("broken") == 0, "the setup of the broken version runs")
        answer = self.open()
        check(answer["update_problem"] == "UPDATE_ROLLED_BACK", f"the update is taken back: {answer['update_problem']}")
        self.browser.follow(answer["address"])
        check(self.browser.projects() == ["After the upgrade", "Before the upgrade"], "all data is there")
        check(self.desktop("status")["version"] == before, "the version before is running")
        check(self.open()["update_problem"] is None, "the broken version is not tried again")
        check(self.install("current") == 0, "the working version is installed again")
        self.browser.follow(self.open()["address"])
        return {"running_after": before}

    def backup_and_restore(self) -> dict[str, Any]:
        self.desktop("stop")
        target = self.backups / "one"
        self.backups.mkdir()
        settings = self.home / "data" / "local" / "extensions" / "skills.json"  # the settings of skills and MCP servers
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text("{}", encoding="utf-8")
        self.pados("backup", "--to", str(target))
        self.browser.follow(self.open()["address"])
        self.browser.create_project("After the backup")
        self.desktop("stop")
        self.pados("restore", "--from", str(target), "--activate")
        self.browser.follow(self.open()["address"])
        check(self.browser.projects() == ["After the upgrade", "Before the upgrade"], "the restored copy is in use")
        config = (self.home / "config" / "pados.env").read_text(encoding="utf-8")
        check("PADOS_EXTENSIONS_DIR=" in config and list((self.home / "data").glob("restored-*/**/extensions/skills.json")),
              "the settings of skills and MCP servers are restored, too")
        self.desktop("stop")
        self.pados("restore", "--switch-back")
        self.browser.follow(self.open()["address"])
        check(len(self.browser.projects()) == 3, "the copy from before the restore was kept")
        return {"switched_back": True}

    def _save_provider_key(self) -> None:
        """As ``pados provider-key set`` does, which takes a key only from a person at a terminal."""
        python = self.program / "package" / "runtime" / "python" / "python.exe"
        code = ("import sys; from pathlib import Path; from pados.enterprise import key_store as k; from pados.enterprise.secrets import SecretValue; "
                "k.KeyStore(k._backend(Path(sys.argv[1]))).save('ACCEPTANCE_API_KEY', SecretValue('synthetic-key'), 'https://api.example.com')")
        self.call([str(python), "-I", "-B", "-c", code, str(self.home)], 120)

    def _entries(self) -> int:
        """How many entries of this installation Windows keeps."""
        listed = subprocess.run([r"C:\Windows\System32\cmdkey.exe", "/list"], capture_output=True, check=True).stdout
        return listed.count(f"PADOS/{self._home_id()}/".encode())

    def uninstall_and_return(self) -> dict[str, Any]:
        self._save_provider_key()
        entries = self._entries()
        check(entries >= 3, f"the database password, the control token and a key of a model service are in Windows: {entries}")
        check(self.uninstall() == 0, "the uninstaller succeeds while PADOS runs")
        check(processes_below(self.root) == [], "nothing of PADOS runs")
        left = [path.name for path in self.program.iterdir()] if self.program.exists() else []
        check(left in ([], ["uninstall.exe"]) and not self.registered(), f"the program is gone: {left}")
        check(not (STARTUP / self.app_id).exists(), "the Start menu entries are gone")
        check((self.home / "data" / "postgres").is_dir() and self._entries() == entries, "the data is kept, and its keys")
        shutil.rmtree(self.program, ignore_errors=True)
        check(self.install("current", "/AUTOSTART=yes", f"/HOME={self.home}", f"/D={self.program}") == 0, "it is installed again")
        opens = start_menu.words_of(STARTUP / "Startup" / f"{self.app_id}.lnk")
        check(opens == ("PADOS.exe", "start --quiet"), f"it starts at sign-in when that is chosen: {opens}")
        check(self.desktop("start")["status"] == "RUNNING", "the start at sign-in works")
        self.browser.follow(self.open()["address"])
        check(len(self.browser.projects()) == 3, "the data is used again")
        return {"data_kept": True}

    def delete_everything(self) -> dict[str, Any]:
        for name in OWN_FOLDERS:  # as language servers and the development factory leave them; Git marks its files read-only
            record = self.home / name / "20261225" / "record"
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text("of a project", encoding="ascii")
            record.chmod(0o444)
        password = self._password()
        self._refused_before_the_data(), self._file_taken_meanwhile()
        check(self.uninstall("/DELETEDATA=yes") == 0, "a second start finishes, and says nothing of data that was kept")
        check(not (STARTUP / "Startup" / f"{self.app_id}.lnk").exists() and not self.registered(), "no entry is left")
        check(self.backups.is_dir(), "a backup in another folder is kept")
        listed = subprocess.run([r"C:\Windows\System32\cmdkey.exe", "/list"], capture_output=True, check=True).stdout
        check(password.encode() not in listed and self._home_id().encode() not in listed, "no key is left, also none of a model service")
        shutil.rmtree(self.program, ignore_errors=True)
        return {"credentials_left": 0, "folders_of_other_parts": list(OWN_FOLDERS)}

    def _uninstall_and_hear(self) -> tuple[int, str]:
        log = Path(os.environ["TEMP"]) / "PADOS-setup.log"
        before = len(log.read_text(encoding="utf-16")) if log.exists() else 0
        code = self.uninstall("/DELETEDATA=yes")
        return code, log.read_text(encoding="utf-16")[before:]

    def _refused_before_the_data(self) -> None:
        """A file of the program is in use from the start: nothing of the data goes, and the uninstaller says so."""
        def data() -> set[str]:
            return {str(path.relative_to(self.home)) for name in ("config", "data", *OWN_FOLDERS) for path in (self.home / name).rglob("*")}

        self.desktop("stop")
        there, entries = data(), self._entries()
        check(str(Path("config") / "pados.env") in there and len(there) > 100, f"there is data: {len(there)}")
        with (self.program / "LICENSE").open("rb"):
            code, said = self._uninstall_and_hear()
        check(code == 2 and "LICENSE" in said and any(text in said for text in DATA_SAFE), f"it names the file, the data is safe: {code} {said[-600:]}")
        check(data() == there and self._entries() == entries and bool(self.registered()), "nothing of the data went, and no key")

    def _file_taken_meanwhile(self) -> None:
        """Another program takes a file of the program while the data goes: the data is gone, and the uninstaller says that too."""
        settings, taken, over = self.home / "config" / "pados.env", threading.Event(), threading.Event()

        def take() -> None:
            while settings.exists() and not over.wait(0.02):
                pass
            if not over.is_set():
                with (self.program / "LICENSE").open("rb"):
                    taken.set()
                    over.wait()

        other = threading.Thread(target=take, daemon=True)
        other.start()
        try:
            code, said = self._uninstall_and_hear()
        finally:
            over.set()
            other.join()
        check(taken.is_set() and code == 2 and not self.home.exists(), f"the data is gone, a file was in use: {code} {said[-600:]}")
        check("LICENSE" in said and any(text in said for text in DATA_GONE), f"it says that the data is deleted: {said[-600:]}")

    def _home_id(self) -> str:
        sys.path.insert(0, str(HERE.parents[2] / "src"))
        from pados.enterprise import key_store

        return key_store.scope_of(self.home)

    def portable_zip(self) -> dict[str, Any]:
        with zipfile.ZipFile(self.portable) as bundle:
            bundle.extractall(self.root / "zip")
        program = next(iter((self.root / "zip").iterdir()))
        home = self.root / "home of the zip"
        answer = self.desktop("open", "--no-browser", "--yes", program=program, PADOS_HOME=str(home))
        browser = Browser()
        browser.pair(answer["address"])
        browser.create_project("Portable")
        self.desktop("delete-data", "--yes", program=program, PADOS_HOME=str(home))
        check(not home.exists() and processes_below(self.root) == [], "it leaves nothing behind")
        return {"works": True, "carried": self._carried(program)}

    def _carried(self, unpacked: Path) -> dict[str, Any]:
        """With its data beside the program: used, stopped, copied to a place that every account can read, and used there. Both places
        are beside the test folder, whose long name would leave no room: the data folder may have 97 characters."""
        program = unpacked.rename(self.work / "p")
        (program / "PADOS-Data").mkdir()
        browser = Browser()
        browser.pair(self.desktop("open", "--no-browser", "--yes", program=program, PADOS_HOME="")["address"])
        browser.create_project("Carried")
        self.desktop("stop", program=program, PADOS_HOME="")
        disk = self.work / "另 d"
        disk.mkdir()
        self.call([str(SYSTEM_ROOT / "System32" / "icacls.exe"), str(disk), "/grant", "*S-1-5-11:(OI)(CI)M"], 60)
        there = Path(shutil.copytree(program, disk / "p"))
        self.desktop("delete-data", "--yes", program=program, PADOS_HOME="")
        check(not (program / "PADOS-Data").exists(), "the first one is gone, with its keys in Windows")
        home = there / "PADOS-Data"
        self._confirmed(there, home)
        opened = self.desktop("open", "--no-browser", "--yes", program=there, PADOS_HOME="")
        check(opened["new_place"] == {"keys": True, "left_out": ["pados device"]}, f"the person is told about keys and pairings: {opened['new_place']}")
        rights = self.call([str(SYSTEM_ROOT / "System32" / "icacls.exe"), str(home)], 60).stdout
        check(rights.count(b"(OI)(CI)") == rights.count(b"(F)") == 3, f"only this account, SYSTEM and the administrators: {rights!r}")
        browser.pair(opened["address"])
        check(browser.projects() == ["Carried"], "the project is there")
        browser.create_project("Made there")
        named = (home / "config" / "pados.env").read_text(encoding="utf-8")
        check(str(program) not in named and str(home / "data" / "workspace") in named, "the settings name the new place")
        check(not (program / "PADOS-Data").exists(), "nothing is made at the old place")
        check(len(list((home / "data" / "workspace").iterdir())) >= 2, "both projects lie beside the program")
        self.desktop("delete-data", "--yes", program=there, PADOS_HOME="")
        check(not home.exists() and names_below(str(program), str(there)) == [], "it leaves nothing behind")
        there.rename(unpacked)  # for the next step
        return {"copied": True, "folders": [about_run.folder(program / "PADOS-Data"), about_run.folder(home)]}

    def _confirmed(self, program: Path, home: Path) -> None:
        """Every door refuses the data of another place and changes nothing. Then the window asks, and this test clicks Yes."""
        def files() -> dict[str, int]:
            return {str(path.relative_to(home)): path.stat().st_mtime_ns for path in home.rglob("*") if path.is_file()}

        before = files()
        for words in (("open", "--no-browser", "--yes"), ("start",), ("status",), ("stop",), ("delete-data", "--yes")):
            refused = self.desktop(*words, program=program, expect=4, PADOS_HOME="")
            check(refused["code"] == "DATA_FROM_ANOTHER_PLACE", f"{words[0]}: {refused}")
        typed = self.call([str(program / "pados.cmd"), "up", "--json"], LIMITS["command"], PADOS_HOME="")
        check(typed.returncode == 1 and b"PADOS.exe" in typed.stdout, f"pados up: {typed.stdout[-600:]!r}")
        check(files() == before, "nothing was changed before the yes")
        self.guard.question = " ".join(str(home).split())
        done = self.launcher("open", "--no-browser", program=program, PADOS_HOME="")
        self.guard.question = ""
        check(done.returncode == 0 and len(self.guard.answered) == 1, f"one question: {done.returncode} {self.guard.answered}")

    def keep_logs(self) -> Path:
        logs = self.work / "logs of the failure"  # the workflow uploads this folder
        logs.mkdir(exist_ok=True)
        with contextlib.suppress(OSError, shutil.Error):  # a log can go while it is copied; the others are there then
            shutil.copytree(self.home / "logs", logs, dirs_exist_ok=True)
        with contextlib.suppress(OSError):
            shutil.copyfile(self.program / "pados-start.log", logs / "pados-start.log")
        with contextlib.suppress(OSError, UnicodeError):  # only from the first line of this run on
            said = (Path(os.environ["TEMP"]) / "PADOS-setup.log").read_text(encoding="utf-16").splitlines()
            ours = itertools.dropwhile(lambda line: self.app_id not in line, said)
            (logs / "PADOS-setup.log").write_text("\n".join(ours), encoding="utf-8")
        return logs

    def end_at_the_limit(self, minutes: float) -> None:
        """Before the workflow ends the step: then nothing of this run would be kept. The runner takes away what still runs."""
        self.steps.append({"step": self.now, "result": "FAILED", "error": f"THE_RUN_REACHED_ITS_LIMIT of {minutes:g} minutes"})
        try:
            with (self.keep_logs() / "where it was.txt").open("w", encoding="utf-8") as file:
                faulthandler.dump_traceback(file)
            self.write_evidence("FAILED")  # last: it asks git and can fail
            sys.stdout.write(f"the run reached its limit of {minutes:g} minutes in: {self.now}\n")
            sys.stdout.flush()
        finally:
            os._exit(1)

    def tidy(self) -> None:
        """After a failure: stop what this run installed, by its own commands, and take its entries away."""
        self.keep_logs()
        if (self.program / "uninstall.exe").is_file():
            with contextlib.suppress(ValueError):  # the guard still knows its window
                self.uninstall("/DELETEDATA=yes")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--packages", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True, help="a new or empty folder")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--setup", type=Path, help="test this setup program instead of building one")
    parser.add_argument("--zip", type=Path, help="with --setup: the portable ZIP of the same build")
    parser.add_argument("--variants", type=Path, help="take the older and the broken version from the work folder of another run")
    parser.add_argument("--folder", default=" 驗收", help="end of the name of the test folder: blanks, Chinese or nothing")
    parser.add_argument("--limit", type=float, help="minutes; the run then keeps its logs and ends, before a workflow ends it")
    parser.add_argument("--hosted", action="store_true", help="a disposable computer: what cannot be tried there fails the run")
    options = parser.parse_args()
    work = options.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    if any(work.iterdir()):
        raise SystemExit("WORK_FOLDER_NOT_EMPTY")
    run = Run(work, options.packages.resolve(), options)
    about_run.refuse_too_long(run.home, run.packages)
    run.root.mkdir()
    run.outside["before"], result = machine_state(), "FAILED"
    if options.limit:
        watch = threading.Timer(options.limit * 60, run.end_at_the_limit, [options.limit])
        watch.daemon = True
        watch.start()
    steps = (("build the three versions", run.build), ("refuse a folder of somebody else", run.refuse_foreign_folder),
             ("several setups at the same moment", lambda: same_moment.several_setups(run)),
             ("clean install", run.clean_install), ("every kind of damage before the first start", lambda: damage_cases.before_first_start(run)),
             ("every native file loads, and only from PADOS and Windows", lambda: loaded_modules.of_everything(run, SYSTEM_ROOT)),
             ("first start, pairing, first project", run.first_start), ("restart", run.restart),
             ("the entries of the Start menu start and stop an undamaged PADOS", lambda: start_menu.of_a_sound_program(run, STARTUP / run.app_id)),
             ("setup and uninstaller refuse while PADOS is at work", lambda: start_menu.while_at_work(run)),
             ("an update that is killed at any point", lambda: hard_cases.killed_updates(run)),
             ("upgrade with a data migration", run.upgrade),
             ("no key and no Remote console yet; Office files and a picture are made, and a folder is imported", lambda: core_functions.used(run)),
             ("the installed files are those of the build", lambda: damage_cases.same_as_built(run)), ("upgrade that fails goes back", run.failed_upgrade),
             ("a start that is ended at its limit", lambda: limits_and_costs.ended_at_the_limit(run)),
             ("what the check of the files costs", lambda: limits_and_costs.cost_of_the_check(run)),
             ("backup, restore --activate, switch back", run.backup_and_restore),
             ("a damaged program that runs is stopped, repaired and removed", lambda: hard_cases.damaged(run)),
             ("every kind of damage through every door", lambda: damage_cases.every_kind(run)),
             ("damage in the data folder's copy is repaired", lambda: damage_cases.in_the_home(run)),
             ("damaged in five ways at upgrade and uninstall", lambda: damage_cases.at_upgrade_and_uninstall(run)),
             ("two installations with the same data", lambda: hard_cases.shared_data(run)),
             ("uninstall keeps the data, install again", run.uninstall_and_return), ("uninstall with the data", run.delete_everything),
             ("portable ZIP", run.portable_zip), ("several PADOS that start at the same moment", lambda: same_start.several_starts(run)))
    try:
        with run.guard:
            for name, action in steps:
                run.step(name, action)
        run.step("the rest of the computer is unchanged", run.outside_unchanged)
        result = "PASSED"
    except (AcceptanceFailed, OSError, subprocess.SubprocessError, ValueError, KeyError, SystemExit) as error:
        sys.stdout.write(f"{error}\n")
        run.tidy()
    run.write_evidence(result)
    return 0 if result == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
