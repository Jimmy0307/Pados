# SPDX-License-Identifier: AGPL-3.0-only
"""The exposition is what a Prometheus parser accepts, and the dashboard asks only for metrics that exist.

``scripts/release/observability_check.py`` repeats this with Prometheus's own tools; they are not installed in CI.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from pados.operability.metrics import CATALOG, Kind, Registry

DASHBOARD = Path(__file__).resolve().parents[2] / "deploy" / "observability" / "pados-dashboard.json"
_SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)\{((?:[a-zA-Z_][a-zA-Z0-9_]*="(?:[^"\\\n]|\\["\\n])*",?)*)\} (\S+)$')


def _filled() -> Registry:
    registry = Registry()
    for name, spec in CATALOG.items():
        labels = dict.fromkeys(spec.labels, "value")
        if spec.kind is Kind.COUNTER:
            registry.inc(name, labels, 12_345_678)
        else:
            for value in (0.001, 0.3, 700.0):
                registry.observe(name, labels, value)
    return registry


def test_the_exposition_follows_the_text_format() -> None:
    text = _filled().render_prometheus()
    assert text.endswith("\n") and "\r" not in text
    types: dict[str, str] = {}
    seen: set[tuple[str, str]] = set()
    buckets: dict[str, list[float]] = {}
    for line in text.splitlines():
        if line.startswith("# TYPE "):
            _, _, name, kind = line.split(" ")
            assert name not in types
            types[name] = kind
            continue
        if line.startswith("# HELP "):
            continue
        sample = _SAMPLE.fullmatch(line)
        assert sample, line
        name, labels, value = sample[1], sample[2], float(sample[3])
        family = re.sub(r"_(bucket|sum|count)$", "", name) if name not in types else name
        assert family in types and (name, labels) not in seen
        seen.add((name, labels))
        if name.endswith("_bucket"):
            buckets.setdefault(family, []).append(value)
    assert types == {name: spec.kind.value for name, spec in CATALOG.items()}
    assert all(counts == sorted(counts) and counts[-1] == 3 for counts in buckets.values())


def test_a_large_counter_keeps_every_digit() -> None:
    assert "} 12345678\n" in _filled().render_prometheus()


def test_the_dashboard_uses_only_declared_metrics_and_labels() -> None:
    document = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    used: set[str] = set()
    for panel in document["panels"]:
        assert panel["title"] and panel["datasource"]["uid"] == "${datasource}"
        for target in panel["targets"]:
            names = {re.sub(r"_bucket$", "", name) for name in re.findall(r"pados_[a-z_]+", target["expr"])}
            assert names <= set(CATALOG), target["expr"]
            allowed = {label for name in names for label in CATALOG[name].labels} | {"le"}
            groups = {part.strip() for group in re.findall(r"by \(([^)]*)\)", target["expr"]) for part in group.split(",")}
            shown = set(re.findall(r"\{\{(\w+)\}\}", target["legendFormat"]))
            assert groups <= allowed and shown <= groups
            used |= names
    assert used == set(CATALOG)
    assert len({panel["id"] for panel in document["panels"]}) == len(document["panels"])
