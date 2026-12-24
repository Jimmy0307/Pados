"""A join code that nobody used stops working after a while; a device that was joined keeps working."""
from collections.abc import Iterator
from pathlib import Path

import pytest
from device_support import NOW, Device, home_settings, serving, set_up

from pados.compute_node import join_window
from pados.compute_node.enrolment import add_device, check_device
from pados.compute_node.join_window import JoinWindow
from pados.compute_node.node_setup import join_code, rotate_node
from pados.config import Settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return home_settings(tmp_path)


@pytest.fixture
def device(tmp_path: Path) -> Iterator[Device]:
    config, code = set_up(tmp_path / "device")
    with serving(config, code) as running:
        yield running


def _later(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    now = join_window.time.time()
    monkeypatch.setattr(join_window, "_now", lambda: now + seconds)


def test_an_unused_code_ends_and_showing_it_again_opens_it(device: Device, settings: Settings, tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    _later(monkeypatch, join_window.JOIN_SECONDS + 5)
    node, evidence = add_device(settings, device.code)
    assert not evidence["identity_verified"] and evidence["reasons"] == ["JOIN_CODE_EXPIRED"]
    assert join_code(tmp_path / "device", now=lambda: NOW).credential == device.code.credential
    assert check_device(settings, node.node_id)[1]["identity_verified"]


def test_a_joined_device_works_on_and_showing_its_code_opens_nothing(device: Device, settings: Settings, tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    node, evidence = add_device(settings, device.code)
    assert evidence["identity_verified"]
    join_code(tmp_path / "device", now=lambda: NOW)
    assert not JoinWindow(device.config.state_dir).path.exists()
    _later(monkeypatch, 90 * 86_400)
    assert check_device(settings, node.node_id)[1]["identity_verified"]


def test_a_new_code_has_its_own_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config, _code = set_up(tmp_path / "device")
    window = JoinWindow(config.state_dir)
    assert window.admits() and window.admits()  # joined
    rotate_node(tmp_path / "device", now=lambda: NOW)
    _later(monkeypatch, join_window.JOIN_SECONDS + 5)
    assert not window.admits()


def test_an_unreadable_time_admits_nobody(tmp_path: Path) -> None:
    config, _code = set_up(tmp_path / "device")
    window = JoinWindow(config.state_dir)
    window.path.write_text("{", encoding="utf-8")
    assert not window.admits()
