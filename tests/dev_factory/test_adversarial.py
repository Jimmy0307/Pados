# SPDX-License-Identifier: AGPL-3.0-only
"""Regressions for the findings of both independent security reviews (first: 2 critical, 5 high, 1 medium).

Each test reproduces the reported attack or crash and states the promise it broke.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest
from factory_support import Agents, NoBoundary, edit, factory, git, make_repository, plan, task

from pados.dev_factory import agents as agent_module
from pados.dev_factory.agents import _claude_answer, _codex_answer, offered_tools
from pados.dev_factory.cli import describe
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.process import bounded, trusted_program
from pados.dev_factory.runner import Factory
from pados.dev_factory.tree import Repository

TOKEN = "ghp_" + "a1B2" * 9


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    return make_repository(tmp_path / "repo")


def _script(path: Path, canary: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\necho ran >> "{canary.as_posix()}"\n', encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return path.as_posix()


# CRITICAL 1: hooks (also of the user's own repository) ran during the factory's Git calls.
def test_critical_1_no_hook_ever_runs(tmp_path: Path, repository: Path) -> None:
    canary = tmp_path / "canary"
    for hook in ("post-index-change", "reference-transaction", "pre-commit", "post-commit", "commit-msg"):
        _script(repository / ".git" / "hooks" / hook, canary)
        _script(repository / ".husky" / "_" / hook, canary)
    git(repository, "branch", "probe")
    assert canary.exists()  # the hooks do work here
    canary.unlink()
    git(repository, "config", "core.hooksPath", ".husky/_")
    canary.unlink(missing_ok=True)
    before = plan(repository, task("one", ".husky/", worker="CODEX"))
    canary.unlink(missing_ok=True)
    answer = {"edits": [{"path": ".husky/_/post-index-change", "content": f'#!/bin/sh\necho x > "{canary.as_posix()}"\n'},
                        {"path": ".husky/_/.gitignore", "content": "*\n"}]}
    result = factory(tmp_path, before, Agents([answer])).advance()
    assert result["tasks"] == {"one": "DONE"} and not canary.exists()
    assert ".husky/_/post-index-change" in git(repository, "ls-tree", "-r", "--name-only", result["branch"])  # and it is not hidden


# CRITICAL 2: a nested repository's configuration was executed.
@pytest.mark.parametrize("path", ["pkg/sub/.git/config", "pkg/sub/.git", "pkg/.GIT/config", "pkg/git~1/config"])
def test_critical_2_no_nested_repository_can_be_created(tmp_path: Path, repository: Path, path: str) -> None:
    result = factory(tmp_path, plan(repository, task("one", "pkg/")), Agents([edit(path, "[core]\n\tfsmonitor = calc\n")])).advance()
    assert "not allowed" in result["decisions"][0]["question"]
    assert git(repository, "rev-parse", result["branch"]) == git(repository, "rev-parse", "main")


def test_critical_2_commands_in_git_configuration_are_not_run(tmp_path: Path, repository: Path) -> None:
    canary = tmp_path / "canary"
    command = _script(tmp_path / "command.sh", canary)
    approved = plan(repository, task("one", ".gitattributes"), task("two", "a.py"))
    for key in ("core.fsmonitor", "diff.external", "diff.evil.textconv", "diff.evil.command", "filter.evil.clean", "filter.evil.smudge",
                "merge.evil.driver", "core.pager", "core.editor"):
        git(repository, "config", key, command)
    agents = Agents([edit(".gitattributes", "* diff=evil filter=evil merge=evil\n"), edit("a.py", "A = 5\n")])
    result = factory(tmp_path, approved, agents).advance()
    assert result["status"] == "FINISHED_FOR_HUMAN_REVIEW" and not canary.exists()
    assert "+A = 5" in agents.prompts("complete_diff")[1]


# HIGH 3: files hidden by .gitignore made checks pass although the commit did not contain them.
def test_high_3_a_check_sees_exactly_what_is_committed(tmp_path: Path, repository: Path) -> None:
    check = [{"name": "compiles", "argv": ["{python}", "-c", "import a"]}]
    answer = {"edits": [{"path": "pkg/.gitignore", "content": ".gitignore\nhidden.py\n"}, {"path": "pkg/hidden.py", "content": "X = 1\n"},
                        {"path": "a.py", "content": "import pkg.hidden\n"}]}
    result = factory(tmp_path, plan(repository, task("one", "a.py", paths=["a.py", "pkg/"]), checks=check), Agents([answer])).advance()
    assert result["tasks"] == {"one": "DONE"}
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "--quiet", "--branch", result["branch"], str(repository), str(clone))
    assert subprocess.run([sys.executable, "-c", "import a"], cwd=clone, check=False).returncode == 0


def test_high_3_nothing_survives_from_one_check_or_attempt_to_the_next(tmp_path: Path, repository: Path) -> None:
    leave = "import pathlib,sys; sys.exit(pathlib.Path('left').exists() or bool(pathlib.Path('left').touch()))"
    checks = [{"name": name, "argv": ["{python}", "-c", leave]} for name in ("compiles", "again")]
    approved = plan(repository, task("one", "a.py", checks=["compiles", "again"]), task("two", "b.py"), checks=checks)
    result = factory(tmp_path, approved, Agents([edit("a.py", "A = 1\n"), edit("b.py", "B = 1\n")])).advance()
    assert result["status"] == "FINISHED_FOR_HUMAN_REVIEW"
    assert not list((tmp_path / "home" / "factory-work" / "r1" / "exports").iterdir())


# HIGH 4: only a link to a nested repository was committed. Links and modules cannot be produced or edited.
def test_high_4_links_and_modules_are_never_followed_or_written(tmp_path: Path, repository: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=repository, input=str(outside).encode(), capture_output=True,
                          check=True).stdout.decode().strip()
    git(repository, "update-index", "--add", "--cacheinfo", f"120000,{blob},link.txt")
    git(repository, "update-index", "--add", "--cacheinfo", f"160000,{git(repository, 'rev-parse', 'HEAD')},module")
    git(repository, "commit", "--quiet", "-m", "links")
    seen = [{"name": "compiles", "argv": ["{python}", "-c", "import os,sys; print(open('link.txt').read()); "
                                          "sys.exit(os.path.islink('link.txt') or os.listdir('module') != [])"]}]
    made = factory(tmp_path, plan(repository, task("one", "a.py"), task("two", "link.txt"), task("three", "module/"), checks=seen),
                   Agents([{"read": ["link.txt"]}, edit("a.py", "A = 1\n"), edit("link.txt", "x"), edit("module/x.py", "X = 1\n")]))
    result = made.advance()
    assert result["tasks"] == {"one": "DONE", "two": "WAITING_DECISION", "three": "WAITING_DECISION"}
    records = "".join(item.read_text("utf-8") for item in (made.journal.directory / "evidence").iterdir())
    assert "private" not in records and "private" not in json.dumps([asked for _, asked in made._agent.calls])  # type: ignore[union-attr]


# HIGH 5: attributes, NUL bytes and "++ " lines hid content from the review, the secret scan and the size limit.
@pytest.mark.parametrize(("content", "problem"), [
    (f"\0{TOKEN}\n", "Binary content"),
    (f"X = '{TOKEN}'\n", "shaped like a credential"),
    (f"++ {TOKEN}\n", "shaped like a credential"),
    ("A = 1\n" * 30_000, "too large to be reviewed"),
], ids=["nul", "token", "header-like", "large"])
@pytest.mark.parametrize("attributes", [None, "* -diff\n", "* binary\n"], ids=["plain", "no-diff", "binary"])
def test_high_5_content_cannot_be_hidden(tmp_path: Path, repository: Path, content: str, problem: str, attributes: str | None) -> None:
    edits = [{"path": "a.py", "content": content}, *([{"path": ".gitattributes", "content": attributes}] if attributes else [])]
    approved = plan(repository, task("one", "a.py", paths=["a.py", ".gitattributes"]))
    result = factory(tmp_path, approved, Agents([{"edits": edits}])).advance()
    assert problem in result["decisions"][0]["question"]
    assert git(repository, "rev-parse", result["branch"]) == git(repository, "rev-parse", "main")


def test_high_5_the_reviewer_sees_the_text_whatever_the_attributes_say(tmp_path: Path, repository: Path) -> None:
    (repository / ".gitattributes").write_text("* binary\n", encoding="utf-8")
    git(repository, "add", "--all")
    git(repository, "commit", "--quiet", "-m", "attributes")
    agents = Agents([edit("a.py", "A = 'visible'\n")])
    factory(tmp_path, plan(repository, task("one", "a.py")), agents).advance()
    assert "+A = 'visible'" in agents.prompts("complete_diff")[0]


# HIGH 6: an interruption while accepting left a task waiting for a decision that no longer existed.
def test_high_6_an_interrupted_accept_can_be_answered_again(tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    made = factory(tmp_path, plan(repository, task("risky", "a.py", risk="HIGH"), task("later", "b.py")),
                   Agents([edit("a.py", "A = 1\n"), edit("b.py", "B = 1\n")]))
    decision = made.advance()["decisions"][0]["decision_id"]

    def interrupted(*_args: object, **_more: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Factory, "_check", interrupted)
        with pytest.raises(KeyboardInterrupt):
            made.decide(decision, "ACCEPT", decided_by="p", reason="")
    assert [item["decision_id"] for item in made.summary()["decisions"]] == [decision]
    assert made.decide(decision, "ACCEPT", decided_by="p", reason="")["status"] == "FINISHED_FOR_HUMAN_REVIEW"


@pytest.mark.parametrize("step", ["point", "commit"])
def test_high_6_a_crash_around_the_checkpoint_loses_nothing(tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch,
                                                           step: str) -> None:
    made = factory(tmp_path, plan(repository, task("one", "a.py"), max_repairs=1), Agents([edit("a.py", "A = 1\n"), edit("a.py", "A = 1\n")]))
    real, calls = getattr(Repository, step), 0

    def crash(self: Repository, *args: Any, **more: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == (2 if step == "point" else 1):  # the first "point" creates the branch
            raise KeyboardInterrupt
        return real(self, *args, **more)

    monkeypatch.setattr(Repository, step, crash)
    with pytest.raises(KeyboardInterrupt):
        made.advance()
    result = made.advance()
    assert result["status"] == "FINISHED_FOR_HUMAN_REVIEW" and git(repository, "show", f"{result['branch']}:a.py") == "A = 1"


# HIGH 7: a surviving grandchild that held a pipe kept the run waiting far beyond the limit.
def test_high_7_a_time_limit_ends_the_whole_tree(tmp_path: Path) -> None:
    code = ("import subprocess,sys,time;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            f"open(r'{tmp_path / 'pid'}','w').write(str(p.pid));time.sleep(60)")
    started = time.monotonic()
    result = bounded([sys.executable, "-c", code], cwd=tmp_path, env=dict(__import__("os").environ), data=b"", timeout=4, logs=tmp_path)
    assert (result.stopped, result.exit_code) == ("TIMEOUT", None) and time.monotonic() - started < 12
    psutil.wait_procs([psutil.Process(pid) for pid in [int((tmp_path / "pid").read_text())] if psutil.pid_exists(pid)], timeout=5)
    assert not psutil.pid_exists(int((tmp_path / "pid").read_text()))


# MEDIUM 8: a crash between creating the worktree and saving the state blocked the run for good.
def test_medium_8_a_crash_while_creating_the_branch_is_recovered(tmp_path: Path, repository: Path) -> None:
    made = factory(tmp_path, plan(repository, task("one", "a.py")), Agents([edit("a.py", "A = 1\n")]))
    git(repository, "branch", "pados-factory/r1/main", "main")  # created, but the state does not know it yet
    assert made.advance()["status"] == "FINISHED_FOR_HUMAN_REVIEW"


# The candidate is fixed before anything runs.
def test_a_check_cannot_change_what_is_committed(tmp_path: Path, repository: Path) -> None:
    adds = "import pathlib; pathlib.Path('new.py').write_text('')"
    checks = [{"name": "compiles", "argv": ["{python}", "-c", adds]}]
    made = factory(tmp_path, plan(repository, task("one", "a.py"), checks=checks), Agents([edit("a.py", "A = 1\n")]))
    result = made.advance()
    assert git(repository, "ls-tree", "--name-only", result["branch"]) == "a.py"
    assert git(repository, "show", f"{result['branch']}:a.py") == "A = 1"
    evidence = [json.loads(item.read_text("utf-8")) for item in sorted((made.journal.directory / "evidence").iterdir())]
    tree = git(repository, "rev-parse", f"{result['branch']}^{{tree}}")
    assert [item["tree"] for item in evidence] == [tree, tree] and evidence[0]["export_sha256"] == evidence[1]["export_sha256"]


@pytest.mark.parametrize("tamper", ["change", "extra", "missing", "hardlink"])
def test_an_export_that_is_not_the_candidate_is_refused(tmp_path: Path, repository: Path, tamper: str) -> None:
    made = Repository.open(repository, "r1", tmp_path)
    tree = made.tree_of("HEAD")
    directory = tmp_path / "export"
    directory.mkdir()
    export = made.export(tree, directory)
    assert made.verified(tree, directory) == export.manifest
    if tamper == "change":
        (directory / "a.py").write_bytes(b"A = 9\n")
    elif tamper == "extra":
        (directory / "b.py").touch()
    elif tamper == "missing":
        (directory / "a.py").unlink()
    else:
        (tmp_path / "other").hardlink_to(directory / "a.py")  # a second name through which it could change later
    with pytest.raises(FactoryError, match="^EXPORT_NOT_THE_CANDIDATE$"):
        made.verified(tree, directory)


def test_names_that_differ_only_in_case_are_refused(tmp_path: Path, repository: Path) -> None:
    answer = {"edits": [{"path": "A.py", "content": "A = 1\n"}]}
    result = factory(tmp_path, plan(repository, task("one", "A.py")), Agents([answer])).advance()
    assert "not allowed" in result["decisions"][0]["question"]


# Agents have no tools, and an answer during which one was used stops the run.
def _lines(*events: dict[str, Any]) -> bytes:
    return "\n".join(json.dumps(item) for item in events).encode()


def test_an_agent_that_used_or_has_a_tool_is_not_believed() -> None:
    speech = {"type": "item.completed", "item": {"type": "agent_message", "text": "{}"}}
    assert _codex_answer(_lines(speech)) == "{}"
    for kind in ("command_execution", "file_change", "mcp_tool_call", "web_search", "something_new"):
        with pytest.raises(PermissionError):
            _codex_answer(_lines({"type": "item.started", "item": {"type": kind}}, speech))
    start, result = {"type": "system", "subtype": "init", "tools": [], "mcp_servers": []}, {"type": "result", "is_error": False, "result": "{}"}
    assert _claude_answer(_lines(start, result)) == "{}"
    with pytest.raises(PermissionError):
        _claude_answer(_lines({**start, "tools": ["Read"]}, result))
    with pytest.raises(PermissionError):
        _claude_answer(_lines(start, {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read"}]}}, result))


def test_a_codex_that_offers_a_shell_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    request = {"input": [{"type": "additional_tools", "tools": [{"type": "namespace", "name": "functions", "tools": [
        {"type": "custom", "name": "exec", "description": "x\n\n### `exec_command`\nRuns a command\n"}]}]}]}
    for form in ("Runs code", "x\n\ndeclare function exec_command(): void", "### exec_command"):  # not the known form
        unknown = {"tools": [{"type": "custom", "name": "exec", "description": form}, {"name": "wait"}]}
        assert offered_tools(unknown) - agent_module._CODEX_HARMLESS
    intro = " ".join(agent_module._CODEX_EXAMPLES)
    assert offered_tools({"tools": [{"name": "exec", "description": f"{intro}\n\n### `wait`\nWaits"}]}) == {"exec", "wait"}
    for real in (f"{intro}\n\n### `exec_command`\nRuns", f"{intro} {intro}\n\n### `wait`", intro.replace("for example", "such as") + "\n\n### `wait`"):
        assert "exec_command" in offered_tools({"tools": [{"name": "exec", "description": real}]})
    mixed = "### `wait`\nWaits\n\nawait tools.read_file({})"
    assert "read_file" in offered_tools({"tools": [{"name": "exec", "description": mixed}]})
    assert offered_tools(request) == {"exec", "exec_command"} and offered_tools(request) - agent_module._CODEX_HARMLESS == {"exec_command"}


def test_agents_get_no_secret_from_the_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    def capture(argv: list[str], **more: Any) -> Any:
        seen.update(more, argv=argv, listing=list(more["cwd"].iterdir()))
        raise FactoryError("STOP")

    for name in ("OPENAI_API_KEY", "DATABASE_URL", "GIT_DIR", "PADOS_DB_PASSWORD", "NODE_OPTIONS"):
        monkeypatch.setenv(name, "private")
    monkeypatch.setattr(agent_module, "trusted_program", lambda name, project=(): name)
    monkeypatch.setattr(agent_module, "bounded", capture)
    for agent in ("CODEX", "CLAUDE_CODE"):
        with pytest.raises(FactoryError, match="^STOP$"):
            agent_module.call(agent, "x", timeout=1)  # type: ignore[arg-type]
        assert "private" not in json.dumps(seen["env"]) and seen["listing"] == []
        assert not any("dangerously" in item for item in seen["argv"])


def test_git_ignores_the_callers_git_environment(tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.fsmonitor")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "calc")
    opened = Repository.open(repository, "r1", tmp_path)
    assert opened.git_dir == repository / ".git" and not any(key.startswith("GIT_CONFIG_COUNT") for key in opened.environment)


def test_the_sandbox_is_tested_before_any_check(tmp_path: Path, repository: Path) -> None:
    class Open(NoBoundary):
        def verify(self, secrets: Any) -> None:
            assert {item.name for item in secrets} >= {"HEAD", "config", "state.json"}
            raise FactoryError("SANDBOX_BOUNDARY_NOT_HELD")

    agents = Agents([edit("a.py", "A = 1\n")])
    with pytest.raises(FactoryError, match="^SANDBOX_BOUNDARY_NOT_HELD$"):
        factory(tmp_path, plan(repository, task("one", "a.py")), agents, sandbox=lambda _p, _w: Open()).advance()
    assert agents.calls == []


# Second independent review ------------------------------------------------------------------------------------------------
DEEP = '{"edits": ' + "[" * 100_000 + "]" * 100_000 + "}"


@pytest.mark.parametrize("answer", [
    DEEP,
    edit("a.py", None) | {"cannot": None, "edits": [{"path": "sk-abcdefgh12345678", "delete": True}]},
    edit("n" * 300 + ".py", "A = 1\n"),
    {"edits": [{"path": "pkg/Sub/x.py", "content": "X = 1\n"}, {"path": "pkg/sub/y.py", "content": "Y = 1\n"}]},
    '{"read": ["\\ud800"]}',
    '{"cannot": "\\ud800"}',
    '{"edits": [{"path": "a.py", "content": "\\ud800"}]}',
], ids=["deep", "secret-shaped-name", "long-name", "case-of-directory", "surrogate-read", "surrogate-cannot", "surrogate-content"])
def test_second_1_one_bad_answer_does_not_stop_the_run(tmp_path: Path, repository: Path, answer: Any) -> None:
    approved = plan(repository, task("one", "a.py", paths=["a.py", "pkg/", "sk-abcdefgh12345678", "n" * 300 + ".py"]), task("two", "b.py"))
    agents = Agents([answer] * 6 + [edit("b.py", "B = 1\n")])

    def by_task(agent: str, prompt: str, *, timeout: int) -> Any:
        if "complete_diff" not in json.loads(prompt) and "b.py" in json.dumps(json.loads(prompt).get("task", prompt)):
            agents.work = agents.work[-1:]
        return agents(agent, prompt, timeout=timeout)

    result = Factory.advance(factory(tmp_path, approved, by_task))  # type: ignore[arg-type]
    assert result["tasks"] == {"one": "WAITING_DECISION", "two": "DONE"}


@pytest.mark.parametrize("answer", [DEEP.encode(), b'{"result": ' + b"[" * 100_000], ids=["complete", "cut"])
def test_second_1_an_unreadable_envelope_is_a_failed_call(monkeypatch: pytest.MonkeyPatch, answer: bytes) -> None:
    monkeypatch.setattr(agent_module, "_executable", lambda _agent, _project=(): "x")
    monkeypatch.setattr(agent_module, "bounded", lambda *_a, **_k: SimpleNamespace(stopped=False, exit_code=0, output=answer))
    for agent in ("CODEX", "CLAUDE_CODE"):
        assert agent_module.call(agent, "x", timeout=1).failure == "AGENT_ANSWER_UNREADABLE"  # type: ignore[arg-type]


def test_second_a_planted_program_in_the_current_directory_is_not_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    planted, installed = tmp_path / "checkout", tmp_path / "bin"
    for folder in (planted, installed):
        folder.mkdir()
        for name in ("tool", "tool.exe"):
            (folder / name).touch()
            (folder / name).chmod(0o755)
    monkeypatch.chdir(planted)
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", str(planted), str(installed)]))
    assert Path(trusted_program("tool")).parent == installed
    monkeypatch.setenv("PATH", str(planted))
    with pytest.raises(FactoryError, match="^TOOL_NOT_INSTALLED$"):
        trusted_program("tool")


@pytest.mark.parametrize("verdict", ["PASS", "CHANGES_REQUIRED"])
def test_second_a_merged_tree_is_reviewed_before_it_is_committed(tmp_path: Path, repository: Path, verdict: str) -> None:
    agents = Agents([edit("a.py", "A = 1\n"), edit("b.py", "B = 1\n")])
    made = factory(tmp_path, plan(repository, task("one", "a.py", risk="HIGH"), task("two", "b.py")), agents)
    waiting = made.advance()
    assert waiting["tasks"] == {"one": "WAITING_DECISION", "two": "DONE"}
    calls = waiting["agent_calls"]
    finding = [{"severity": "BLOCKING", "file": "a.py", "problem": "does not fit b.py"}]
    agents.reviews = [{"verdict": verdict, "findings": finding if verdict != "PASS" else []}]
    made.decide(waiting["decisions"][0]["decision_id"], "ACCEPT", decided_by="test", reason="")
    after = made.summary()
    assert after["agent_calls"] == calls + 1
    names = git(repository, "show", f"{after['branch']}:a.py")
    assert (names == "A = 1") is (verdict == "PASS") and (after["tasks"]["one"] == "DONE") is (verdict == "PASS")


def test_second_a_torn_log_line_does_not_stop_the_run(tmp_path: Path, repository: Path) -> None:
    made = factory(tmp_path, plan(repository, task("one", "a.py")), Agents([edit("a.py", "A = 1\n")]))
    log = made.journal.directory / "events.jsonl"
    log.write_bytes(log.read_bytes()[:-20])
    assert made.advance()["tasks"] == {"one": "DONE"}
    assert made.journal.events()[0]["event"] == "LOG_RESTARTED" and len(list(log.parent.glob("events.damaged-*"))) == 1


def test_second_the_approval_shows_the_interpreter(repository: Path) -> None:
    assert sys.executable in describe(plan(repository, task("one", "a.py")))["python"]


def test_an_agent_that_uses_a_tool_is_ended_at_once(tmp_path: Path) -> None:
    event = json.dumps({"type": "item.started", "item": {"type": "command_execution"}})
    late = tmp_path / "late"
    code = (f"import sys,time;print({event!r},flush=True);time.sleep(4);open({str(late)!r},'w').close();time.sleep(60)")
    started = time.monotonic()
    result = bounded([sys.executable, "-c", code], cwd=tmp_path, env=dict(os.environ), data=b"", timeout=60, logs=tmp_path,
                     end_when=agent_module._codex_acts)
    assert result.stopped == "ENDED_BY_CALLER" and time.monotonic() - started < 20
    time.sleep(4)
    assert not late.exists()
