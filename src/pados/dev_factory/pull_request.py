# SPDX-License-Identifier: AGPL-3.0-only
"""An accepted candidate becomes a DRAFT pull request on GitHub, when a person at a terminal says so.

What can reach GitHub is one branch with the commits of this run and nothing else: the plan's base must already be in the
default branch there, so no earlier private commit travels along, and every commit is looked through for keys again.

The push is made from a new, empty, temporary repository that only borrows the objects. The person's Git configuration,
other branches and tags take no part. It is a plain push of one commit to one branch of the run's own name: never with
force, never to the default branch. Nothing here merges, and nothing marks a draft as ready.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pados.connectivity.storage import StoreLockTimeout, atomic_write_json, read_json, store_lock
from pados.dev_factory import control
from pados.dev_factory.journal import DONE, Journal
from pados.dev_factory.plan import FactoryError, Plan
from pados.dev_factory.process import trusted_program
from pados.dev_factory.project_level import ProjectGate
from pados.dev_factory.shown import escaped, hide_keys
from pados.dev_factory.tree import Repository, secret_shaped
from pados.enterprise.classification import DataClassification
from pados.operability.host_program import search_path

RECORD = "pull_request.json"
RECORD_SCHEMA = "pados.dev-factory.pull-request.v1"
TITLE_MAX = 120
ANSWER_MAX = 4_000_000  # bytes of one answer of gh; the program is ended when it writes more
ANSWER_SECONDS = 120
BODY_TEXT_MAX = 20_000
# GitHub, or a service that listens to it, reads these from the pushed branch and acts on them before anybody reviewed it:
# what runs, with which keys, who has to approve, where parts and large files come from, what a review does not show.
_STEERING_FOLDERS = frozenset({".github", ".devcontainer", ".circleci", ".buildkite", ".woodpecker"})
_STEERING_FILES = frozenset({
    "action.yml", "action.yaml", "codeowners", ".gitmodules", ".gitattributes", ".lfsconfig", ".devcontainer.json", ".travis.yml",
    ".gitlab-ci.yml", ".drone.yml", ".woodpecker.yml", ".woodpecker.yaml", ".cirrus.yml", ".appveyor.yml", "appveyor.yml", "azure-pipelines.yml", "azure-pipelines.yaml",
    "bitbucket-pipelines.yml", "jenkinsfile", ".pre-commit-config.yaml", "cloudbuild.yaml", "cloudbuild.yml"})
CI_NOTICE = ("GitHub can run this code as soon as the branch is there, before anybody reviewed it there: workflows that start on a "
             "push or a pull request run its tests and build scripts, with the secrets that they are given.")
PROTOCOL = "https"  # the only way out
_ORIGIN = re.compile(r"(?:https://(?:[^/@\s]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
                     r"(?P<owner>[A-Za-z0-9][A-Za-z0-9-]{0,38})/(?P<name>[A-Za-z0-9._-]{1,100}?)(?:\.git)?/?")
_FULL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}")
_PULL_REQUEST = re.compile(r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/pull/[0-9]+")
# What the GitHub command line needs to find its own sign-in; nothing else of the environment is passed on.
_GH_ENVIRONMENT = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                   "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "GH_CONFIG_DIR", "GH_TOKEN", "GITHUB_TOKEN",
                   "HTTPS_PROXY", "NO_PROXY")


@dataclass(frozen=True)
class Offer:
    """Everything the confirmation shows, and exactly what is then sent."""

    repository: str
    visibility: str
    address: str
    into: str
    branch: str
    commit: str
    commits: tuple[str, ...]  # their messages, oldest first
    files: tuple[str, ...]
    title: str
    body: str
    program: str
    repository_id: str

    def shown(self) -> dict[str, Any]:
        return {"repository": self.repository, "visibility": self.visibility, "draft_pull_request_into": self.into, "new_branch": self.branch,
                "commit": self.commit, "commits": list(self.commits), "files": list(self.files), "title": self.title, "text": self.body,
                "program": self.program, "before_you_confirm": CI_NOTICE, "what_happens": "One branch is pushed and one DRAFT pull request is opened. Nothing is merged."}


def _address(full_name: str) -> str:
    return f"https://github.com/{full_name}.git"


def _limited(program: subprocess.Popen[bytes]) -> bytes | None:
    """What the program writes, or None when that is more than ``ANSWER_MAX``. It is ended then, and when its time is over."""
    late = threading.Timer(ANSWER_SECONDS, program.kill)
    late.start()
    try:
        with program:  # closes the pipe and waits
            said = program.stdout.read(ANSWER_MAX + 1) if program.stdout is not None else b""
            if len(said) > ANSWER_MAX:
                program.kill()
    finally:
        late.cancel()
    return said if len(said) <= ANSWER_MAX else None


class GitHub:
    """The installed ``gh``, called without a prompt and outside any checkout."""

    def __init__(self, folder: Path, project: tuple[Path, ...] = ()) -> None:
        self.program, self._folder, self._project = trusted_program("gh", project), folder, project

    @staticmethod
    def environment(project: tuple[Path, ...] = ()) -> dict[str, str]:
        kept = {key: value for key, value in os.environ.items() if key.upper() in _GH_ENVIRONMENT}
        return {**kept, "PATH": search_path(kept.get("PATH", ""), project), "GH_HOST": "github.com", "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}

    def call(self, *arguments: str, code: str) -> str:
        try:
            program = subprocess.Popen([self.program, *arguments], cwd=self._folder, env=self.environment(self._project),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            raise FactoryError(code) from None
        said = _limited(program)
        if said is None:
            raise FactoryError("GITHUB_ANSWER_TOO_LARGE")
        if program.returncode != 0:
            raise FactoryError(code)
        return said.decode("utf-8", "replace")

    def about(self, full_name: str) -> dict[str, Any]:
        said = self.call("repo", "view", full_name, "--json", "id,nameWithOwner,visibility,isArchived,defaultBranchRef",
                         code="GITHUB_REPOSITORY_UNAVAILABLE")
        try:
            document = json.loads(said)
            name, default = str(document["nameWithOwner"]), str(document["defaultBranchRef"]["name"])
            found = {"id": str(document["id"]), "name": name, "visibility": str(document["visibility"]).upper(), "archived": document["isArchived"] is not False,
                     "default": default}
        except (ValueError, KeyError, TypeError):
            raise FactoryError("GITHUB_ANSWER_UNREADABLE") from None
        if not _FULL_NAME.fullmatch(name) or not default:
            raise FactoryError("GITHUB_ANSWER_UNREADABLE")
        return found

    def open_request(self, offer: Offer) -> str | None:
        """The address of the open draft of this branch, from an attempt that was interrupted. Any other is refused."""
        said = self.call("pr", "list", "--repo", offer.repository, "--head", offer.branch, "--state", "open", "--json",
                         "url,isDraft,baseRefName,headRefOid,isCrossRepository",
                         code="GITHUB_ANSWER_UNREADABLE")
        try:
            ours = [item for item in json.loads(said) if item["isCrossRepository"] is False]  # a fork may use the same name
            if not ours:
                return None
            [item] = ours
            url, same = str(item["url"]), (item["isDraft"], item["baseRefName"], item["headRefOid"]) == (True, offer.into, offer.commit)
        except (ValueError, KeyError, TypeError):
            raise FactoryError("GITHUB_ANSWER_UNREADABLE") from None
        if not same or not _PULL_REQUEST.fullmatch(url):
            raise FactoryError("ANOTHER_PULL_REQUEST_EXISTS")
        return url

    def create_draft(self, offer: Offer) -> str:
        body = self._folder / "body.md"
        body.write_text(offer.body, encoding="utf-8")
        said = self.call("pr", "create", "--repo", offer.repository, "--draft", "--base", offer.into, "--head", offer.branch,
                         f"--title={offer.title}", "--body-file", str(body), code="PULL_REQUEST_NOT_CREATED")
        found = _PULL_REQUEST.search(said)
        if found is None:
            raise FactoryError("GITHUB_ANSWER_UNREADABLE")
        return found[0]


class Outbox:
    """The temporary repository a push is made from. It holds no hooks and no configuration of the person's."""

    def __init__(self, folder: Path, source: Repository, program: str) -> None:
        self._folder, self._project = folder / "outbox.git", source.project
        # This repository has no settings of the project to override, and it is the one place that may use the network.
        kept = {key: value for key, value in source.environment.items()
                if key not in ("GIT_INDEX_FILE", "GIT_ALLOW_PROTOCOL") and not key.startswith(("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
        # The credential helper is gh, so the push signs in as gh does and needs what gh needs.
        self._environment = {**GitHub.environment(source.project), **kept, "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(source.git_dir / "objects")}
        helper = f"!{shlex.quote(Path(program).as_posix())} auth git-credential"
        self._config = ("credential.helper=", f"credential.helper={helper}", "protocol.allow=never",
                        f"protocol.{PROTOCOL}.allow=always", "http.followRedirects=false", "gc.auto=0", "maintenance.auto=false")
        self._run("init", "--quiet", "--bare", "--template=", str(self._folder), code="GIT_UNAVAILABLE", inside=False)

    def _run(self, *arguments: str, code: str, inside: bool = True) -> str:
        config = [part for item in self._config for part in ("-c", item)]
        where = [f"--git-dir={self._folder}"] if inside else []
        try:
            done = subprocess.run([trusted_program("git", self._project), *config, *where, *arguments], cwd=self._folder.parent, env=self._environment,
                                  stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=600)
        except (OSError, subprocess.TimeoutExpired):
            raise FactoryError(code) from None
        if done.returncode != 0:
            raise FactoryError(code)
        return done.stdout.decode("utf-8", "replace")

    def require_base(self, address: str, into: str, base: str) -> None:
        """The base must already be known to the readers of that repository, or the push would send older commits too."""
        self._run("fetch", "--quiet", "--no-tags", address, f"refs/heads/{into}:refs/heads/theirs", code="GITHUB_NOT_REACHED")
        self._run("merge-base", "--is-ancestor", base, "refs/heads/theirs", code="BASE_NOT_ON_GITHUB")

    def remote(self, address: str, branch: str) -> str | None:
        said = self._run("ls-remote", "--heads", address, f"refs/heads/{branch}", code="GITHUB_NOT_REACHED").split()
        return said[0] if said else None

    def push(self, address: str, commit: str, branch: str) -> None:
        self._run("push", "--quiet", address, f"{commit}:refs/heads/{branch}", code="PUSH_REFUSED")
        if self.remote(address, branch) != commit:
            raise FactoryError("PUSH_REFUSED")


def _fenced(text: str) -> str:
    """Text of a plan or an agent as a code block: no mention, no issue reference and no markup takes effect."""
    longest = max((len(item) for item in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{escaped(text)[:BODY_TEXT_MAX]}\n{fence}"


def _body(plan: Plan, commit: str, files: Sequence[str]) -> str:
    tasks = "\n".join(f"- {task.task_id} ({task.risk.value}, worker {task.worker}): {task.objective}" for task in plan.tasks)
    return ("Draft from the PADOS development factory. A machine wrote this change; a person has to review it before it is merged.\n\n"
            f"Goal:\n\n{_fenced(plan.goal)}\n\nTasks:\n\n{_fenced(tasks)}\n\nFiles changed: {len(files)}. Every task passed its checks in "
            "a sandbox and a review by an agent that did not write it.\n\n"
            f"- commit `{commit}`\n- base `{plan.base}`\n- plan `{plan.digest}`\n")


def _title(plan: Plan) -> str:
    line = escaped(" ".join(plan.goal.split()), keep="")
    return line if len(line) <= TITLE_MAX else f"{line[:TITLE_MAX - 3]}..."


def _accepted(journal: Journal, repository: Repository) -> str:
    """The commit of a finished run; every task has passed or was accepted by a person."""
    state = journal.state()
    if any(item["status"] != DONE for item in state["tasks"].values()):
        raise FactoryError("RUN_NOT_FINISHED")
    commit = str(state["checkpoint"])
    if repository.ref(repository.branch) != commit:
        raise FactoryError("RUN_BRANCH_MOVED")
    return commit


def _without_keys(repository: Repository, base: str, commit: str) -> tuple[str, ...]:
    """The messages of the commits that would be sent. A line that was removed again later is sent as well, so each commit is searched."""
    commits = repository.commits_between(base, commit)
    if not commits:
        raise FactoryError("RUN_CHANGED_NOTHING")
    messages = [repository.message(item) for item in commits]
    texts = [*messages, *(repository.diff(f"{item}^", item).encode("utf-8", "replace") for item in commits)]
    if secret_shaped(texts):
        raise FactoryError("CHANGE_HOLDS_A_KEY")
    return tuple(item.decode("utf-8", "replace").strip() for item in messages)


def steering(files: Sequence[str]) -> tuple[str, ...]:
    """The files that GitHub or a build service obeys. In any spelling, at any depth: too many are named rather than too few."""
    def steers(path: str) -> bool:
        *folders, name = path.casefold().split("/")
        return name in _STEERING_FILES or bool(_STEERING_FOLDERS.intersection(folders))

    return tuple(item for item in files if steers(item))


def _refuse_steering(repository: Repository, base: str, commit: str) -> None:
    """Every commit is looked at: a branch or a tag can be made from an earlier one."""
    for item in repository.commits_between(base, commit):
        if steering(repository.changed(repository.tree_of(f"{item}^"), repository.tree_of(item))):
            raise FactoryError("CHANGE_STEERS_GITHUB")


def origin_name(repository: Repository, checkout: Path) -> str:
    """``owner/name`` on github.com that the repository's ``origin`` stands for. Nothing is contacted."""
    origin = _ORIGIN.fullmatch(repository.origin(checkout))
    if origin is None:
        raise FactoryError("ORIGIN_IS_NOT_GITHUB")
    return f"{origin['owner']}/{origin['name']}"


def _target(github: GitHub, repository: Repository, plan: Plan, level: DataClassification) -> dict[str, Any]:
    about = github.about(origin_name(repository, Path(plan.repository)))
    if about["archived"]:
        raise FactoryError("GITHUB_REPOSITORY_IS_ARCHIVED")
    _readers_may_see(about["visibility"], level)
    if about["default"] == repository.branch:
        raise FactoryError("BRANCH_IS_THE_DEFAULT_BRANCH")
    return about


def _readers_may_see(visibility: str, level: DataClassification) -> None:
    if visibility not in ("PRIVATE", "INTERNAL") and level is not DataClassification.PUBLIC:
        raise FactoryError("REPOSITORY_IS_PUBLIC_AND_THE_CODE_IS_NOT")


def _still_there(github: GitHub, offer: Offer, gate: ProjectGate, plan: Plan) -> None:
    """Right before something is sent: the same repository as the person saw, and its readers may still see the project."""
    now = github.about(offer.repository)
    if (now["id"], now["name"], now["default"]) != (offer.repository_id, offer.repository, offer.into):
        raise FactoryError("GITHUB_REPOSITORY_CHANGED")
    if now["archived"]:
        raise FactoryError("GITHUB_REPOSITORY_IS_ARCHIVED")
    _readers_may_see(now["visibility"], gate.level(plan))
    if now["visibility"] != offer.visibility:  # the person said yes to other readers
        raise FactoryError("GITHUB_REPOSITORY_CHANGED")


def prepare(journal: Journal, plan: Plan, folder: Path, level: DataClassification) -> tuple[Offer, GitHub, Outbox]:
    """Everything that can be refused before a person is asked. Reads GitHub and changes nothing there."""
    repository = Repository.open(Path(plan.repository), journal.directory.name, journal.directory)
    commit = _accepted(journal, repository)
    messages = _without_keys(repository, plan.base, commit)
    _refuse_steering(repository, plan.base, commit)
    github = GitHub(folder, repository.project)
    about = _target(github, repository, plan, level)
    files = repository.changed(repository.tree_of(plan.base), repository.tree_of(commit))
    title, body = _title(plan), _body(plan, commit, files)
    if any(hide_keys(item) != item for item in (" ".join(plan.goal.split()), title, body)):
        raise FactoryError("PULL_REQUEST_TEXT_HOLDS_A_KEY")
    address = _address(about["name"])
    outbox = Outbox(folder, repository, github.program)
    outbox.require_base(address, about["default"], plan.base)
    if outbox.remote(address, repository.branch) not in (None, commit):
        raise FactoryError("BRANCH_EXISTS_ON_GITHUB")
    return Offer(repository=about["name"], visibility=about["visibility"], address=address, into=about["default"], branch=repository.branch,
                 commit=commit, commits=messages, files=files, title=title, body=body,
                 program=github.program, repository_id=about["id"]), github, outbox


def created(directory: Path) -> dict[str, str] | None:
    """The record of the pull request, if its address is one of GitHub."""
    document = read_json(directory / RECORD)
    if not isinstance(document, Mapping) or document.get("schema") != RECORD_SCHEMA or not _PULL_REQUEST.fullmatch(str(document.get("url"))):
        return None
    return {key: str(document.get(key)) for key in ("url", "repository", "branch", "commit")}


def publish(journal: Journal, gate: ProjectGate, confirm: Callable[[Offer], str]) -> dict[str, str]:
    """Prepare, let ``confirm`` show the offer and take the person's word (it raises otherwise), push and open the draft.

    GitHub is outside this computer like the agents are, so ``gate`` is asked too: first, and again right before the push."""
    directory = journal.directory
    try:
        with store_lock(journal.lock, timeout=1.0), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
            control.refuse_discarded(directory)
            if created(directory) is not None:
                raise FactoryError("PULL_REQUEST_EXISTS")
            plan = journal.plan()
            offer, github, outbox = prepare(journal, plan, Path(name), gate.level(plan))
            person = confirm(offer)
            journal.event("PULL_REQUEST_CONFIRMED", detail=f"{offer.repository} {offer.commit} by {person}")
            _still_there(github, offer, gate, plan)  # reading and typing take time
            control.refuse_discarded(directory)  # the page may have discarded it meanwhile
            outbox.push(offer.address, offer.commit, offer.branch)
            journal.event("BRANCH_PUSHED", detail=f"{offer.repository} {offer.branch}")
            _still_there(github, offer, gate, plan)  # the text of the draft goes out too, and a push can take minutes
            control.refuse_discarded(directory)
            url = github.open_request(offer) or github.create_draft(offer)
            record = {"url": url, "repository": offer.repository, "branch": offer.branch, "commit": offer.commit}
            atomic_write_json(directory / RECORD, {"schema": RECORD_SCHEMA, **record})
            journal.event("PULL_REQUEST_CREATED", detail=url)
            return record
    except StoreLockTimeout:
        raise FactoryError("RUN_ALREADY_ACTIVE") from None
