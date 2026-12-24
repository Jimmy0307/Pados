"""What stays on a device, for how long, and that a new code refuses the old one at once."""
import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from device_support import (
    NOW,
    PROJECT_A,
    Device,
    device_chat,
    home_settings,
    serving,
    set_up,
)

from pados.compute_node import journal as journal_module
from pados.compute_node.approval_notice import approved_devices
from pados.compute_node.artifacts import ArtifactStore, private_directory
from pados.compute_node.chat_adapter import DeviceCallFailed, DeviceWork
from pados.compute_node.config import NodeConfig
from pados.compute_node.device_registry import device as registered
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.enrolment import add_device, authorize_device, available_models, remove_device
from pados.compute_node.journal import JobJournal, JournalEntry
from pados.compute_node.node_setup import CONFIG_NAME, JoinCode, join_code, rotate_node
from pados.compute_node.registry import NodeClient, NodeClientError, NodeProber
from pados.compute_node.targets import approval_notice
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.identity import fs_security

SECRET_TEXT = "The words of the work 7f3a"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return home_settings(tmp_path)


def _join(settings: Settings, code: JoinCode) -> None:
    node, evidence = add_device(settings, code)
    authorize_device(settings, node.node_id, projects=(PROJECT_A,), models=available_models(evidence), evidence=evidence)


@pytest.fixture
def device(tmp_path: Path, settings: Settings) -> Iterator[Device]:
    config, code = set_up(tmp_path / "device")
    with serving(config, code) as running:
        _join(settings, code)
        yield running


def _work(device: Device, name: str = "job-1") -> DeviceWork:
    return DeviceWork(name, device.code.node_id, PROJECT_A, DataClassification.INTERNAL, 20)


def _client(settings: Settings, device: Device) -> NodeClient:
    registry = load_registry(registry_path(settings))
    return NodeProber(registry).client(registered(registry, device.code.node_id), device.code.credential)


def _answers(device: Device) -> list[Path]:
    return list((device.config.state_dir / "artifacts").iterdir())


def _everything(device: Device) -> bytes:
    return b"".join(path.read_bytes() for path in device.config.state_dir.rglob("*") if path.is_file())


def test_the_answer_goes_when_it_is_recorded_at_home_and_the_input_when_the_job_ended(device: Device,
                                                                                    settings: Settings) -> None:
    provider = device_chat(settings, _work(device))
    answer = provider.run(SECRET_TEXT)
    assert len(_answers(device)) == 1  # not before the home computer has recorded it
    provider.recorded()
    assert _answers(device) == [] and answer.encode() not in _everything(device)
    assert SECRET_TEXT.encode() not in _everything(device)
    [job] = device.runtime.jobs._jobs.values()
    assert job.request.inputs == [] and device.runtime.jobs.get(job.job_id)["input_items"] == 1
    provider.recorded()  # told once, and a second time harms nothing


def test_an_ended_job_that_is_cancelled_loses_its_answer(device: Device, settings: Settings) -> None:
    device_chat(settings, _work(device)).run("text")
    client = _client(settings, device)
    assert client.cancel_request(_work(device).request_id)["state"] == "SUCCEEDED"
    assert _answers(device) == []
    with pytest.raises(NodeClientError, match="JOB_NOT_FOUND"):
        client.cancel_request("never-sent")


def test_one_answer_of_two_jobs_goes_with_the_second(device: Device, settings: Settings) -> None:
    first, second = (device_chat(settings, _work(device, name)) for name in ("one", "two"))
    assert first.run("same") == second.run("same") and len(_answers(device)) == 1
    first.recorded()
    assert len(_answers(device)) == 1
    second.recorded()
    assert _answers(device) == []


def test_an_answer_nobody_fetched_goes_after_its_time(device: Device, settings: Settings) -> None:
    device_chat(settings, _work(device)).run("text")
    [path] = _answers(device)
    device.runtime.jobs.sweep()
    assert path.exists()
    old = time.time() - device.config.answer_seconds - 1
    path.chmod(0o600)
    os.utime(path, (old, old))
    device.runtime.jobs.sweep()
    assert _answers(device) == []


def test_answers_of_an_earlier_run_go_at_the_start(tmp_path: Path) -> None:
    config, code = set_up(tmp_path / "device")
    with serving(config, code):
        pass
    left = config.state_dir / "artifacts" / ("a" * 64)
    left.write_bytes(b"left")
    os.utime(left, (1, 1))
    with serving(config, code):
        assert not left.exists()


def test_the_journal_is_pruned_while_the_device_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    journal = JobJournal(private_directory(tmp_path / "state"), max_entries=3)
    for index in range(6):
        journal.write(JournalEntry(f"r-{index}", "0" * 64, {"job_id": f"job-{index}", "state": "SUCCEEDED"}))
    journal.prune()
    assert len(list(journal.root.glob("*.json"))) == 3
    monkeypatch.setattr(journal_module, "MAX_AGE_SECONDS", -1.0)
    journal.prune()
    assert not list(journal.root.glob("*.json"))


def test_only_the_account_of_the_device_can_open_its_folders(device: Device) -> None:
    state = device.config.state_dir
    for folder in (state, state / "artifacts", state / "jobs"):
        assert fs_security.problem(folder) is None
        assert os.name == "nt" or folder.stat().st_mode & 0o777 == 0o700


def test_a_folder_that_others_can_open_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "open").mkdir()
    monkeypatch.setattr(fs_security, "problem", lambda _path: "others can read it")
    with pytest.raises(PermissionError, match="NODE_STATE_NOT_PRIVATE"):
        ArtifactStore(tmp_path / "open")


# -- a new code ---------------------------------------------------------------------------------------------------

def test_the_old_code_is_refused_at_once_also_by_a_running_device(tmp_path: Path, device: Device,
                                                                  settings: Settings) -> None:
    device_chat(settings, _work(device)).run("text")
    client = _client(settings, device)
    client.verified("/capabilities")
    old_certificate = device.config.tls_certificate
    new = rotate_node(tmp_path / "device", now=lambda: NOW)
    assert (new.node_id, new.endpoint) == (device.code.node_id, device.code.endpoint)
    assert new.credential != device.code.credential and new.fingerprint != device.code.fingerprint
    for call in (lambda: client.verified("/capabilities"), lambda: client.job("job-x")):
        with pytest.raises(NodeClientError, match="NODE_AUTHENTICATION_FAILED"):
            call()
    assert _answers(device) == [] and old_certificate is not None and not old_certificate.exists()
    assert join_code(tmp_path / "device", now=lambda: NOW).credential == new.credential


def test_after_a_new_code_the_device_is_added_again_and_an_old_approval_does_not_name_it(tmp_path: Path,
                                                                                         settings: Settings) -> None:
    def words() -> str:
        return approval_notice(settings, project_id=PROJECT_A, request_id=None, classification=DataClassification.PUBLIC)

    config, code = set_up(tmp_path / "device")
    with serving(config, code) as first:
        _join(settings, code)
        before = words()
        old_standing = device_chat(settings, _work(first))._permission.standing
    new = rotate_node(tmp_path / "device", now=lambda: NOW)
    changed = NodeConfig.model_validate_json((tmp_path / "device" / CONFIG_NAME).read_text(encoding="utf-8"))
    with serving(changed, new) as again:
        with pytest.raises(DeviceCallFailed, match="DEVICE_UNAVAILABLE"):
            device_chat(settings, _work(again)).run("old certificate")
        remove_device(settings, new.node_id)
        _join(settings, new)
        assert approved_devices(before).names != approved_devices(words()).names
        with pytest.raises(DeviceCallFailed, match="DEVICE_NOT_COVERED_BY_APPROVAL"):
            device_chat(settings, _work(again, "two"), standing=old_standing).run("old approval")
        assert not again.runtime.jobs._jobs
        assert device_chat(settings, _work(again, "three")).run("new approval")


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits; the Windows form is checked above")
def test_on_posix_only_this_account_opens_the_folders_and_files(tmp_path: Path) -> None:
    before = os.umask(0)
    try:
        ArtifactStore(tmp_path / "answers").put(b"an answer", media_type="text/plain", path="result")
        (tmp_path / "open").mkdir(mode=0o777)
        private_directory(tmp_path / "open")
    finally:
        os.umask(before)
    modes = {path.name: path.stat().st_mode & 0o777 for path in tmp_path.iterdir()}
    assert modes == {"answers": 0o700, "open": 0o700}
    assert all(path.stat().st_mode & 0o077 == 0 for path in (tmp_path / "answers").iterdir())
