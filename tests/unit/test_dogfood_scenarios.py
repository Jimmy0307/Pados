# SPDX-License-Identifier: AGPL-3.0-only
"""What the evidence of the eight product scenarios may say: a missing proof, a simulated part or another build never counts as done."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts.dogfood import installation, knowledge_e2e, scenarios
from scripts.dogfood.scenario_steps import SCENARIOS, STEPS, Proof, Step

COMMIT, PACKAGES = "a" * 40, {"pados-ai-cli-1.tgz": "b" * 64}


def judged(results: dict[str, dict[str, str]], *proofs: Proof, external: str = "") -> dict[str, object]:
    return scenarios.judged(Step(1, "run", proofs, external), results)


def test_every_scenario_has_steps_and_every_step_a_proof() -> None:
    assert {step.scenario for step in STEPS} == set(SCENARIOS) == set(range(1, 9))
    assert all(step.proofs and all(proof.steps or proof.page for proof in step.proofs) for step in STEPS)
    assert len({(step.scenario, step.name) for step in STEPS}) == len(STEPS)


def test_every_proof_names_a_flow_that_the_runner_starts_or_the_setup() -> None:
    assert {proof.flow for step in STEPS for proof in step.proofs} == {*scenarios.FLOWS, "setup"}
    assert all((scenarios.HERE / flow.script).is_file() for flow in scenarios.FLOWS.values())


def test_a_missing_proof_is_not_run_and_a_failed_one_fails() -> None:
    proof = Proof("flow", ("one", "two"))
    assert judged({}, proof)["automated"] == "NOT_RUN"
    assert judged({"flow": {"one": "PASS"}}, proof)["automated"] == "NOT_RUN"
    assert judged({"flow": {"one": "PASS", "two": "FAILED"}}, proof)["automated"] == "FAILED"
    done = judged({"flow": {"one": "PASS", "two": "PASS"}}, proof)
    assert (done["automated"], done["real_runtime"], done["real_ui"]) == ("PASS", {"state": "PASS", "simulated_parts": []}, "NOT_COVERED")
    assert done["owner_acceptance"] == "OPEN"


def test_a_simulated_part_is_named_and_is_not_real() -> None:
    proof = Proof("flow", ("one",), ("page",), ("the cloud model",))
    done = judged({"flow": {"one": "PASS", "page": "PASS"}}, proof, external="a cloud account")
    assert done["real_runtime"] == {"state": "SIMULATED", "simulated_parts": ["the cloud model"]}
    assert (done["real_ui"], done["external_hardware"]) == ("PASS", {"state": "NOT_LIVE_VALIDATED", "needs": "a cloud account"})
    assert judged({"flow": {"one": "FAILED", "page": "PASS"}}, proof)["real_runtime"]["state"] == "FAILED"  # type: ignore[index]


def test_a_page_that_did_not_run_is_not_a_page() -> None:
    assert judged({"flow": {"one": "PASS"}}, Proof("flow", ("one",), ("page",)))["real_ui"] == "NOT_RUN"


def test_the_words_of_every_kind_of_result_file_are_read() -> None:
    assert scenarios.results_of({"steps": [
        {"step": "a", "status": "PASS"}, {"step": "b", "result": "PASSED"}, {"step": "c", "passed": True}, {"step": "d", "status": "SKIPPED"},
        {"step": "e", "passed": False}, {"step": "f", "result": "FAILED"}, {"step": "g", "status": "FAIL"}, {"step": "g", "status": "PASS"},
        {"step": "h", "status": "NOT_LIVE_VALIDATED"}]}) == {
            "a": "PASS", "b": "PASS", "c": "PASS", "d": "NOT_RUN", "e": "FAILED", "f": "FAILED", "g": "FAILED", "h": "NOT_RUN"}


@pytest.mark.parametrize(("change", "reason"), [
    ({"source": {"commit": "c" * 40, "dirty": False}}, "OTHER_COMMIT"), ({"source": {"commit": COMMIT, "dirty": True}}, "OTHER_COMMIT"),
    ({"source": {}}, "OTHER_COMMIT"), ({"packages": {"pados-ai-cli-1.tgz": "d" * 64}}, "OTHER_PACKAGES"), ({"packages": None}, "OTHER_PACKAGES")])
def test_the_evidence_of_the_setup_counts_only_for_the_same_build(tmp_path: Path, change: dict[str, object], reason: str) -> None:
    document = {"source": {"commit": COMMIT, "dirty": False}, "packages": PACKAGES, "result": "PASSED",
                "steps": [{"step": "restart", "result": "PASSED"}]}
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert scenarios.setup_results(path, COMMIT, PACKAGES)[0] == {"restart": "PASS"}
    path.write_text(json.dumps({**document, **change}), encoding="utf-8")
    found, about = scenarios.setup_results(path, COMMIT, PACKAGES)
    assert (found, about["used"], about["reason"]) == ({}, False, reason)


@pytest.mark.parametrize("result", ["FAILED", "NOT_FINISHED", None])
def test_no_step_of_a_setup_acceptance_that_failed_counts(tmp_path: Path, result: str | None) -> None:
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps({"source": {"commit": COMMIT, "dirty": False}, "packages": PACKAGES, "result": result, "steps": [
        {"step": "restart", "result": "PASSED"}, {"step": "portable ZIP", "result": "FAILED"}]}), encoding="utf-8")
    found, about = scenarios.setup_results(path, COMMIT, PACKAGES)
    assert found == {"restart": "FAILED", "portable ZIP": "FAILED"} and about["reason"] == "ACCEPTANCE_FAILED"


def test_nothing_counts_of_a_flow_that_ran_another_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = object.__new__(scenarios.Scenarios)
    world.out, world.results, world.program = tmp_path, {}, {}
    monkeypatch.setattr(scenarios.Scenarios, "installed_files", lambda _self: {})
    folder = tmp_path / "flows" / "map"
    folder.mkdir(parents=True)
    (folder / "X_RESULT.json").write_text(json.dumps({"steps": [
        {"step": scenarios.ORIGIN, "status": "FAIL"}, {"step": "one", "status": "PASS"}]}), encoding="utf-8")
    assert world.judge("map", scenarios.FLOWS["map"], 1, 1)["state"] == "FAILED"
    assert world.results["map"]["one"] == "FAILED"


def test_a_package_that_is_not_the_one_of_its_checksum_is_refused(tmp_path: Path) -> None:
    for name in ("cli", f"runtime-{scenarios.continuous.identity_platform()}"):
        file = tmp_path / f"pados-ai-{name}-0.1.0.tgz"
        file.write_bytes(name.encode())
        file.with_name(file.name + ".sha256").write_text(f"{scenarios.sha256(file)}  {file.name}\n", encoding="ascii")
    assert len(scenarios.packages_of(tmp_path)) == 2
    (tmp_path / "pados-ai-cli-0.1.0.tgz").write_bytes(b"changed")
    with pytest.raises(SystemExit, match="PACKAGE_CHECKSUM_WRONG"):
        scenarios.packages_of(tmp_path)


def test_a_flow_names_an_installation_completely_or_not_at_all() -> None:
    assert installation.named_by({}) is None
    own = installation.named_by({"E2E_PROGRAM": "app", "E2E_WORK": "work"})
    assert own is not None and not own.shared
    with pytest.raises(RuntimeError):
        installation.named_by({"E2E_PROGRAM": "app", "E2E_WORK": "work", "E2E_HOME": "home"})


def test_the_source_of_this_checkout_is_not_an_installed_one(tmp_path: Path) -> None:
    assert installation.origin(installation.Installation(tmp_path, tmp_path))["installed"] is False


class _Said(subprocess.CompletedProcess[str]):
    def __init__(self, document: object, code: int = 0) -> None:
        super().__init__([], code, json.dumps(document), "")


def test_the_address_is_the_one_that_pados_status_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "logs").mkdir()
    calls: list[str] = []

    def pados(_self: installation.SharedServer, *words: str) -> subprocess.CompletedProcess[str]:
        calls.append(words[0])
        return _Said({"pid": 7, "endpoint": "http://127.0.0.1:5001"})

    monkeypatch.setattr(installation.SharedServer, "pados", pados)
    made = installation.SharedServer(installation.Installation(tmp_path, tmp_path, tmp_path, tmp_path / "pados.js"), tmp_path, "serve")
    assert (made.pid, made.address) == (7, "http://127.0.0.1:5001")
    made.expect(5001)
    with pytest.raises(RuntimeError, match="5001"):  # another port was taken: the flow ends, and the server with it
        made.expect(5000)
    assert calls == ["up", "status", "down"]


def test_the_long_pdf_is_a_pdf_of_that_many_pages(tmp_path: Path) -> None:
    from pypdf import PdfReader

    path = tmp_path / "long.pdf"
    path.write_bytes(knowledge_e2e.long_pdf(pages=3, lines=2))
    pages = PdfReader(path).pages
    assert len(pages) == 3 and "Page 3 line 1" in pages[2].extract_text()


def test_the_scan_has_pictures_and_no_text() -> None:
    import io

    from pypdf import PdfReader

    pages = PdfReader(io.BytesIO(knowledge_e2e.scanned_pdf(["Pelican", ""]))).pages
    assert [page.extract_text().strip() for page in pages] == ["", ""]
    drawn, empty = (page["/Resources"]["/XObject"]["/Im"].get_object().get_data() for page in pages)  # type: ignore[index]
    assert min(drawn) < 60 and set(empty) == {255} and len(drawn) == len(empty) == 1700 * 2200


def test_a_setting_replaces_the_line_of_the_same_name(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    file = tmp_path / "config" / "pados.env"
    file.write_text("PADOS_A=1\nPADOS_AB=2\n", encoding="utf-8")
    installation.configure(tmp_path, {"PADOS_A": "C:/Program Files/x"})
    assert file.read_text(encoding="utf-8") == "PADOS_AB=2\nPADOS_A=C:/Program Files/x\n"


def test_the_first_day_of_the_owner_runs_in_one_installation() -> None:
    shared = {name for name, flow in scenarios.FLOWS.items() if flow.shared}
    assert {proof.flow for step in STEPS if step.scenario in {1, 2} for proof in step.proofs} <= shared
