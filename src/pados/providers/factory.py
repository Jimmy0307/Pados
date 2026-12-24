# SPDX-License-Identifier: AGPL-3.0-only
from pados.config import Settings
from pados.pictures.contract import Picture
from pados.providers.base import LLMProvider
from pados.providers.execution_binding import (
    MEASURED_EXECUTION_INTENT_REQUIRED,
    ExecutionIntent,
    refuse,
)
from pados.providers.mock import MockProvider
from pados.providers.ollama import MeasuredChatProvider
from pados.providers.setup import LOCAL_KINDS


class ProviderNotConfiguredError(RuntimeError):
    pass


def chat_provider_mode(settings: Settings) -> str:
    """UNCONFIGURED, MOCK_CONTRACT_TEST_ONLY or CONFIGURED: how operator surfaces label the chat provider."""
    name = settings.chat_provider.strip().casefold()
    if not name:
        return "UNCONFIGURED"
    return "MOCK_CONTRACT_TEST_ONLY" if name == "mock" else "CONFIGURED"


def check_chat_provider_configured(settings: Settings, *, allow_mock: bool = False) -> None:
    """Cheap configuration check (no live observation, no call); raises ``ProviderNotConfiguredError``.

    A configured local provider can still be refused at call time by the measured execution binding."""
    provider_name = settings.chat_provider.lower()
    if provider_name == "mock":
        if not allow_mock:
            raise ProviderNotConfiguredError("PROVIDER_NOT_CONFIGURED:mock requires explicit allow_mock")
        return
    if provider_name in LOCAL_KINDS:
        if not settings.chat_model:
            raise ProviderNotConfiguredError(f"PROVIDER_NOT_CONFIGURED:missing {provider_name.upper()} model")
        return
    if provider_name in {"codex", "claude"}:
        raise ProviderNotConfiguredError(f"PROVIDER_NOT_CONFIGURED:{provider_name}")
    raise ProviderNotConfiguredError(f"PROVIDER_NOT_CONFIGURED:{settings.chat_provider}")


def build_chat_provider(settings: Settings, *, allow_mock: bool = False, intent: ExecutionIntent | None = None,
                        project_id: str | None = None, pictures: tuple[Picture, ...] = ()) -> LLMProvider:
    """The chat provider for ``settings``. A local model is returned only under a measured execution binding
    for ``intent`` in ``project_id`` (``ExecutionBindingRefused`` otherwise). When it can not answer, another
    model may, under its own binding (``pados.runtime_plane.governed``); there is no unbound fallback. With
    ``pictures`` only a model that is known to see them is taken; they go with every call of this provider."""
    check_chat_provider_configured(settings, allow_mock=allow_mock)
    if settings.chat_provider.lower() == "mock":
        return MockProvider()
    if intent is None or not project_id:
        raise refuse(MEASURED_EXECUTION_INTENT_REQUIRED)
    from pados.runtime_plane.capacity import reservation_book  # local import: the runtime plane builds on this package
    from pados.runtime_plane.governed import choose, choose_seeing

    chosen = choose_seeing(settings, project_id) if pictures else choose(settings, intent, project_id)
    return MeasuredChatProvider(chosen.bound, reservations=reservation_book(settings), alternatives=chosen.alternatives,
                                fallback_from=chosen.fallback_from, chosen_by=chosen.chosen_by, pictures=pictures)
