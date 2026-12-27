# SPDX-License-Identifier: AGPL-3.0-only
"""``pados model measure`` and ``pados model authorize-gateway``."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from pados.cli.model import _ERRORS, ModelCommandError, _project_ids, _refuse, _show, grant, model_app, registration
from pados.compute_node.gateway_contract import ContractError, GatewayContract, load_gateway_contract
from pados.compute_node.line_stream import CancelToken
from pados.compute_node.registry import NodeRegistration, NodeRegistry
from pados.config import Settings, get_settings
from pados.enterprise.classification import DataClassification
from pados.enterprise.key_store import ProviderKeyResolver
from pados.identity.person import confirmed
from pados.local_intelligence.benchmark import NOT_LOADED, BenchmarkRefused
from pados.local_intelligence.memory_phase import USED
from pados.local_intelligence.measurement import UNKNOWN_LICENSE, MeasurementTarget, directory_name, measure
from pados.local_intelligence.profile_builder import EvidenceRefused
from pados.local_intelligence.runtimes import RuntimeEndpoint
from pados.model_measurements.ollama_store import with_folder
from pados.providers.diagnostics import ProviderDiagnostics
from pados.providers.setup import GATEWAY_KIND, ProviderSettings
from pados.resources.capability_profile import ModelCapabilityProfile
from pados.runtime_plane.capacity import reservation_book
from pados.runtime_plane.models import measurements_dir
from pados.runtime_plane.plan import gateway_model_ref
from pados.runtime_plane.reservations import Demand, ReservationRefused

MEASURE_SECONDS = 86_400.0  # an upper bound; the place is given back when this process ends
MEMORY_REFUSED = {
    "GPU_MEMORY_BASE_MOVED": (
        "Other programs used the graphics card at the same time, so its memory cannot be told apart from that of this model. "
        "Nothing was stored as a result. Close programs that use the card, then measure again.",
        "其他程式同時使用顯示卡，無法分辨哪些記憶體屬於這個模型，因此沒有儲存結果。請關閉使用顯示卡的程式後再量測。"),
    USED: (
        "Another program used the model, or the runtime did not release it. The measurement ended at once and stored no result. "
        "Do not use the model until a measurement has ended, then measure again.",
        "有其他程式使用了這個模型，或執行環境沒有釋放它，因此量測立即結束，沒有儲存結果。量測結束前請勿使用這個模型，然後再量測。"),
    NOT_LOADED: (
        "The runtime could not load the model. Mostly there is too little free memory. Nothing was stored as a result. Close "
        "programs that use much memory, or take a smaller model, then measure again. The log of the runtime has the exact reason.",
        "執行環境無法載入這個模型，通常是可用記憶體不足，因此沒有儲存結果。請關閉佔用大量記憶體的程式，或改用較小的模型，"
        "然後再量測。執行環境的記錄檔中有確切原因。"),
    "RUNTIME_UNREACHABLE": (
        "The runtime stopped answering. Start it, then measure again. Nothing was stored as a result.",
        "執行環境沒有回應，因此沒有儲存結果。請啟動它後再量測。"),
    "GPU_MEMORY_NOT_ATTRIBUTABLE": (
        "This server does not say how much memory its model has, and the driver does not say it for single programs. Nothing "
        "was stored. Start the model with 'pados exclusive run', which sees it, and measure in a second terminal while it runs. Or "
        "use Ollama.",
        "這個伺服器沒有回報模型使用多少記憶體，驅動程式也不提供個別程式的數字，因此沒有儲存任何內容。"
        "請用「pados exclusive run」啟動模型（可以取得數字），並在它執行時於另一個終端機量測；也可以改用 Ollama。"),
    "GPU_MEMORY_NOT_MEASURED": (
        "The runtime says that the model is on the graphics card, but the use of the card could not be read (nvidia-smi). "
        "Nothing was stored as a result.",
        "執行環境回報模型在顯示卡上，但無法讀取顯示卡的用量（nvidia-smi），因此沒有儲存結果。")}
ProviderArgument = Annotated[str, typer.Argument(help="The provider id shown on the Models page.")]


def provider_entry(settings: Settings, provider_id: str) -> ProviderSettings:
    diagnostics = ProviderDiagnostics(settings)
    found = next((item for item, _ in diagnostics.providers(diagnostics.store.load()) if item.provider_id == provider_id),
                 None)
    if found is None:
        raise ModelCommandError("PROVIDER_NOT_CONFIGURED")
    if not found.enabled:
        raise ModelCommandError("PROVIDER_DISABLED")
    return found


def measurement_target(item: ProviderSettings, model: str, models_dir: Path | None) -> MeasurementTarget:
    if item.endpoint is None:
        raise ModelCommandError("GATEWAY_CANNOT_BE_MEASURED")
    credential = ProviderKeyResolver(item.endpoint).resolve(item.auth_ref) if item.auth_ref else None
    if item.auth_ref and credential is None:
        raise ModelCommandError("PROVIDER_KEY_NOT_SET")
    endpoint = RuntimeEndpoint(runtime_id="measured-runtime", runtime_type=item.kind, endpoint=item.endpoint,
                               artifact_root=item.identity_root, projector=item.identity_projector)
    return MeasurementTarget(endpoint, model, item.context_window, credential, models_dir)


def run_measurement(settings: Settings, provider_id: str, model: str, out: Path, *, log: Callable[[str], None],
                    models_dir: Path | None = None, spdx: str = UNKNOWN_LICENSE) -> tuple[ModelCapabilityProfile, Path]:
    """Measure into ``out``, alone on the computer. Returns the profile and its report; authorizes nothing."""
    item = provider_entry(settings, provider_id)
    target = measurement_target(item, model, models_dir)
    target = target if models_dir else with_folder(target)
    demand = Demand(provider_id, model, "MEASUREMENT", hold_seconds=MEASURE_SECONDS, exclusive=True, endpoint=item.endpoint)
    with reservation_book(settings).reserve(demand, CancelToken()):
        return measure(target, out, spdx=spdx, log=log)


@model_app.command("measure")
def model_measure(
    provider_id: ProviderArgument,
    model: Annotated[str, typer.Argument(help="The model name as the runtime lists it.")],
    license_spdx: Annotated[str, typer.Option("--license", help="SPDX id of the model's licence, for the record.")] = UNKNOWN_LICENSE,
    models_dir: Annotated[Path | None, typer.Option("--models-dir", help="Ollama's model folder, if PADOS does not find it.")] = None,
) -> None:
    """Measure a model that a local runtime already has. Takes minutes and uses the GPU alone. Authorizes nothing."""
    settings = get_settings()
    out = measurements_dir(settings) / directory_name(provider_id, model)
    try:
        profile, report = run_measurement(settings, provider_id, model, out, models_dir=models_dir, spdx=license_spdx,
                                          log=lambda line: typer.echo(line, err=True))
        _show({"measured": profile.artifact.model_ref, "profile_id": profile.profile_id, "report": str(report),
               "authorization": "NOT_AUTHORIZED",
               "next": f'pados model register "{report}" --profile-id {profile.profile_id}'})
    except (*_ERRORS, BenchmarkRefused, EvidenceRefused, ReservationRefused) as exc:
        if str(exc) == "MODEL_STORE_NOT_FOUND":
            typer.echo("PADOS did not find the folder where Ollama keeps this model. Name it with --models-dir.", err=True)
        for line in MEMORY_REFUSED.get(getattr(exc, "code", ""), ()):
            typer.echo(line, err=True)
        raise _refuse(exc) from None


def read_contract(item: ProviderSettings) -> GatewayContract:
    if item.kind != GATEWAY_KIND or item.contract_path is None:
        raise ModelCommandError("PROVIDER_NOT_A_GATEWAY")
    try:
        return load_gateway_contract(item.contract_path)
    except ContractError as exc:
        raise ModelCommandError(str(exc)) from None


def gateway_ceiling(item: ProviderSettings, contract: GatewayContract) -> DataClassification:
    """The lower one of the contract's and the provider entry's level."""
    ceiling = item.max_classification if contract.policy.max_classification.permits(item.max_classification) \
        else contract.policy.max_classification
    if ceiling is DataClassification.RESTRICTED:
        raise ModelCommandError("PROVIDER_RESTRICTED_NEVER_RELEASED")
    return ceiling


def gateway_grant(settings: Settings, ref: str, projects: tuple[str, ...], ceiling: DataClassification) -> NodeRegistration:
    """The adapter runs inside PADOS, so its address is recorded; the gateway's own address is in the contract."""
    return registration(ref, projects, endpoint=f"http://127.0.0.1:{settings.api_port}", node_name="gateway-model", ceiling=ceiling)


def grant_gateway(settings: Settings, ref: str, projects: tuple[str, ...], ceiling: DataClassification,
                  check: Callable[[NodeRegistry], None] = lambda _registry: None) -> NodeRegistration:
    return grant(settings, gateway_grant(settings, ref, projects, ceiling), check)


@model_app.command("authorize-gateway")
def model_authorize_gateway(
    provider_id: ProviderArgument,
    model: Annotated[str, typer.Argument(help="The model name at the gateway.")],
    project: Annotated[list[str], typer.Option("--project", help="A project id. Repeat for more than one.")],
) -> None:
    """Allow AI Chat to send data of the named projects to one model behind an enterprise gateway.

    Such a model cannot be measured here. The data leaves this computer, up to the lower of the contract's and the
    provider entry's classification. An edited contract needs a new authorization."""
    settings = get_settings()
    try:
        item = provider_entry(settings, provider_id)
        contract = read_contract(item)
        projects, ref = _project_ids(project), gateway_model_ref(provider_id, model, contract)
        ceiling = gateway_ceiling(item, contract)
        _show({"authorize": ref, "projects": projects, "highest_classification": ceiling.value,
               "destination": contract.base_url, "measured": False,
               "warning": "The question, the conversation and the chosen documents are sent to this address."})
        word = ref.rsplit(":", 1)[-1][:8]
        confirmed(f"Type {word} to authorize this model: ", word)
        node = grant_gateway(settings, ref, projects, ceiling)
        _show({"authorized": ref, "projects": node.project_ids})
    except _ERRORS as exc:
        raise _refuse(exc) from None
