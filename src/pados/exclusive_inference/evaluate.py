# SPDX-License-Identifier: AGPL-3.0-only
"""Measure a local model on the fixed quality tasks, so routing rests on results and not on parameter count."""
from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

import httpx

from pados.local_intelligence.bench_tasks import BenchTask, quality_tasks

EVALUATION_SCHEMA = "pados.exclusive-inference.evaluation.v1"
Call = Callable[[BenchTask], dict[str, Any]]


def llama_server_call(endpoint: str, *, timeout: float = 600.0) -> Call:
    def call(task: BenchTask) -> dict[str, Any]:
        body: dict[str, Any] = {
            "messages": list(task.messages), "max_tokens": task.num_predict, "temperature": 0.0, "seed": 7,
            "chat_template_kwargs": {"enable_thinking": task.think}}
        if task.format is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": task.format}}
        if task.tools:
            body["tools"] = list(task.tools)
        response = httpx.post(f"{endpoint}/v1/chat/completions", json=body, timeout=timeout, trust_env=False)
        response.raise_for_status()
        document = response.json()
        message, timings = document["choices"][0]["message"], document.get("timings") or {}
        return {"content": message.get("content") or "", "tool_calls": message.get("tool_calls") or [],
                "tokens_per_second": timings.get("predicted_per_second")}

    return call


def ollama_call(endpoint: str, model: str, *, timeout: float = 600.0) -> Call:
    from pados.local_intelligence.benchmark import OllamaClient

    client = OllamaClient(endpoint, timeout=timeout)

    def call(task: BenchTask) -> dict[str, Any]:
        result = client.chat(model, task.messages, num_ctx=task.num_ctx, num_predict=task.num_predict, think=task.think,
                             format=task.format, tools=task.tools)
        count, duration = result.get("eval_count"), result.get("eval_duration")
        return {**result, "tokens_per_second": count / duration * 1e9 if count and duration else None}

    return call


def evaluate(model: str, call: Call, tasks: Iterable[BenchTask] | None = None) -> dict[str, Any]:
    """Every task once. Only outcomes are kept, not the answers."""
    results = []
    for task in quality_tasks() if tasks is None else tasks:
        started = time.monotonic()
        try:
            answer = call(task)
            passed, failure = bool(task.check(answer)[0]), None
        except (httpx.HTTPError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as exc:
            answer, passed, failure = {}, False, type(exc).__name__
        results.append({"task_id": task.task_id, "category": task.category, "passed": passed, "failure": failure,
                        "wall_seconds": round(time.monotonic() - started, 2),
                        "tokens_per_second": answer.get("tokens_per_second")})
    rates = sorted(float(item["tokens_per_second"]) for item in results if item["tokens_per_second"])
    categories: dict[str, dict[str, int]] = {}
    for item in results:
        entry = categories.setdefault(str(item["category"]), {"passed": 0, "total": 0})
        entry["passed"], entry["total"] = entry["passed"] + int(bool(item["passed"])), entry["total"] + 1
    return {"schema": EVALUATION_SCHEMA, "model": model, "measured_at": datetime.now(UTC).isoformat(),
            "passed": sum(1 for item in results if item["passed"]), "total": len(results), "categories": categories,
            "median_tokens_per_second": round(rates[len(rates) // 2], 2) if rates else None,
            "median_wall_seconds": sorted(float(str(item["wall_seconds"])) for item in results)[len(results) // 2]
            if results else None, "tasks": results}
