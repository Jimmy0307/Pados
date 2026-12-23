# SPDX-License-Identifier: AGPL-3.0-only
"""The seven integrations: what each was tested with, its runbook, its acceptance command and its templates.

A label is a statement about this version, made when the evidence it names passed. It changes here, in review, together
with that evidence; no page, setting or acceptance run changes it. ``tests/external_integrations/test_catalog.py``
checks that every piece of evidence exists.
"""
from __future__ import annotations

from typing import Final

from pados.external_integrations import templates
from pados.external_integrations.model import Integration, Label

RUNBOOK: Final = "docs/operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md"
_SCRIPT = "python scripts/acceptance/external_acceptance.py"
_OIDC_NEGATIVE = "tests/identity/oidc/test_oidc_flow.py::test_invalid_claims_are_refused"

INTEGRATIONS: Final[tuple[Integration, ...]] = (
    Integration(
        "entra", Label.SIMULATED_PASS,
        ("tests/identity/oidc/test_oidc_flow.py::test_entra_pinned_tenant_sign_in_issues_an_oidc_actor_session",
         _OIDC_NEGATIVE),
        "docs/identity/OIDC_SETUP.md", f"{_SCRIPT} oidc --provider entra",
        templates.sign_in("entra", templates.ENTRA_VARIABLE),
        templates.fields("tenant", "client_id", "origin", "config_folder", "actor_id", "subject", "project_id")),
    Integration(
        "google", Label.SIMULATED_PASS,
        ("tests/identity/oidc/test_oidc_flow.py::test_google_preset_sign_in", _OIDC_NEGATIVE),
        "docs/identity/OIDC_SETUP.md", f"{_SCRIPT} oidc --provider google",
        templates.sign_in("google", templates.GOOGLE_VARIABLE),
        templates.fields("client_id", "origin", "config_folder", "actor_id", "subject", "project_id")),
    Integration(
        "gateway", Label.SIMULATED_PASS,
        ("scripts/dogfood/gateway_simulated_e2e.py", "tests/compute_node/test_gateway_adapter.py"),
        "docs/local-compute/ENTERPRISE_GATEWAY_LIVE_ACCEPTANCE.md", f"{_SCRIPT} gateway --provider company-gateway --model MODEL",
        templates.GATEWAY,
        templates.fields("base_url", "health_path", "models_route", "models_path", "id_field", "chat_route", "text_path"),
        edited_on="providers"),
    Integration(
        "webauthn", Label.SIMULATED_PASS,
        ("tests/integration/test_final_convergence_product_loop_postgres.py",
         "tests/remote/test_approval_step_up.py::test_presence_failures_are_denied_and_burn_the_challenge"),
        "docs/remote/REMOTE_OPERATIONS_V1.md", f"{_SCRIPT} webauthn --authenticator physical --device-make MAKE --device-model MODEL",
        templates.WEBAUTHN, templates.fields("bind_host", "remote_folder", "actor_id", "project_id", "rp_id",
                                             "config_folder")),
    Integration(
        "clamav", Label.ADAPTER_READY,
        ("tests/remote/test_malware_scanner.py::test_the_verdict_decides_the_state",
         "tests/remote/test_malware_scanner.py::test_a_scan_without_a_verdict_stores_nothing"),
        "docs/remote/FILE_STAGING_AND_BULK_TRANSFER.md", f"{_SCRIPT} clamav",
        templates.CLAMAV, templates.fields("scanner_program")),
    Integration(
        "corpus", Label.SIMULATED_PASS, ("scripts/benchmarks/knowledge_retrieval_benchmark.py",),
        "docs/product/KNOWLEDGE_BASE.md",
        f"{_SCRIPT} corpus --folder FOLDER --questions questions.json --database-url URL", templates.CORPUS),
    Integration(
        "api_provider", Label.SIMULATED_PASS,
        ("tests/external_integrations/test_acceptance_services.py::test_an_openai_format_stand_in_is_only_simulated",
         "tests/compute_node/test_gateway_contract.py"),
        RUNBOOK, f"{_SCRIPT} api-provider --provider model-api --model MODEL",
        templates.API_PROVIDER, templates.fields("base_url"), edited_on="providers"),
)
