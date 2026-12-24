"""The owner's acceptance script: a device on this computer never counts as a second computer."""
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest
from device_support import PROJECT_A, home_settings, serving, set_up

from pados.compute_node.enrolment import add_device, authorize_device, available_models

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "acceptance" / "device_acceptance.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("device_acceptance", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["device_acceptance"] = module
    spec.loader.exec_module(module)
    return module


def _evidence(out: Path) -> dict:
    return json.loads((out / "device-run.json").read_text(encoding="utf-8"))


def test_a_device_on_this_computer_is_only_a_simulation(script: ModuleType, tmp_path: Path) -> None:
    settings, (config, code) = home_settings(tmp_path), set_up(tmp_path / "device")
    said: list[str] = []
    arguments = ["run", "--project", PROJECT_A, "--device", code.node_id, "--out", str(tmp_path / "out")]
    with serving(config, code):
        node, evidence = add_device(settings, code)
        assert script.main(arguments, settings=settings, say=said.append) == 1  # registered, not authorized: nothing runs
        assert _evidence(tmp_path / "out")["result"] == "FAIL"
        authorize_device(settings, node.node_id, projects=(PROJECT_A,), models=available_models(evidence), evidence=evidence)
        assert script.main(arguments, settings=settings, say=said.append) == 4
    document = _evidence(tmp_path / "out")
    assert (document["result"], document["stand_ins"]) == ("SIMULATED_PASS", ["DEVICE_IS_THIS_COMPUTER"])
    assert {item["status"] for item in document["checks"]} == {"PASS"} and len(document["checks"]) == 4
    text = json.dumps(document)
    assert code.credential not in text and "127.0.0.1" not in text


def test_an_unknown_device_is_not_configured(script: ModuleType, tmp_path: Path) -> None:
    arguments = ["run", "--project", PROJECT_A, "--device", "lcn-" + "0" * 20, "--out", str(tmp_path)]
    assert script.main(arguments, settings=home_settings(tmp_path), say=lambda _text: None) == 3
    assert _evidence(tmp_path)["missing"] == ["DEVICE_NOT_REGISTERED"]
