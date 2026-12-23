# SPDX-License-Identifier: AGPL-3.0-only
"""C17: optional projections report through the health schema. OP-008: the alert rules use only declared metrics."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from pados.config import Settings
from pados.operability.health import CheckStatus, HealthStatus, readiness
from pados.operability.metrics import CATALOG, Kind
from pados.operations.optional_health import optional_configuration_checks, unanswered_checks

REPO = Path(__file__).resolve().parents[2]
RULES = REPO / "deploy" / "observability" / "pados-alerts.yml"
FIELDS = {"PADOS_ENTERPRISE_CONFIG": "enterprise_configuration", "PADOS_COMPUTE_NODES_CONFIG": "compute_nodes_configuration",
          "PADOS_CONNECTIVITY_CONFIG": "connectivity_configuration",
          "PADOS_MACHINES_CONFIG": "machines_configuration", "PADOS_REMOTE_CONFIG": "remote_configuration"}


def _settings(**values: str) -> Settings:
    return Settings(_env_file=None, **(dict.fromkeys(FIELDS, "") | values))


def test_unconfigured_projections_degrade_nothing() -> None:
    checks = optional_configuration_checks(_settings())
    assert [check.name for check in checks] and {check.status for check in checks} == {CheckStatus.NOT_CONFIGURED}
    assert readiness("pados-api", "1", checks).status is HealthStatus.OK


@pytest.mark.parametrize("variable", FIELDS)
@pytest.mark.parametrize("content", ["{ not json", "[]", ""])
def test_a_broken_file_degrades_only_its_own_projection_and_leaks_nothing(tmp_path: Path, variable: str,
                                                                          content: str) -> None:
    path = tmp_path / "private-name.json"
    path.write_text(content, encoding="utf-8")
    checks = {check.name: check for check in optional_configuration_checks(_settings(**{variable: str(path)}))}
    broken = checks.pop(FIELDS[variable])
    assert (broken.status, broken.reason, broken.required) == (CheckStatus.DEGRADED, "PROJECTION_CONFIG_INVALID", False)
    assert {check.status for check in checks.values()} == {CheckStatus.NOT_CONFIGURED}
    report = readiness("pados-api", "1", (broken, *checks.values()))
    assert report.status is HealthStatus.DEGRADED and report.http_status == 200
    assert "private-name" not in report.model_dump_json()


def test_a_missing_file_is_reported_except_for_the_machine_inventory(tmp_path: Path) -> None:
    missing = _settings(**dict.fromkeys(FIELDS, str(tmp_path / "missing.json")))
    checks = {check.name: check.status for check in optional_configuration_checks(missing)}
    assert checks.pop("machines_configuration") is CheckStatus.OK  # `pados machine add` creates it: no file, no machines
    assert {checks[name] for name in FIELDS.values() if name in checks} == {CheckStatus.DEGRADED}


def test_a_load_that_does_not_finish_is_degraded_and_not_left_out() -> None:
    late = unanswered_checks("PROBE_TIMEOUT")
    assert [check.name for check in late] == [check.name for check in optional_configuration_checks(_settings())]
    assert readiness("pados-api", "1", late).status is HealthStatus.DEGRADED


def test_a_file_that_loads_is_ok() -> None:
    example = REPO / "examples" / "config" / "compute-nodes-loopback.json"
    checks = {check.name: check.status for check in optional_configuration_checks(
        _settings(PADOS_COMPUTE_NODES_CONFIG=str(example)))}
    assert checks["compute_nodes_configuration"] is CheckStatus.OK


def test_alert_rules_use_only_declared_metrics_and_labels() -> None:
    blocks = re.split(r"^      - alert: ", RULES.read_text(encoding="utf-8"), flags=re.M)[1:]  # no YAML parser is locked
    assert len({block.splitlines()[0] for block in blocks}) == len(blocks) == 7
    used: set[str] = set()
    for block in blocks:
        expression = re.search(r"^        expr: (.+)$", block, flags=re.M)
        assert expression and "severity:" in block and "summary:" in block
        expr = expression[1]
        names = re.findall(r"pados_[a-z_]+", expr)
        labels = set(re.findall(r"(\w+)=\"", expr)) | {
            name.strip() for group in re.findall(r"by \(([^)]*)\)", expr) for name in group.split(",")}
        for name in names:
            assert CATALOG[name].kind is Kind.COUNTER and labels <= set(CATALOG[name].labels)
        used.update(names)
    assert used == {name for name, spec in CATALOG.items() if spec.kind is Kind.COUNTER} - {"pados_http_errors_total"}
