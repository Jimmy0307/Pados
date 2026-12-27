# SPDX-License-Identifier: AGPL-3.0-only
"""The run loop: propose, check, review, repair, checkpoint, and ask when it cannot or must not decide.

The unit of work is a Git tree id. It is computed before anything runs, the checks and the review each get their own
verified export of it, and the commit is made from the id, so neither can influence what is committed. The saved state
is what counts; the branch only follows it. An interrupted attempt counts as a failed one.
"""
from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from pados.config import Settings
from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.dev_factory import agents, control, conversation
from pados.dev_factory.conversation import MAX_ROUNDS, Review, Shelf, Work, applied, parse, review_prompt, work_prompt
from pados.dev_factory.journal import DONE, FROM_ISSUE, ISSUE, PENDING, REJECTED, WAITING, WORKING, Journal, with_task
from pados.dev_factory.plan import Agent, FactoryError, Plan, Task, high_risk, reviewer_of
from pados.dev_factory.process import programs
from pados.dev_factory.project_level import HELD, ProjectGate, Projects
from pados.dev_factory.sandbox import Limits, Sandbox, SandboxResult, Toolchain
from pados.dev_factory.sandbox.toolchain import prepare
from pados.dev_factory.shown import hide_keys, without_places
from pados.dev_factory.tree import MAX_DIFF_CHARS, Export, Repository, outside, project_folders, secret_shaped
from pados.extensions.store import ExtensionError
from pados.operability.stop_signal import StepStopped, StopCheck, raise_if_stopped, watching
from pados.skills.store import SkillStore

AgentCall = Callable[..., agents.AgentResult]
PERSON_ASKED = "A person asked for another attempt: "
NOT_SENT_AGAIN = ("(not shown: the previous attempt, made by an earlier version of PADOS, touched text shaped like a credential. Do not change the "
                  "files that hold it; a person has to take the credential out)")
OPTIONS = {"HIGH_RISK_RESULT": ("ACCEPT", "RETRY", "REJECT"), "ATTEMPTS_EXHAUSTED": ("RETRY", "REJECT"),
           "RESULT_NO_LONGER_APPLIES": ("RETRY", "REJECT")}


def _never() -> str | None:
    """A proof of a boundary is never cut short: a stopped one would look like a boundary that did not hold."""
    return None


class CheckSandbox(Protocol):
    @property
    def toolchain(self) -> Toolchain: ...
    def __enter__(self) -> Any: ...
    def __exit__(self, *_: object) -> None: ...
    def prepare_tree(self, tree: Path) -> None: ...
    def run(self, argv: Sequence[str], tree: Path, *, limits: Limits, timeout: float) -> SandboxResult: ...
    def verify(self, secrets: Sequence[Path]) -> None: ...


class _BudgetSpent(Exception):
    pass


class _Rejected(Exception):
    """The attempt failed; the text tells the worker what to repair. ``change`` is what it had proposed."""

    def __init__(self, problem: str, change: str | None = None) -> None:
        super().__init__(problem)
        self.problem, self.change = problem, change


def refuse_held_keys(before: Shelf, changed: Sequence[str]) -> None:
    """A change of a file that held a credential shows it in its removed lines, and those go to the reviewer and back to the
    worker. So such a change is made by a person, not here."""
    held = [path for path in changed if (old := before.content(path)) and secret_shaped([old])]
    if held:
        raise _Rejected("These files already hold text shaped like a credential, so neither they nor a change of them is sent to an "
                        f"agent: {', '.join(held[:20])}. Take the credential out of the repository yourself, make it invalid where it "
                        "was issued, and start a new plan from that commit; or leave these files out of the task.")


def held_in_change(repository: Repository, trees: Sequence[str], change: str) -> list[str]:
    """The files that a saved change names and that hold a credential in one of the trees. Its lines alone do not show it: those of a
    private key are nothing special without the line above them."""
    shelves = [Shelf(repository, tree) for tree in dict.fromkeys(trees)]
    return sorted({path for shelf in shelves for path in shelf.listed() if f"a/{path}" in change
                   and (old := shelf.content(path)) and secret_shaped([old])})


def chosen_skills(plan: Plan, settings: Settings) -> list[dict[str, str]]:
    """The texts the plan names, each still enabled for its project with exactly this digest."""
    if not plan.skills:
        return []
    store = SkillStore(Path(settings.extensions_dir).resolve())
    try:
        return [{"name": item.name, "text": store.text_for(item.name, item.sha256, item.project_id)}
                for item in plan.skills]
    except ExtensionError as exc:
        raise FactoryError(exc.code) from None


class Factory:
    def __init__(self, directory: Path, settings: Settings, *, agent: AgentCall | None = None,
                 sandbox: Callable[[Plan, Path], CheckSandbox] | None = None, projects: Projects | None = None) -> None:
        self.journal, self.settings = Journal(directory), settings
        self.gate = ProjectGate(self.journal, settings, projects)
        self._agent, self._sandbox_for = agent, sandbox or self._system_sandbox
        self._work = directory.parent.parent / "factory-work" / directory.name  # apart from the run's records

    def _system_sandbox(self, plan: Plan, work: Path) -> CheckSandbox:
        toolchain = prepare(plan.python, work.parent.parent / "factory-toolchains", project=project_folders(Path(plan.repository)))
        return Sandbox(f"pados.factory.{self.journal.directory.name}", toolchain, work / "scratch")

    # -- lifecycle -----------------------------------------------------------------------------------------------
    def start(self, plan: Plan, *, approved_digest: str, approved_by: str, project_id: str | None = None,
              started_from: str | None = None) -> None:
        if approved_digest != plan.digest:
            raise FactoryError("PLAN_NOT_APPROVED")
        projects = self.gate.first(plan, project_id)
        chosen_skills(plan, self.settings)
        self.journal.create(plan, {"digest": approved_digest, "by": approved_by, "programs": programs(project_folders(Path(plan.repository)))}, projects,
                            started_from)

    @contextmanager
    def _active(self) -> Iterator[Plan]:
        """One process at a time, with the plan as approved."""
        try:
            with store_lock(self.journal.lock, timeout=1.0):
                plan = self.journal.plan()
                control.refuse_discarded(self.journal.directory)
                approved = self.journal.state()["approval"].get("programs")
                if approved is not None and approved != programs(project_folders(Path(plan.repository))):
                    raise FactoryError("PROGRAM_NOT_THE_APPROVED_ONE")
                yield plan
        except StoreLockTimeout:
            raise FactoryError("RUN_ALREADY_ACTIVE") from None

    @contextmanager
    def _checking(self, plan: Plan, repository: Repository) -> Iterator[CheckSandbox]:
        """A sandbox whose boundary was just tested against this run's real repository and records."""
        with self._sandbox_for(plan, self._work) as sandbox:
            targets = [repository.git_dir / "HEAD", repository.git_dir / "config", self.journal.directory / "state.json",
                       Path.home() / ".gitconfig"]
            with watching(_never):
                sandbox.verify([item for item in targets if item.is_file()])
            self.journal.event("SANDBOX_VERIFIED")
            yield sandbox

    def advance(self, *, also: StopCheck | None = None, wished: bool = False) -> dict[str, Any]:
        """Work until every task is finished, waits for a person, or a person asks the run to stop. ``also`` is another
        reason to stop, such as the server that started this process going down. ``wished``: a person asked for this work
        on the page, so a stop asked before this process was ready counts too."""
        with self._active() as plan, watching(control.stop_check(self.journal.directory, also=also, earlier=wished)):
            try:
                return self._work_on(plan)
            except StepStopped as exc:
                self.journal.event("RUN_STOPPED", detail=exc.code)
                return {**self.summary(), "stopped_by": exc.code}
            except FactoryError as exc:
                if exc.code in HELD and self.journal.events()[-1]["detail"] != exc.code:  # said once, however often it is tried
                    self.journal.event("PROJECT_HELD", detail=exc.code)
                raise

    def _work_on(self, plan: Plan) -> dict[str, Any]:
        self.gate.level(plan)
        chosen_skills(plan, self.settings)
        repository = self._repository(plan)
        self._recover(plan)
        if self._next(plan) is None:
            return self.summary()
        raise_if_stopped()
        self._inspect_agents(plan)
        with self._checking(plan, repository) as sandbox:
            try:
                while (task := self._next(plan)) is not None:
                    self._attempt(plan, task, repository, sandbox)
            except _BudgetSpent:
                self.journal.event("AGENT_BUDGET_SPENT")
        return self.summary()

    def _inspect_agents(self, plan: Plan) -> None:
        if self._agent is None:
            project = project_folders(Path(plan.repository))
            with watching(_never):
                agents.inspect_codex(project)
            self.journal.event("AGENTS_HAVE_NO_TOOLS", detail=f"{agents.installed('CODEX', project)}; {agents.installed('CLAUDE_CODE', project)}")

    def _repository(self, plan: Plan) -> Repository:
        """The repository, with the run's branch where the state says it is."""
        repository = Repository.open(Path(plan.repository), self.journal.directory.name, self.journal.directory)
        state = self.journal.state()
        if state["branch"] is None:
            repository.tree_of(plan.base)
            state = self.journal.save({**state, "branch": repository.branch})
        self._follow(repository, state["checkpoint"])
        return repository

    def _follow(self, repository: Repository, checkpoint: str) -> None:
        """Bring the branch up to the checkpoint. A branch somebody else moved is left alone and reported."""
        now = repository.ref(repository.branch)
        if now == checkpoint:
            return
        earlier = {self.journal.plan().base, *(str(item["commit"]) for item in self.journal.state()["tasks"].values()
                                               if item.get("commit"))}
        if now is not None and now not in earlier:
            raise FactoryError("RUN_BRANCH_MOVED")
        repository.point(repository.branch, checkpoint, expected=now)

    def _recover(self, plan: Plan) -> None:
        """An attempt that was interrupted counts, so that a crash can never cause endless attempts."""
        shutil.rmtree(self._work / "exports", ignore_errors=True)
        for task in plan.tasks:
            item = self.journal.state()["tasks"][task.task_id]
            if item["status"] == WORKING:
                self._failed(plan, task, item["attempts"], "The previous attempt was interrupted.", None)

    def _next(self, plan: Plan) -> Task | None:
        tasks = self.journal.state()["tasks"]
        return next((task for task in plan.tasks if tasks[task.task_id]["status"] == PENDING
                     and all(tasks[item]["status"] == DONE for item in task.depends_on)), None)

    # -- one attempt --------------------------------------------------------------------------------------------
    def _attempt(self, plan: Plan, task: Task, repository: Repository, sandbox: CheckSandbox) -> None:
        state = self.journal.state()
        number, checkpoint = state["tasks"][task.task_id]["attempts"] + 1, state["checkpoint"]
        self.journal.save(with_task(state, task.task_id, status=WORKING, attempts=number))
        self.journal.event("ATTEMPT_STARTED", task_id=task.task_id, detail=f"{number} {task.worker}")
        try:
            tree = self._produce(plan, task, repository, sandbox, repository.tree_of(checkpoint), f"{task.task_id}-{number}")
        except _Rejected as exc:
            self._failed(plan, task, number, exc.problem, exc.change)
            return
        except (_BudgetSpent, StepStopped):  # neither says anything about the change
            self.journal.save(with_task(self.journal.state(), task.task_id, status=PENDING, attempts=number - 1))
            raise
        except FactoryError as exc:
            if exc.code in {*HELD, "RUN_DISCARDED"}:  # nothing was sent, so the attempt does not count
                self.journal.save(with_task(self.journal.state(), task.task_id, status=PENDING, attempts=number - 1))
            raise
        commit = repository.commit(tree, checkpoint, self._message(task))
        if high_risk(task):
            branch = f"{repository.branch.removesuffix('/main')}/{task.task_id}"
            repository.point(branch, commit, expected=repository.ref(branch))
            self._ask(task, "HIGH_RISK_RESULT", "The change passed its checks and review, but its risk needs a person. "
                      "Accept it?", commit=commit, tree=tree, branch=branch)
        else:
            self._accept(task, repository, commit)

    def _message(self, task: Task) -> str:
        """No text of the plan: a commit on GitHub would notify a named person or close an issue."""
        return (f"{task.task_id}: change by the development factory\n\n"
                f"Worker: {task.worker}. Reviewer: {reviewer_of(task)}. Run: {self.journal.directory.name}.\n")

    def _produce(self, plan: Plan, task: Task, repository: Repository, sandbox: CheckSandbox, base: str, name: str) -> str:
        """The id of a tree that passed its checks and an independent review; ``_Rejected`` otherwise."""
        shelf = Shelf(repository, base, withheld=self._withheld(task))
        edits = self._propose(plan, task, shelf)
        try:
            changes = applied(shelf, edits)
            tree = repository.candidate(base, changes)
        except conversation.EditRefused as exc:
            raise _Rejected(str(exc)) from None
        except FactoryError as exc:
            if exc.code not in ("CHANGE_PATH_UNSAFE", "TREE_PATH_UNSAFE", "GIT_UPDATE_INDEX_FAILED"):
                raise
            raise _Rejected("A path in the change is not allowed (reserved, too long, or differs from another only in case).") from None
        changed, diff = repository.changed(base, tree), repository.diff(base, tree)
        if not changed:
            raise _Rejected("The change has no effect.")
        if stray := outside(changed, task.paths):
            raise _Rejected("Files outside the allowed paths were changed: " + ", ".join(stray[:20]))
        refuse_held_keys(shelf, changed)
        if secret_shaped([content for content in changes.values() if content]):
            raise _Rejected("The change contains text shaped like a credential.")
        if len(diff) > MAX_DIFF_CHARS:
            raise _Rejected("The change is too large to be reviewed completely. Make it smaller.")
        self.journal.event("CANDIDATE", task_id=task.task_id, detail=tree)
        self._check(plan, task, repository, sandbox, tree, name, diff)
        self._review(plan, task, repository, tree, diff, name)
        return tree

    def _withheld(self, task: Task) -> Callable[[str], None]:
        """The person sees which files an agent asked for and did not get."""
        return lambda path: self.journal.event("FILE_WITHHELD", task_id=task.task_id, detail=path)

    def _from_before(self, plan: Plan, task: Task, shelf: Shelf) -> tuple[str | None, str | None]:
        """The problem and the change of the attempt before. The run may be older than the rule that a change of a file with a key is
        not kept, so both are looked at again before they are sent."""
        item = self.journal.state()["tasks"][task.task_id]
        problem, previous = item["problem"], item.get("previous")
        if previous:
            held = held_in_change(shelf.repository, (shelf.tree, shelf.repository.tree_of(plan.base)), previous)
            if held or secret_shaped([previous.encode("utf-8", "replace")]):
                self.journal.event("PREVIOUS_CHANGE_WITHHELD", task_id=task.task_id,
                                   detail="holds text shaped like a credential" + (f": {', '.join(held)}" if held else ""))
                previous = NOT_SENT_AGAIN
                if problem and not problem.startswith(PERSON_ASKED):  # its writer saw the change, and may quote it
                    problem = NOT_SENT_AGAIN
        if problem and secret_shaped([problem.encode("utf-8", "replace")]):
            self.journal.event("PROBLEM_WITHHELD", task_id=task.task_id, detail="holds text shaped like a credential")
            problem = NOT_SENT_AGAIN
        return problem, previous

    def _propose(self, plan: Plan, task: Task, shelf: Shelf) -> tuple[conversation.Edit, ...]:
        tasks = self.journal.state()["tasks"]
        finished = [{"task_id": other.task_id, "objective": other.objective.splitlines()[0][:200]}
                    for other in plan.tasks if tasks[other.task_id]["status"] == DONE]
        problem, previous = self._from_before(plan, task, shelf)
        shelf.show([path for path in shelf.listing() if not outside([path], task.paths)][:40])
        for left in reversed(range(MAX_ROUNDS)):
            prompt = work_prompt(plan, task, shelf, finished=finished, problem=problem, previous=previous, last_round=left == 0,
                                 skills=chosen_skills(plan, self.settings))
            done = self._call(plan, task.worker, prompt)
            if not done.ok:
                raise _Rejected(f"The worker did not finish: {done.failure}.")
            work = parse(Work, done.answer)
            if work is None:
                raise _Rejected("The worker's answer was not the requested JSON.")
            if work.edits:
                return work.edits
            if work.cannot or not (work.read or work.search):
                raise _Rejected("The worker changed nothing. It said: " + hide_keys(work.cannot or "nothing")[:1500])
            shelf.supply(work.read, work.search)
        raise _Rejected("The worker kept asking for files and proposed nothing.")

    @contextmanager
    def _exported(self, repository: Repository, tree: str, prepare_tree: Callable[[Path], None]) -> Iterator[Export]:
        """A clean directory with exactly ``tree``, removed afterwards."""
        directory = self._work / "exports" / uuid4().hex[:12] / "tree"
        try:
            prepare_tree(directory)
            try:
                export = repository.export(tree, directory)
            except FactoryError as exc:
                if exc.code != "EXPORT_NOT_WRITTEN":
                    raise
                raise _Rejected("The change has a path that cannot be written on this system.") from None
            yield export
        finally:
            shutil.rmtree(directory.parent, ignore_errors=True)  # does not follow links or junctions

    def _check(self, plan: Plan, task: Task, repository: Repository, sandbox: CheckSandbox, tree: str, name: str,
               diff: str | None) -> None:
        """Every check starts from its own export, so one check cannot prepare the ground for another."""
        for position, check in enumerate(task.checks):
            argv, timeout = plan.argv(check, python=sandbox.toolchain.python)
            with self._exported(repository, tree, sandbox.prepare_tree) as export:
                done = sandbox.run(argv, export.directory, limits=Limits(memory_bytes=plan.check_memory_mib * 1024**2),
                                   timeout=timeout)
                raise_if_stopped()
                unchanged = repository.unchanged(tree, export.directory)
            output = hide_keys(without_places(done.output.decode("utf-8", "replace"), {self._work.parent.parent: "<pados>", Path.home(): "<home>"}))
            self.journal.evidence(f"{name}-check-{position}", {
                "check": check, "argv": argv, "tree": tree, "export_sha256": export.manifest, "exit_code": done.exit_code,
                "sources_unchanged": unchanged, "stopped": done.stopped, "processes_ended": done.processes_ended, "output": output[-20_000:]})
            passed = done.exit_code == 0 and unchanged
            self.journal.event("CHECK_PASSED" if passed else "CHECK_FAILED", task_id=task.task_id, detail=f"{check} {tree}")
            if done.exit_code == 0 and not unchanged:
                raise _Rejected(f"The check '{check}' changed the files it was meant to test, so its result says nothing.", diff)
            if not passed:
                raise _Rejected(f"The check '{check}' failed ({done.stopped or f'exit code {done.exit_code}'}):\n{output[-6000:]}", diff)

    def _review(self, plan: Plan, task: Task, repository: Repository, tree: str, diff: str, name: str) -> None:
        def plain(directory: Path) -> None:
            directory.mkdir(parents=True)

        reviewer = reviewer_of(task)
        with self._exported(repository, tree, plain) as export:
            shelf, review, failure = Shelf(repository, tree, export, self._withheld(task)), None, None
            for left in reversed(range(MAX_ROUNDS)):
                answer = self._call(plan, reviewer, review_prompt(task, shelf, diff, last_round=left == 0))
                review, failure = parse(Review, answer.answer) if answer.ok else None, answer.failure
                if review is None or review.verdict or not (review.read or review.search):
                    break
                shelf.supply(review.read, review.search)
        usable = review is not None and review.usable
        self.journal.evidence(f"{name}-review", {"reviewer": reviewer, "tree": tree, "export_sha256": export.manifest,
                                                 "failure": failure, "review": review.model_dump(mode="json") if review else None})
        if review is None or not usable:
            self.journal.event("REVIEW_UNUSABLE", task_id=task.task_id, detail=failure or "")
            raise _Rejected(f"The independent review by {reviewer} gave no usable verdict ({failure or 'invalid answer'}).", diff)
        self.journal.event(f"REVIEW_{review.verdict}", task_id=task.task_id, detail=f"{reviewer} {tree}")
        if review.blocking:
            raise _Rejected("The independent review requires changes:\n" + "\n".join(
                f"- {item.file}: {item.problem}" for item in review.blocking), diff)

    def _call(self, plan: Plan, agent: Agent, prompt: str) -> agents.AgentResult:
        """The only way to a worker or a reviewer. The project is read last, right before the prompt leaves."""
        if self.journal.state()["agent_calls"] >= plan.max_agent_calls:
            raise _BudgetSpent
        raise_if_stopped()
        self.gate.level(plan)
        control.refuse_discarded(self.journal.directory)  # a person may have discarded it while the project was read
        state = self.journal.state()
        self.journal.save({**state, "agent_calls": state["agent_calls"] + 1})
        ask = self._agent or partial(agents.call, project=project_folders(Path(plan.repository)))
        done = ask(agent, prompt, timeout=plan.agent_timeout_seconds)
        raise_if_stopped()  # an answer that was cut off is no answer
        return done

    # -- outcomes ----------------------------------------------------------------------------------------------
    def _accept(self, task: Task, repository: Repository, commit: str, **state_change: Any) -> None:
        """One save makes the result, and a decision that led to it, final. The branch follows."""
        state = {**self.journal.state(), **state_change, "checkpoint": commit}
        self.journal.save(with_task(state, task.task_id, status=DONE, commit=commit, problem=None, previous=None))
        self.journal.event("TASK_DONE", task_id=task.task_id, detail=commit)
        self._follow(repository, commit)

    def _failed(self, plan: Plan, task: Task, number: int, problem: str, change: str | None) -> None:
        state = with_task(self.journal.state(), task.task_id, status=PENDING, problem=problem, previous=change)
        used = number - state["tasks"][task.task_id].get("attempts_before_retry", 0)
        self.journal.event("ATTEMPT_FAILED", task_id=task.task_id, detail=problem.splitlines()[0])
        if used > plan.max_repairs:
            self._ask(task, "ATTEMPTS_EXHAUSTED", f"{used} attempts failed. The last problem: {problem[:1500]}", state=state)
        else:
            self.journal.save(state)

    def _ask(self, task: Task, kind: str, question: str, *, state: dict[str, Any] | None = None, **detail: str) -> None:
        request = {"decision_id": uuid4().hex[:12], "task_id": task.task_id, "kind": kind, "question": question,
                   "options": list(OPTIONS[kind]), "answer": None, **detail}
        state = with_task(state or self.journal.state(), task.task_id, status=WAITING)
        self.journal.save({**state, "decisions": [*state["decisions"], request]})
        self.journal.event("DECISION_REQUESTED", task_id=task.task_id, detail=f"{request['decision_id']} {kind}")

    def decide(self, decision_id: str, answer: str, *, decided_by: str, reason: str) -> dict[str, Any]:
        """Record a person's answer together with its effect. Only the operator command calls this, after a typed
        confirmation. If it is interrupted, also by a stop or a discard on the page, the request is still open."""
        with self._active() as plan, watching(control.stop_check(self.journal.directory)):
            try:
                return self._decided(plan, decision_id, answer, decided_by, reason)
            except StepStopped as exc:
                control.refuse_discarded(self.journal.directory)
                raise FactoryError(exc.code) from None

    def _decided(self, plan: Plan, decision_id: str, answer: str, decided_by: str, reason: str) -> dict[str, Any]:
        state = self.journal.state()
        request = next((item for item in state["decisions"] if item["decision_id"] == decision_id), None)
        if request is None or request["answer"] is not None:
            raise FactoryError("DECISION_NOT_OPEN")
        if answer not in request["options"]:
            raise FactoryError("DECISION_OPTION_INVALID")
        task = next(item for item in plan.tasks if item.task_id == request["task_id"])
        answered = {**request, "answer": answer, "decided_by": decided_by, "reason": reason[:1000]}
        state = {**state, "decisions": [answered if item is request else item for item in state["decisions"]]}
        item = state["tasks"][task.task_id]
        if answer == "ACCEPT":
            self._take(plan, task, state, str(request["commit"]), str(request["tree"]))
        elif answer == "RETRY":
            note = f"{PERSON_ASKED}{reason}" if reason else item["problem"]
            self.journal.save(with_task(state, task.task_id, status=PENDING, attempts_before_retry=item["attempts"], problem=note))
        else:
            self.journal.save(with_task(state, task.task_id, status=REJECTED))
        self.journal.event("DECISION_RECORDED", task_id=task.task_id, detail=f"{decision_id} {answer} {decided_by}")
        return self.summary()

    def _take(self, plan: Plan, task: Task, state: dict[str, Any], commit: str, reviewed: str) -> None:
        """Put an accepted change on the newest checkpoint. If that gives a tree nobody has seen, it must pass its checks
        and an independent review like any other candidate."""
        repository = self._repository(plan)
        if repository.tree_of(commit) != reviewed:
            raise FactoryError("COMMIT_NOT_THE_CANDIDATE")
        problem, tree = None, repository.merged(state["checkpoint"], commit)
        if tree is None:
            problem = "The accepted change conflicts with later work. Do it again?"
        elif tree != reviewed:
            try:
                with self._checking(plan, repository) as sandbox:
                    self._check(plan, task, repository, sandbox, tree, f"{task.task_id}-accepted", None)
                self._inspect_agents(plan)
                newest = repository.tree_of(state["checkpoint"])
                refuse_held_keys(Shelf(repository, newest), repository.changed(newest, tree))
                diff = repository.diff(newest, tree)
                self._review(plan, task, repository, tree, diff, f"{task.task_id}-accepted")
            except _Rejected as exc:
                problem = f"The accepted change does not hold on the newer branch: {exc.problem[:1000]}\nDo it again?"
            except _BudgetSpent:
                raise FactoryError("AGENT_BUDGET_SPENT") from None
            now = self.journal.state()
            state = {**state, "agent_calls": now["agent_calls"], "projects": now.get("projects", {})}
        if problem or tree is None:
            self._ask(task, "RESULT_NO_LONGER_APPLIES", str(problem), state=state)
            return
        raise_if_stopped()
        control.refuse_discarded(self.journal.directory)
        self._accept(task, repository, repository.commit(tree, state["checkpoint"], self._message(task)),
                     decisions=state["decisions"])

    def summary(self) -> dict[str, Any]:
        """Where the run stands. FINISHED means ready for a person to review the branch, not accepted by one."""
        state = self.journal.state()
        statuses = {name: item["status"] for name, item in state["tasks"].items()}
        pending = [item for item in state["decisions"] if item["answer"] is None]
        finished = all(status == DONE for status in statuses.values())
        discarded = control.read(self.journal.directory).wanted == control.DISCARDED
        origin = {"started_from": FROM_ISSUE} if state.get("started_from") == ISSUE else {}
        return {"run_id": self.journal.directory.name, **origin, "status": "DISCARDED" if discarded else "FINISHED_FOR_HUMAN_REVIEW" if finished
                else "WAITING_FOR_DECISION" if pending else "STOPPED", "tasks": statuses, "decisions": pending,
                "agent_calls": state["agent_calls"], "branch": state["branch"], "merged": False}  # there is no merge or push
