# SPDX-License-Identifier: AGPL-3.0-only
"""Ask the admitted local model once and get JSON back, or a closed reason why not.

The call takes the same governed path as every other local call: a measured binding for structured output, authorized for
this project, through the shared waiting line. There is no fallback to an unmeasured model, to the test provider or to a
cloud. The answer is parsed, not believed: the caller validates every field and shows it to a person as a draft.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from pados.logging_config import get_logger
from pados.memory.security import assert_no_secret
from pados.providers.base import LLMProvider
from pados.providers.execution_binding import ExecutionBindingRefused, ExecutionIntent
from pados.providers.factory import ProviderNotConfiguredError, build_chat_provider
from pados.runtime_plane.tokens import MESSAGE_OVERHEAD, estimate_tokens
from pados.runtime_plane.usage import record_measured_call

_LOG = get_logger("pados.local_question")
SessionFactory = Callable[[Any], AbstractContextManager[Session]]
NOT_READY, FAILED, TIMEOUT = "LOCAL_MODEL_NOT_READY", "LOCAL_MODEL_FAILED", "LOCAL_MODEL_TIMEOUT"
UNUSABLE, TOO_LONG = "LOCAL_MODEL_ANSWER_UNUSABLE", "LOCAL_MODEL_QUESTION_TOO_LONG"
SAFETY = 0.9  # the estimate may be low for unusual text
MAX_ANSWER = 200_000


class QuestionFailed(RuntimeError):
    """``code`` is closed; ``detail`` is the more exact code of the layer below, never model or runtime text."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class Answer:
    document: dict[str, Any]
    model: str
    text: str = ""


def _provider(settings: Any, project_id: str) -> LLMProvider:
    try:
        return build_chat_provider(settings, intent=ExecutionIntent.STRUCTURED_OUTPUT, project_id=project_id)
    except ProviderNotConfiguredError:
        raise QuestionFailed(NOT_READY, "PROVIDER_NOT_CONFIGURED") from None
    except ExecutionBindingRefused as exc:
        raise QuestionFailed(NOT_READY, exc.refusal.code) from None


def _room(provider: LLMProvider) -> int:
    execution = getattr(getattr(provider, "bound", None), "execution", None)
    window, output = getattr(execution, "context_window", 8192), getattr(execution, "max_output_tokens", 768)
    return int(window * SAFETY) - output - MESSAGE_OVERHEAD


def _call(provider: LLMProvider, prompt: str, schema: Mapping[str, Any]) -> str:
    try:
        return asyncio.run(provider.chat(prompt, response_schema=schema))
    except TimeoutError:
        raise QuestionFailed(TIMEOUT) from None
    except ExecutionBindingRefused as exc:
        raise QuestionFailed(NOT_READY, exc.refusal.code) from None
    except Exception as exc:  # noqa: BLE001 - every failure of a provider becomes one closed code
        _LOG.warning("local_question.failed", error_type=type(exc).__name__)
        raise QuestionFailed(FAILED, str(getattr(exc, "code", ""))[:80]) from None


def _parsed(answer: str) -> dict[str, Any]:
    try:
        document = json.loads(answer) if len(answer) <= MAX_ANSWER else None
    except (ValueError, RecursionError):
        document = None
    if not isinstance(document, dict):
        raise QuestionFailed(UNUSABLE)
    return document


def ask(settings: Any, session_scope: SessionFactory, *, project_id: str, purpose: str, schema: Mapping[str, Any],
        prompt: Callable[[int], str]) -> Answer:
    """``prompt`` gets the number of tokens there is room for and returns the text. No database session is open while the
    model works, and the use of the model is recorded whether it answered or not."""
    provider = _provider(settings, project_id)
    room = _room(provider)
    question = prompt(room)
    if estimate_tokens(question) > room:
        raise QuestionFailed(TOO_LONG)
    try:
        assert_no_secret(question, field_name="local_question")
    except ValueError:
        raise QuestionFailed("LOCAL_MODEL_QUESTION_HOLDS_A_KEY") from None
    failed: str | None = FAILED
    try:
        answer = _call(provider, question, schema)
        failed = None
    except QuestionFailed as exc:
        failed = exc.detail or exc.code
        raise
    finally:
        evidence = getattr(provider, "last_evidence", None)
        with session_scope(settings) as session:
            record_measured_call(session, evidence, project_id=project_id, purpose=purpose, error_code=failed,
                                 outcome="SUCCEEDED" if not failed else "TIMED_OUT" if failed == TIMEOUT else "FAILED")
    used = evidence if isinstance(evidence, Mapping) else {}
    return Answer(_parsed(answer), str(used.get("runtime_ref") or used.get("model_ref") or ""), answer)
