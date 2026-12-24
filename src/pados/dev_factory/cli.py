# SPDX-License-Identifier: AGPL-3.0-only
"""``pados factory``: draft, issue, show, start, approve, run, status, decide, pr.

``start``, ``approve``, ``decide`` and ``pr`` are a person's decisions: they need a real terminal and a typed confirmation, so neither a
script nor an agent with piped input can give them. ``run`` needs neither and may be left alone overnight.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

import typer

from pados.config import get_settings
from pados.connectivity.storage import atomic_write_json
from pados.dev_factory.draft import draft_plan, ollama_chat
from pados.dev_factory.draft_store import ASKED, STARTED, DraftStore, drafts_beside
from pados.dev_factory.github_issue import draft_from_issue
from pados.dev_factory.journal import FROM_ISSUE, ISSUE
from pados.dev_factory.plan import Check, FactoryError, Plan, load_plan
from pados.dev_factory.process import programs
from pados.dev_factory.pull_request import Offer, publish
from pados.dev_factory.runner import Factory, chosen_skills
from pados.dev_factory.shown import escaped, hide_keys
from pados.dev_factory.tree import Repository, project_folders
from pados.identity.person import NotConfirmed, confirmed
from pados.install.home import resolve_home
from pados.operability.say import say

factory_app = typer.Typer(no_args_is_help=True, help="Unattended development runs over one approved plan.")
PlanArgument = Annotated[Path, typer.Argument(help="The plan (JSON).")]
RunArgument = Annotated[str, typer.Argument(help="The run id.")]
_RUN_ID = re.compile(r"^[0-9]{8}-[0-9a-f]{8}$")


def _runs() -> Path:
    return resolve_home(os.environ) / "factory"


def _factory(run_id: str) -> Factory:
    if not _RUN_ID.fullmatch(run_id) or not (_runs() / run_id).is_dir():
        raise FactoryError("RUN_NOT_FOUND")
    return Factory(_runs() / run_id, get_settings())


def _show(document: Any) -> None:
    """Print JSON. Characters that would steer the terminal, reorder the text or stay unseen are escaped."""
    text = json.dumps(document, indent=2, ensure_ascii=False)
    say(escaped(text))


def readable(document: Any) -> Any:
    """What the page would show of it: text that an agent wrote can hold a key. A plan before its approval is not changed."""
    if isinstance(document, str):
        return hide_keys(document)
    if isinstance(document, dict):
        return {key: readable(item) for key, item in document.items()}
    return [readable(item) for item in document] if isinstance(document, list | tuple) else document


def _say_origin(started_from: object) -> None:
    """The last words before a person types: whether the plan began as the text of a stranger."""
    if started_from == ISSUE:
        say(FROM_ISSUE)


def _refuse(exc: Exception) -> typer.Exit:
    typer.echo(f"REFUSED {getattr(exc, 'code', type(exc).__name__)}", err=True)
    return typer.Exit(1)


def describe(plan: Plan) -> dict[str, Any]:
    return {"digest": plan.digest, "goal": plan.goal, "repository": plan.repository, "base": plan.base,
            "classification": plan.classification.value,
            "sent_to": "OpenAI (Codex) and Anthropic (Claude Code) may ask for any file of the repository at this commit",
            "runs_on_this_computer": "the checks run code the agents wrote, in a sandbox without network or your files",
            "python": f"{plan.python} (never started outside the sandbox; copied or mounted read-only)",
            "programs": programs(project_folders(Path(plan.repository))),
            "checks": {check.name: {"command": plan.argv(check.name)[0], "timeout_seconds": check.timeout_seconds} for check in plan.checks},
            "tasks": [{"task_id": task.task_id, "objective": task.objective, "depends_on": list(task.depends_on),
                       "may_change": list(task.paths), "risk": task.risk.value, "worker": task.worker,
                       "checks": list(task.checks)} for task in plan.tasks],
            "max_attempts_per_task": plan.max_repairs + 1, "max_agent_calls": plan.max_agent_calls,
            "agent_timeout_seconds": plan.agent_timeout_seconds, "check_memory_mib": plan.check_memory_mib}


@factory_app.command("draft")
def factory_draft(
    goal: Annotated[str, typer.Option("--goal", help="What should be done.")],
    repository: Annotated[Path, typer.Option("--repository", help="The Git repository.")],
    classification: Annotated[str, typer.Option("--classification", help="PUBLIC, INTERNAL or CONFIDENTIAL.")],
    check: Annotated[list[str], typer.Option("--check", help='A check as JSON, e.g. ["{python}","-m","pytest","-q"].')],
    out: Annotated[Path, typer.Option("--out", help="Where the draft is written.")],
    python: Annotated[str, typer.Option("--python", help="The interpreter for {python}.")] = sys.executable,
    model: Annotated[str, typer.Option("--model", help="A model of the local Ollama.")] = "qwen3:8b",
    endpoint: Annotated[str, typer.Option("--endpoint", help="Loopback Ollama endpoint.")] = "http://127.0.0.1:11434",
) -> None:
    """Let a local model propose the tasks. Read and edit the draft before you start it."""
    try:
        root = repository.resolve()
        with tempfile.TemporaryDirectory() as records:
            found = Repository.open(root, "draft", Path(records))
            base = found.commit_of("HEAD", root)
            files = [item.path for item in found.entries(found.tree_of(base))]
        checks = [Check(name=f"check-{index}", argv=tuple(json.loads(item))) for index, item in enumerate(check, 1)]
        plan = draft_plan(goal, repository=str(root), base=base, classification=classification, files=files,
                          checks=checks, python=python, chat=ollama_chat(endpoint, model))
        atomic_write_json(out, plan.model_dump(mode="json", by_alias=True))
        _show({"draft": str(out), **describe(plan)})
    except (FactoryError, ValueError) as exc:
        raise _refuse(exc) from None


@factory_app.command("issue")
def factory_issue(
    issue: Annotated[str, typer.Argument(help="The issue's number, or its address on github.com.")],
    project: Annotated[str | None, typer.Option("--project", help="The project id. Without it: the project of the current folder.")] = None,
    task: Annotated[str, typer.Option("--task", help="In your own words, what should be changed.")] = "",
    comments: Annotated[bool, typer.Option("--comments", help="Quote the comments too.")] = False,
) -> None:
    """Quote one GitHub issue of the project in a new plan draft. Nothing runs, and nothing is written on GitHub."""
    try:
        made = draft_from_issue(issue, settings=get_settings(), store=DraftStore(drafts_beside(_runs())), project_id=project,
                                here=Path.cwd(), comments=comments, task=task)
    except FactoryError as exc:
        raise _refuse(exc) from None
    say(escaped(made.quoted.goal) + "\n")
    _show({"draft": made.draft.draft_id, "project": made.draft.project_id, "source": made.quoted.source,
           "issue_state": made.state, "repository_is": made.visibility, "classification": made.draft.plan["classification"], "comments": made.comments,
           "invisible_characters_removed": made.quoted.characters_removed, "characters_left_out": made.quoted.characters_cut,
           "holds_an_html_comment": made.quoted.html_comment, "a_run_would_be_refused_now": made.refusal,
           "trust": "Somebody else wrote the quoted lines. If you approve the plan, Codex and Claude Code read them.",
           "next": "Open the draft on the Development factory page, say what should be changed and in which files, and ask for approval."})


@factory_app.command("show")
def factory_show(plan: PlanArgument) -> None:
    """Everything the plan would allow. Changes nothing."""
    try:
        loaded = load_plan(plan)
        _show({**describe(loaded), "skills": chosen_skills(loaded, get_settings())})
    except (FactoryError, NotConfirmed) as exc:
        raise _refuse(exc) from None


def _approved(loaded: Plan, project_id: str | None = None, started_from: str | None = None) -> tuple[str, Callable[[], None]]:
    """Show the whole plan and take a person's approval of its digest. Returns the new run's id and what creates it."""
    _show({**({"started_from": FROM_ISSUE} if started_from == ISSUE else {}), **describe(loaded), "skills": chosen_skills(loaded, get_settings())})
    _say_origin(started_from)  # again below the plan, which can be longer than the screen
    word = loaded.digest[:8]
    person = confirmed(f"Type {word} to approve this plan: ", word)
    run_id = f"{datetime.now(UTC):%Y%m%d}-{uuid4().hex[:8]}"

    def create() -> None:
        Factory(_runs() / run_id, get_settings()).start(loaded, approved_digest=loaded.digest, approved_by=person,
                                                      project_id=project_id, started_from=started_from)

    return run_id, create


@factory_app.command("start")
def factory_start(plan: PlanArgument) -> None:
    """Approve the plan at this terminal and create the run. Continue with 'factory run'."""
    try:
        run_id, create = _approved(load_plan(plan))
        create()
        _show({"run_id": run_id, "next": f"pados factory run {run_id}"})
    except (FactoryError, NotConfirmed) as exc:
        raise _refuse(exc) from None


@factory_app.command("approve")
def factory_approve(draft_id: Annotated[str, typer.Argument(help="The draft's id, from the page.")]) -> None:
    """Approve a plan that was written in the Control Center. It creates the run; the page can then start it."""
    try:
        store = DraftStore(drafts_beside(_runs()))
        seen = store.read(draft_id)
        if seen.status != ASKED:
            raise FactoryError("DRAFT_ALREADY_STARTED" if seen.status == STARTED else "DRAFT_NOT_SUBMITTED")
        run_id, create = _approved(seen.parsed(), seen.project_id, seen.written_by)
        store.started(seen, run_id, create)
        _show({"run_id": run_id, "next": f"Press start on the factory page, or type: pados factory run {run_id}"})
    except (FactoryError, NotConfirmed) as exc:
        raise _refuse(exc) from None


@factory_app.command("run")
def factory_run(run_id: RunArgument) -> None:
    """Work until everything is finished or waits for you. Safe to stop and start again."""
    try:
        _show(readable(_factory(run_id).advance()))
    except (FactoryError, NotConfirmed) as exc:
        raise _refuse(exc) from None


@factory_app.command("status")
def factory_status(run_id: Annotated[str | None, typer.Argument(help="One run; without it, all runs.")] = None) -> None:
    """Task states and open Decision Requests."""
    try:
        found = [run_id] if run_id else sorted(item.name for item in _runs().glob("*") if _RUN_ID.fullmatch(item.name))
        _show(readable([_factory(item).summary() for item in found]))
    except (FactoryError, NotConfirmed) as exc:
        raise _refuse(exc) from None


@factory_app.command("pr")
def factory_pr(run_id: RunArgument) -> None:
    """Send a finished run to GitHub as a DRAFT pull request, after you confirmed it at this terminal."""
    def confirm(offer: Offer) -> str:
        _show(offer.shown())
        _say_origin(run.journal.state().get("started_from"))
        word = f"{offer.repository} {offer.commit[:8]}"
        return confirmed(f"Type '{word}' to push this branch and open the draft: ", word)

    try:
        run = _factory(run_id)
        _show({**publish(run.journal, run.gate, confirm), "next": "Read the draft on GitHub. PADOS never merges it."})
    except (FactoryError, NotConfirmed) as exc:
        raise _refuse(exc) from None


@factory_app.command("decide")
def factory_decide(
    run_id: RunArgument, decision_id: Annotated[str, typer.Argument(help="From 'factory status'.")],
    answer: Annotated[str, typer.Argument(help="One of the request's options.")],
    reason: Annotated[str, typer.Option("--reason", help="Why; a retry passes it to the worker.")] = "",
) -> None:
    """Answer one Decision Request at this terminal."""
    try:
        factory = _factory(run_id)
        request = next((item for item in factory.summary()["decisions"] if item["decision_id"] == decision_id), None)
        if request is None:
            raise FactoryError("DECISION_NOT_OPEN")
        _show(readable(request))
        _say_origin(factory.journal.state().get("started_from"))
        word = f"{answer} {decision_id[:4]}"
        person = confirmed(f"Type '{word}' to record this decision: ", word)
        _show(readable(factory.decide(decision_id, answer, decided_by=person, reason=reason)))
    except (FactoryError, NotConfirmed) as exc:
        raise _refuse(exc) from None
