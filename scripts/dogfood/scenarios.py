# SPDX-License-Identifier: AGPL-3.0-only
"""The eight product scenarios on ONE installation of the packages, with one evidence file that names the commit.

    python scripts/dogfood/scenarios.py --packages dist-npm --out EMPTY_FOLDER --pg-bin POSTGRES/bin \\
        --llama-server LLAMA_SERVER --gguf SMALL.gguf --ollama OLLAMA --ollama-models FOLDER --ollama-model NAME

It installs the npm packages without a network, makes one PADOS_HOME with ``pados init``, and starts the live flows of this folder
with the Python and the source of that installation (see installation.py). The flows of an owner's first day (``shared``) use that home
one after the other, started by ``pados up``. The others start the installed server with data of their own. After each flow the SHA-256
of every installed file must be what it was: a flow that writes into the program folder has failed.

scenario_steps.py says which step of which flow proves what. For each step of each scenario the evidence has, separately:

  automated          PASS, FAILED, or NOT_RUN when a proof is missing
  real_runtime       the same, or SIMULATED with the names of the parts that were not the real ones
  real_ui            the same, when a real browser did it on the installed pages at the address of PADOS; else NOT_COVERED
  external_hardware  NOT_NEEDED, or NOT_LIVE_VALIDATED with what is needed
  owner_acceptance   always OPEN: no program accepts anything

The setup program is not started here: its own acceptance (packages/installer/acceptance/run.py) writes Start menu entries. Its evidence
is read with ``--setup-evidence`` and counts only for the same commit and the same packages. Never used: a cloud model, GitHub, the
owner's own PADOS, database or Ollama.

Evidence: ``<out>/SCENARIOS.json``. Exit 0 only when every step passed and the packages were built from this very commit.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import continuous_e2e as continuous  # noqa: E402 - the installed command
import identity_e2e as identity  # noqa: E402 - shared helpers
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers
import model_place  # noqa: E402 - where a local model ran
from scenario_steps import SCENARIOS, STEPS, Proof, Step  # noqa: E402

CONTRACT = "pados.product-scenarios.v1"
PASS, FAILED, NOT_RUN = "PASS", "FAILED", "NOT_RUN"
FLOW_SECONDS = 5400
MAX_MODEL_BYTES = 4 * 1024**3


@dataclass(frozen=True)
class Flow:
    """One live flow of this folder. ``needs`` are the options without which it can not run."""

    script: str
    options: tuple[str, ...] = ()
    shared: bool = False
    browser: bool = True
    needs: tuple[str, ...] = ()
    asks_ollama: bool = False  # then its result must say where the model ran


# In the order in which they run: first the first day of an owner in one installation, then the flows with data of their own.
FLOWS: Mapping[str, Flow] = {
    "everyday": Flow("everyday_e2e.py", shared=True),  # first: it counts the projects that an owner sees
    "map": Flow("work_map_resources_e2e.py", shared=True),
    "background": Flow("background_run_e2e.py", shared=True),
    "knowledge": Flow("knowledge_e2e.py", shared=True),
    "meaning": Flow("meaning_e2e.py", ("--model-root", "{model_root}"), shared=True, needs=("model_root",)),
    "research": Flow("research_schedule_e2e.py", shared=True),
    "chat": Flow("chat_e2e.py", ("--profile", "{profile}"), shared=True, needs=("profile",), asks_ollama=True),
    "picture": Flow("picture_e2e.py", ("--profile", "{profile}"), needs=("profile",), asks_ollama=True),
    "work": Flow("work_management_e2e.py"),
    "engine": Flow("engine_e2e.py", browser=False),
    "factory": Flow("factory_e2e.py", browser=False),
    "exclusive": Flow("exclusive_chat_e2e.py", ("--model", "{gguf}", "--llama-server", "{llama_server}", "--expect", "GPU"),
                      browser=False,
                      needs=("gguf", "llama_server")),
    "gateway": Flow("gateway_simulated_e2e.py"),
    "cloud": Flow("cloud_e2e.py", ("--profile", "{profile}"), needs=("profile",)),
    "device": Flow("device_e2e.py"),
    "phone": Flow("remote_phone_e2e.py"),
    "continuous": Flow("continuous_e2e.py", ("--tarballs", "{packages}", "--profile", "{profile}", "--prefix", "{prefix}"), browser=False,
                       needs=("profile",), asks_ollama=True),
    "accept": Flow("accept_e2e.py", ("--tarballs", "{packages}", "--prefix", "{prefix}"), browser=False),
}
_WITHOUT_POSTGRES = {"gateway"}


# --- the table ----------------------------------------------------------------------------------------------------------
Results = Mapping[str, Mapping[str, str]]  # flow -> step -> PASS, FAILED or NOT_RUN


ORIGIN = "program_under_test_is_the_installed_one"


def results_of(document: Mapping[str, Any]) -> dict[str, str]:
    """The steps of one result file. A name that comes twice has passed only when it passed each time."""
    found: dict[str, str] = {}
    for item in document.get("steps", []):
        said = item.get("status", item.get("result", "PASS" if item.get("passed") else "FAIL"))
        state = PASS if said in {"PASS", "PASSED"} else FAILED if said in {"FAIL", "FAILED"} else NOT_RUN
        found[str(item["step"])] = worst([state, *([found[item["step"]]] if item["step"] in found else [])])
    return found


def worst(states: Iterable[str]) -> str:
    seen = set(states)
    return FAILED if FAILED in seen else NOT_RUN if NOT_RUN in seen or not seen else PASS


def _state(proof: Proof, names: Sequence[str], results: Results) -> str:
    done = results.get(proof.flow, {})
    return worst(done.get(name, NOT_RUN) for name in names)


def judged(step: Step, results: Results) -> dict[str, Any]:
    automated = worst(_state(proof, (*proof.steps, *proof.page), results) for proof in step.proofs)
    simulated = sorted({part for proof in step.proofs for part in proof.simulated})
    pages = [_state(proof, proof.page, results) for proof in step.proofs if proof.page]
    return {
        "scenario": step.scenario, "title": SCENARIOS[step.scenario], "step": step.name, "automated": automated,
        "real_runtime": {"state": "SIMULATED" if simulated and automated == PASS else automated, "simulated_parts": simulated},
        "real_ui": worst(pages) if pages else "NOT_COVERED",
        "external_hardware": {"state": "NOT_LIVE_VALIDATED", "needs": step.external} if step.external else {"state": "NOT_NEEDED"},
        "owner_acceptance": "OPEN",
        "proofs": [{"flow": proof.flow, "steps": {name: results.get(proof.flow, {}).get(name, NOT_RUN) for name in (*proof.steps, *proof.page)},
                    "on_the_page": list(proof.page)} for proof in step.proofs]}


# --- what is tested -----------------------------------------------------------------------------------------------------
def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def packages_of(folder: Path) -> dict[str, str]:
    """The two packages that are installed, each compared with the checksum beside it."""
    found: dict[str, str] = {}
    for name in ("cli", f"runtime-{continuous.identity_platform()}"):
        files = sorted(folder.glob(f"pados-ai-{name}-[0-9]*.tgz"))
        if len(files) != 1:
            raise SystemExit(f"PACKAGE_NOT_CLEAR {name}: {len(files)} files in {folder}")
        digest = sha256(files[0])
        if files[0].with_name(files[0].name + ".sha256").read_text(encoding="ascii").split()[0] != digest:
            raise SystemExit(f"PACKAGE_CHECKSUM_WRONG {files[0].name}")
        found[files[0].name] = digest
    return found


def git(*words: str) -> str:
    return subprocess.run(["git", *words], cwd=dogfood.REPO, capture_output=True, text=True, check=True).stdout.strip()


def setup_results(path: Path | None, commit: str, packages: Mapping[str, str]) -> tuple[dict[str, str], dict[str, Any]]:
    """The acceptance of the setup program counts only for this commit and these packages."""
    if path is None:
        return {}, {"used": False, "reason": "NOT_GIVEN"}
    document = json.loads(path.read_text(encoding="utf-8"))
    about = {"file": path.name, "sha256": sha256(path), "source": document.get("source"), "result": document.get("result")}
    source = document.get("source") or {}
    if source.get("commit") != commit or source.get("dirty") is not False:
        return {}, {**about, "used": False, "reason": "OTHER_COMMIT"}
    if document.get("packages") != dict(packages):
        return {}, {**about, "used": False, "reason": "OTHER_PACKAGES"}
    if document.get("result") != "PASSED":  # also when only a step failed that the table does not name
        return dict.fromkeys(results_of(document), FAILED), {**about, "used": True, "reason": "ACCEPTANCE_FAILED"}
    return results_of(document), {**about, "used": True}


# --- running ------------------------------------------------------------------------------------------------------------
class Ollama:
    """An Ollama of this run, with its own folder of models and its own port. The owner's keeps running untouched."""

    def __init__(self, program: Path, models: Path, log: Path) -> None:
        self.port = identity.free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        with log.open("w", encoding="utf-8") as stream:
            self.process = subprocess.Popen([str(program), "serve"], stdout=stream, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                            env={**os.environ, "OLLAMA_HOST": f"127.0.0.1:{self.port}", "OLLAMA_MODELS": str(models)})
        for _ in range(60):
            with contextlib.suppress(OSError), urllib.request.urlopen(f"{self.url}/api/version", timeout=5):
                return
            time.sleep(1)
        self.stop()
        raise RuntimeError("the Ollama of this run did not start")

    def processes(self) -> dict[int, float]:
        """The processes of this Ollama and when each began."""
        import psutil

        found: dict[int, float] = {}
        with contextlib.suppress(psutil.NoSuchProcess):
            for item in [psutil.Process(self.process.pid), *psutil.Process(self.process.pid).children(recursive=True)]:
                with contextlib.suppress(psutil.NoSuchProcess):
                    found[item.pid] = item.create_time()
        return found

    def stop(self) -> None:
        end_tree(self.process)


def end_tree(process: subprocess.Popen[Any]) -> None:
    """End a process that this run started, and what it started."""
    import psutil

    with contextlib.suppress(psutil.NoSuchProcess):
        for item in [*psutil.Process(process.pid).children(recursive=True), psutil.Process(process.pid)]:
            with contextlib.suppress(psutil.NoSuchProcess):
                item.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=30)


class Scenarios:
    def __init__(self, args: argparse.Namespace, out: Path) -> None:
        self.args, self.out, self.root = args, out, out / "installation"
        self.root.mkdir()
        self.run = dogfood.Run(out / "runner")
        self.app = continuous.Installed(self.run, self.root / "prefix", self.root / "home")
        self.cluster = dogfood.Cluster(args.pg_bin, self.root, identity.free_port())
        self.ollama: Ollama | None = None
        self.values = {"packages": str(args.packages), "prefix": str(self.root / "prefix"), "gguf": str(args.gguf or ""),
                       "llama_server": str(args.llama_server or ""), "profile": "",
                       "model_root": str(args.model_root.resolve()) if args.model_root else ""}
        self.results: dict[str, dict[str, str]] = {}
        self.flows: dict[str, dict[str, Any]] = {}
        self.program: dict[str, str] = {}

    # --- the installation ---
    def install(self) -> dict[str, Any]:
        files = [str(path) for name in self.args.digests for path in [self.args.packages / name]]
        npm = "npm.cmd" if continuous.WINDOWS else "npm"
        done = self.run.command("npm_install", [npm, "install", "-g", "--prefix", self.values["prefix"], "--offline", "--no-audit", "--no-fund",
                                                *files], dict(os.environ))
        if done.returncode != 0 or not self.app.script.is_file():
            raise RuntimeError("the packages could not be installed; see runner/npm_install.log")
        self.cluster.start()
        self.app.pados("init", "init", "--non-interactive", "--storage", "LIGHTWEIGHT", "--db-host", "127.0.0.1", "--db-port",
                       str(self.cluster.port), "--db-user", "pados", "--db-name", "pados_scenarios", "--db-password-ref",
                       "secretref://libpq/passfile", "--api-port", str(identity.free_port()), "--create-databases", "--browser-pairing", "--json")
        self.app.configure(PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS="3600")  # a flow pairs once and may then wait for a schedule
        self.program = self.installed_files()
        built = json.loads((self.app_folder() / "runtime-manifest.json").read_text(encoding="utf-8"))
        return {"version": built.get("package_version"), "source": built.get("source"), "files": len(self.program), "files_sha256": self.digest()}

    def installed_files(self) -> dict[str, str]:
        """The SHA-256 of every installed file: the npm packages, and the version that ``pados init`` made from them."""
        prefix = Path(self.values["prefix"])
        packages = {path.relative_to(prefix).as_posix(): sha256(path) for path in sorted(prefix.rglob("*")) if path.is_file()}
        return {**{f"npm/{name}": digest for name, digest in packages.items()},
                **{f"home/{name}": digest for name, digest in self.app.program_files().items()}}

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.program, sort_keys=True).encode()).hexdigest()

    def app_folder(self) -> Path:
        current = json.loads((self.app.home / "runtime" / "current.json").read_text(encoding="utf-8"))["version"]
        return self.app.home / "runtime" / str(current) / "app"

    def model(self) -> dict[str, Any]:
        """The installed program measures the small model on this computer. Flows that need a measured model use the result."""
        if not (self.args.ollama and self.args.ollama_models and self.args.ollama_model):
            return {"used": False, "reason": "NO_OLLAMA_GIVEN"}
        self.ollama = Ollama(self.args.ollama, self.args.ollama_models, self.out / "ollama.log")
        self.app.configure(OLLAMA_BASE_URL=self.ollama.url, PADOS_CHAT_PROVIDER="ollama", PADOS_CHAT_MODEL=self.args.ollama_model)
        code, said = self.app.pados("model_measure", "model", "measure", "ollama-local", self.args.ollama_model, "--license", "Apache-2.0",
                                    "--models-dir", str(self.args.ollama_models), check=False)
        if code != 0 or "report" not in said:
            return {"used": False, "reason": "NOT_MEASURED", "exit": code}
        kept = shutil.copyfile(said["report"], self.out / "MODEL_CAPABILITY_PROFILE.json")
        self.values["profile"] = str(kept)
        return {"used": True, "model": self.args.ollama_model, "measured": said.get("measured"), "profile_sha256": sha256(Path(kept))}

    # --- the flows ---
    def environment(self, name: str, flow: Flow) -> dict[str, str]:
        app, work = self.app_folder(), self.out / "work" / name
        work.mkdir(parents=True)
        temporary = self.out / "tmp" / name
        temporary.mkdir(parents=True)
        kept = {key: value for key, value in os.environ.items() if not key.startswith(("PADOS_", "PYTHON", "E2E_"))}
        shared = {"E2E_HOME": str(self.app.home), "E2E_LAUNCHER": str(self.app.script)} if flow.shared else {}
        return {**kept, **shared, "PYTHONPATH": str(app / "src"), "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
                "E2E_PROGRAM": str(app), "E2E_WORK": str(work), **dict.fromkeys(("TMP", "TEMP", "TMPDIR"), str(temporary)),
                **({"OLLAMA_BASE_URL": self.ollama.url} if self.ollama else {})}

    def command(self, name: str, flow: Flow) -> list[str]:
        manifest = json.loads((self.app_folder() / "runtime-manifest.json").read_text(encoding="utf-8"))
        python = self.app_folder().parent / manifest["python_executable"]
        postgres = [] if name in _WITHOUT_POSTGRES else ["--pg-bin", str(self.args.pg_bin)]
        port = ["--pg-port", str(identity.free_port())] if postgres and name not in {"accept", "factory"} else []
        scan = ["--tesseract", str(self.args.tesseract)] if name == "knowledge" and self.args.tesseract else []
        worker = ["--real-worker", self.args.real_worker] if name == "factory" and self.args.real_worker else []
        return [str(python), "-B", "-X", "utf8", str(HERE / flow.script), "--out", str(self.out / "flows" / name), *postgres, *port, *worker, *scan,
                *(["--playwright"] if flow.browser else []), *(item.format(**self.values) for item in flow.options)]

    def flow(self, name: str, flow: Flow) -> None:
        missing = [need for need in flow.needs if not self.values[need]]
        if missing:
            self.flows[name] = {"state": NOT_RUN, "reason": f"missing: {', '.join(missing)}"}
            return
        started, log = time.monotonic(), self.out / "flows" / f"{name}.log"
        log.parent.mkdir(exist_ok=True)
        with log.open("w", encoding="utf-8") as stream:
            process = subprocess.Popen(self.command(name, flow), env=self.environment(name, flow), cwd=self.out / "work" / name,
                                       stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT)
            try:
                code: int | None = process.wait(timeout=FLOW_SECONDS)
            except subprocess.TimeoutExpired:
                end_tree(process)
                code = None
        self.flows[name] = self.judge(name, flow, code, round(time.monotonic() - started))

    def judge(self, name: str, flow: Flow, code: int | None, seconds: int) -> dict[str, Any]:
        folder = self.out / "flows" / name
        files = sorted(folder.glob("*_RESULT.json"))
        document = json.loads(files[0].read_text(encoding="utf-8")) if files else {}
        self.results[name] = results_of(document)
        place = self.place(flow, document, time.time() - seconds - 2)
        if place.get("refused"):  # words about another process or model prove nothing about this run
            self.results[name][model_place.STEP] = FAILED
        after = self.installed_files()
        changed = sorted(key for key in self.program.keys() | after.keys() if self.program.get(key) != after.get(key))
        if changed or self.results[name].get(ORIGIN) != PASS:  # nothing that this flow showed counts any more, also when it does not say
            self.results[name] = dict.fromkeys(self.results[name], FAILED)
        failed = [step for step, state in self.results[name].items() if state == FAILED]
        proven = code == 0 and not changed and bool(files) and not failed and self.results[name].get(ORIGIN) == PASS
        return {"state": PASS if proven else FAILED, "exit": code, **({"model_place": place} if place else {}), "seconds": seconds,
                "started_with": "pados up, in the one shared installation" if flow.shared else "the installed program, with data of its own",
                "result_sha256": sha256(files[0]) if files else None, "failed_steps": failed, "program_files_changed": changed[:20]}

    def place(self, flow: Flow, document: Mapping[str, Any], started: float) -> dict[str, Any]:
        """Where the model of this flow ran, from its result, and whether that is about the Ollama and the model of this run."""
        if not flow.asks_ollama:
            return {}
        said = [item for item in document.get("steps", []) if item.get("step") == model_place.STEP]
        if not said or self.ollama is None:
            return {"refused": "NOT_SAID"}
        profile = json.loads(Path(self.values["profile"]).read_text(encoding="utf-8"))["profile"]["artifact"]
        detail = dict(said[-1].get("detail") or {})
        refused = model_place.not_of_this_run(detail, servers=self.ollama.processes(), model=str(profile["artifact_ref"]),
                                              digest=str(profile["manifest_digest"]), started=started, ended=time.time())
        return {**{key: detail.get(key) for key in ("source", "model", "digest", "size_bytes", "size_vram_bytes", "ran_on", "pid", "observed_at",
                                                    "page_says", "why")}, "refused": refused}

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.app.pados("down", "down", "--json", check=False)
        if self.ollama:
            self.ollama.stop()
        self.cluster.stop()


# --- the evidence -------------------------------------------------------------------------------------------------------
def evidence(args: argparse.Namespace, world: Scenarios, facts: Mapping[str, Any], started: float) -> dict[str, Any]:
    commit, dirty = git("rev-parse", "HEAD"), bool(git("status", "--porcelain", "--untracked-files=no"))
    found, setup = setup_results(args.setup_evidence, commit, args.digests)
    results: Results = {**world.results, **({"setup": found} if found else {})}
    table = [judged(step, results) for step in STEPS]
    source = (facts.get("installation") or {}).get("source") or {}
    bound = not dirty and source.get("commit") == commit and source.get("dirty") is False
    counts = {state: sum(item["automated"] == state for item in table) for state in (PASS, FAILED, NOT_RUN)}
    flows_pass = bool(world.flows) and all(item["state"] == PASS for item in world.flows.values())
    return {
        "contract": CONTRACT, "commit": commit, "clean_checkout": not dirty, "packages": args.digests, "built_from_this_commit": bound,
        "verdict": PASS if bound and flows_pass and counts[PASS] == len(table) else FAILED, "counts": counts, "platform": platform.platform(),
        "seconds": int(time.time() - started), "finished": datetime.now(UTC).isoformat(), **facts, "setup_acceptance": setup,
        "coding_worker": args.real_worker or "STAND_IN", "text_recognition": "TESSERACT" if args.tesseract else "NO_TESSERACT_GIVEN", "owner_acceptance": "OPEN",
        "pages": "The installed files, opened at the address of PADOS itself in Chromium. No Vite and nothing in between.",
        "steps": table, "flows": world.flows}


def summary(document: Mapping[str, Any]) -> str:
    lines = [f"{item['scenario']} {item['step']}: {item['automated']} | runtime {item['real_runtime']['state']} | page {item['real_ui']} | "
             f"external {item['external_hardware']['state']}" for item in document["steps"]]
    return "\n".join([*lines, f"SCENARIOS {document['verdict']} {document['counts']} built from this commit: {document['built_from_this_commit']}"])


def arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=str(__doc__).splitlines()[0])
    parser.add_argument("--packages", type=Path, required=True, help="folder with the .tgz files of packages/scripts/pack.js")
    parser.add_argument("--out", type=Path, required=True, help="a new or empty folder outside the repository")
    parser.add_argument("--pg-bin", type=Path, required=True, help="PostgreSQL bin folder with pgvector: private servers are started from it")
    parser.add_argument("--llama-server", type=Path, help="llama.cpp server, for the exclusive mode")
    parser.add_argument("--gguf", type=Path, help="a small GGUF model")
    parser.add_argument("--ollama", type=Path, help="the ollama program; it is started on a port of its own")
    parser.add_argument("--ollama-models", type=Path, help="a folder of models for that Ollama, never the owner's own")
    parser.add_argument("--ollama-model", help="the name of a small model in it")
    parser.add_argument("--model-root", type=Path, help="a folder with the installed embedding model, for the search by meaning; it is only read")
    parser.add_argument("--tesseract", type=Path, help="an installed Tesseract with English, for the scan; without it that step is NOT_RUN")
    parser.add_argument("--setup-evidence", type=Path, help="evidence of packages/installer/acceptance/run.py for the same packages")
    parser.add_argument("--real-worker", choices=("claude",), help="scenario 3 with the installed Claude Code: a call to a cloud model")
    parser.add_argument("--only", nargs="+", choices=tuple(FLOWS), help="only these flows; the others are NOT_RUN")
    args = parser.parse_args(argv)
    args.packages, args.out = args.packages.resolve(), args.out.resolve()
    if args.out.is_relative_to(dogfood.REPO):
        parser.error("--out must be outside the repository")
    if args.out.exists() and any(args.out.iterdir()):
        parser.error("--out is not empty")
    if args.gguf and args.gguf.stat().st_size > MAX_MODEL_BYTES:
        parser.error("this run takes small models only")
    args.digests = packages_of(args.packages)
    return args


def _recorded(facts: dict[str, Any], name: str, action: Callable[[], dict[str, Any]]) -> None:
    facts[name] = action()


def main(argv: Sequence[str] | None = None) -> int:
    args, started = arguments(argv), time.time()
    args.out.mkdir(parents=True, exist_ok=True)
    world, facts = Scenarios(args, args.out), dict[str, Any]()
    target = args.out / "SCENARIOS.json"

    def write() -> dict[str, Any]:
        document = evidence(args, world, facts, started)
        target.write_text(json.dumps(document, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        return document

    try:
        _recorded(facts, "installation", world.install)
        _recorded(facts, "model", world.model)
        for name, flow in FLOWS.items():
            if args.only and name not in args.only:
                world.flows[name] = {"state": NOT_RUN, "reason": "not chosen"}
                continue
            world.flow(name, flow)
            sys.stdout.write(f"[{world.flows[name]['state']}] {name} {world.flows[name].get('seconds', 0)} s "
                             f"{world.flows[name].get('failed_steps', '')}\n")
            sys.stdout.flush()
            write()  # a run that is ended from outside leaves what it knew
    except Exception as error:  # noqa: BLE001 - recorded, and then the run has failed
        facts["stopped"] = f"{type(error).__name__}: {error}"[:800]
    finally:
        world.close()
    document = write()
    sys.stdout.write(summary(document) + "\n")
    return 0 if document["verdict"] == PASS and "stopped" not in facts else 1


if __name__ == "__main__":
    raise SystemExit(main())
