# SPDX-License-Identifier: AGPL-3.0-only
"""Check PADOS's metrics, alert rules and dashboard with Prometheus's own tools.

Usage: python scripts/release/observability_check.py DIRECTORY [--metrics-url http://127.0.0.1:8000/metrics]

DIRECTORY is an unpacked official Prometheus release (promtool and prometheus inside); nothing is installed. The check
runs ``promtool check rules``, feeds an exposition with every declared metric to ``promtool check metrics`` (the real
text parser) and, with ``--metrics-url``, starts a temporary Prometheus on a free loopback port that scrapes the running
PADOS, and asks it for the target, the loaded rules and every query of the dashboard. Exit code 0 means all passed.
"""
from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from pados.operability.metrics import CATALOG, Kind, Registry

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "deploy" / "observability" / "pados-alerts.yml"
DASHBOARD = ROOT / "deploy" / "observability" / "pados-dashboard.json"


def tool(directory: Path, name: str) -> str:
    return str(directory / (f"{name}.exe" if sys.platform == "win32" else name))


def exposition() -> str:
    registry = Registry()
    for name, spec in CATALOG.items():
        labels = dict.fromkeys(spec.labels, "value")
        if spec.kind is Kind.COUNTER:
            registry.inc(name, labels, 12_345_678)
        else:
            registry.observe(name, labels, 0.3)
    return registry.render_prometheus()


def static_checks(directory: Path) -> dict[str, Any]:
    promtool = tool(directory, "promtool")
    rules = subprocess.run([promtool, "check", "rules", str(RULES)], capture_output=True, text=True, check=False)
    metrics = subprocess.run([promtool, "check", "metrics"], input=exposition().encode(), capture_output=True, check=False)
    return {"rules": {"exit": rules.returncode, "output": (rules.stdout + rules.stderr).strip()[-500:]},
            "metrics": {"exit": metrics.returncode, "output": (metrics.stdout + metrics.stderr).decode().strip()[-500:]}}


def ask(port: int, path: str) -> Any:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as response:  # noqa: S310 - loopback
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        return {"status": "error", "http": error.code}
    except (OSError, ValueError):
        return None


def live_checks(directory: Path, metrics_url: str) -> dict[str, Any]:
    target = urllib.parse.urlsplit(metrics_url)
    if target.hostname not in {"127.0.0.1", "localhost"}:
        raise SystemExit("METRICS_URL_NOT_LOOPBACK")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    with tempfile.TemporaryDirectory(prefix="pados-prometheus-", ignore_cleanup_errors=True) as folder:
        config = Path(folder) / "prometheus.yml"
        config.write_text(json.dumps({
            "global": {"scrape_interval": "1s", "evaluation_interval": "1s"}, "rule_files": [str(RULES)],
            "scrape_configs": [{"job_name": "pados", "metrics_path": target.path,
                                "static_configs": [{"targets": [target.netloc]}]}]}), encoding="utf-8")
        process = subprocess.Popen(
            [tool(directory, "prometheus"), f"--config.file={config}", f"--storage.tsdb.path={Path(folder) / 'data'}",
             f"--web.listen-address=127.0.0.1:{port}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            return observe(port)
        finally:
            process.terminate()
            process.wait(timeout=20)


def observe(port: int) -> dict[str, Any]:
    health, deadline = "unknown", time.monotonic() + 40
    while health != "up" and time.monotonic() < deadline:
        time.sleep(1)
        active = (ask(port, "/api/v1/targets") or {}).get("data", {}).get("activeTargets", [])
        health = active[0]["health"] if active else "unknown"
    time.sleep(3)  # a rate needs more than one sample
    groups = (ask(port, "/api/v1/rules") or {}).get("data", {}).get("groups", [])
    rules = [rule for group in groups for rule in group["rules"]]
    queries = {}
    for panel in json.loads(DASHBOARD.read_text(encoding="utf-8"))["panels"]:
        answer = ask(port, "/api/v1/query?" + urllib.parse.urlencode({"query": panel["targets"][0]["expr"]})) or {}
        queries[panel["title"]] = {"status": answer.get("status"), "series": len(answer.get("data", {}).get("result", []))}
    return {"target": health, "rules_loaded": len(rules), "rules_healthy": all(rule["health"] == "ok" for rule in rules),
            "dashboard": queries}


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--metrics-url", default="")
    args = parser.parse_args()
    report = static_checks(args.directory)
    passed = report["rules"]["exit"] == 0 and report["metrics"]["exit"] == 0
    if args.metrics_url:
        live = report["live"] = live_checks(args.directory, args.metrics_url)
        passed = passed and live["target"] == "up" and live["rules_loaded"] > 0 and live["rules_healthy"] and all(
            row["status"] == "success" for row in live["dashboard"].values())
    report["result"] = "PASS" if passed else "FAIL"
    sys.stdout.write(json.dumps(report, indent=2) + "\n")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
