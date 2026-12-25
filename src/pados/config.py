# SPDX-License-Identifier: AGPL-3.0-only
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, DotEnvSettingsSource, PydanticBaseSettingsSource, SettingsConfigDict

from pados.owner_settings import DEFAULT_FILE, FILE_VARIABLE, stored_values

OPERATIONAL_DATABASE_DEFAULT = "pados_local_runtime"
CORPUS_DATABASE_DEFAULT = "pados_corpus_runtime"
OPERATIONAL_REVISION_DEFAULT = "20261224_0029_library"
CORPUS_REVISION_DEFAULT = "20261224_0022_library"
EXCLUDED_REVISION_DEFAULT = "20260730_0012"
IDENTITY_ALLOWED_ORIGINS_DEFAULT = (
    "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:8088,http://localhost:8088"
)
# An exact browser origin: scheme, host and optional port, lowercase, no path, query, user info or wildcard.
_ORIGIN = re.compile(r"^https?://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
                     r"|\[[0-9a-f:.]+\])(?::[0-9]{1,5})?$")


def parse_allowed_origins(value: str) -> tuple[str, ...]:
    """Parse ``PADOS_IDENTITY_ALLOWED_ORIGINS`` (comma separated) into exact origins; anything else is refused."""
    origins: list[str] = []
    for raw in value.split(","):
        origin = raw.strip()
        if not origin:
            continue
        if origin != origin.lower() or not _ORIGIN.fullmatch(origin):
            raise ValueError("PADOS_IDENTITY_ALLOWED_ORIGINS entries must be exact lowercase http(s) origins")
        if origin not in origins:
            origins.append(origin)
    return tuple(origins)


def artifact_root(settings: "Settings") -> Path:
    """The absolute execution-output root for operator surfaces."""
    return Path(settings.artifact_root).expanduser().resolve()


class OwnerFileSource(PydanticBaseSettingsSource):
    """The settings the owner saved on the settings page (``pados.owner_settings``), between environment and ``.env``."""

    def __init__(self, settings_cls: type[BaseSettings], *others: PydanticBaseSettingsSource) -> None:
        super().__init__(settings_cls)
        self._others = others

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False  # ``__call__`` answers for all fields at once

    def __call__(self) -> dict[str, Any]:
        path = next((found[FILE_VARIABLE] for found in (source() for source in self._others) if FILE_VARIABLE in found),
                    DEFAULT_FILE)
        return dict(stored_values(Path(str(path)).expanduser()))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @classmethod
    def settings_customise_sources(
        cls, settings_cls: type[BaseSettings], init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource, dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        owner = OwnerFileSource(settings_cls, init_settings, env_settings, dotenv_settings)
        if os.environ.get("PADOS_CONFIG_FILE", "").strip():
            # An installation has its own configuration file. A ``.env`` that happens to lie in the current directory
            # belongs to something else and must not change settings.
            dotenv_settings = DotEnvSettingsSource(settings_cls, env_file=os.environ["PADOS_CONFIG_FILE"])
        return init_settings, env_settings, owner, dotenv_settings, file_secret_settings

    env: str = Field(default="local", alias="PADOS_ENV")
    runtime_mode: str = Field(default="native", alias="PADOS_RUNTIME_MODE")
    log_level: str = Field(default="INFO", alias="PADOS_LOG_LEVEL")
    settings_file: str = Field(default=DEFAULT_FILE, alias="PADOS_SETTINGS_FILE")
    # Bounded server logs (operability/logfiles.py). Empty directory: <PADOS_HOME>/logs, else runtime/logs.
    log_dir: str = Field(default="", alias="PADOS_LOG_DIR")
    log_max_bytes: int = Field(default=10 * 1024 * 1024, ge=64 * 1024, le=1024**3, alias="PADOS_LOG_MAX_BYTES")
    log_files: int = Field(default=5, ge=2, le=100, alias="PADOS_LOG_FILES")
    backup_root: str = Field(default="", alias="PADOS_BACKUP_ROOT")  # empty: <PADOS_HOME>/backups, else runtime/backups
    cold_storage_root: str = Field(default="", alias="PADOS_COLD_STORAGE_ROOT")
    # The Obsidian vault project notes are exported to (pados.vault); empty: no folder export, a ZIP still works.
    obsidian_vault: str = Field(default="", alias="PADOS_OBSIDIAN_VAULT")
    obsidian_max_classification: str = Field(default="INTERNAL", alias="PADOS_OBSIDIAN_MAX_CLASSIFICATION")
    db_host: str = Field(default="127.0.0.1", alias="PADOS_DB_HOST")
    db_port: int = Field(default=5432, alias="PADOS_DB_PORT")
    db_name: str = Field(default="pados_p6_7_validation", alias="PADOS_DB_NAME")
    operational_database_name: str = Field(
        default=OPERATIONAL_DATABASE_DEFAULT,
        alias="PADOS_OPERATIONAL_DATABASE_NAME",
    )
    corpus_database_name: str = Field(
        default=CORPUS_DATABASE_DEFAULT,
        alias="PADOS_CORPUS_DATABASE_NAME",
    )
    operational_revision: str = Field(
        default=OPERATIONAL_REVISION_DEFAULT,
        alias="PADOS_OPERATIONAL_REVISION",
    )
    corpus_revision: str = Field(
        default=CORPUS_REVISION_DEFAULT,
        alias="PADOS_CORPUS_REVISION",
    )
    excluded_revision: str = Field(
        default=EXCLUDED_REVISION_DEFAULT,
        alias="PADOS_EXCLUDED_REVISION",
    )
    db_user: str = Field(default="pados", alias="PADOS_DB_USER")
    db_password: str = Field(default="pados_local_password", alias="PADOS_DB_PASSWORD")
    db_echo: bool = Field(default=False, alias="PADOS_DB_ECHO")
    api_host: str = Field(default="127.0.0.1", alias="PADOS_API_HOST")
    api_port: int = Field(default=8088, alias="PADOS_API_PORT")
    ollama_base_url: str = Field(default="http://127.0.0.1:11434", alias="OLLAMA_BASE_URL")
    # Unset means no chat model is configured (RC2 MODEL-1); "mock" must be chosen explicitly and is contract-test only.
    chat_provider: str = Field(default="", alias="PADOS_CHAT_PROVIDER")
    chat_model: str = Field(default="", alias="PADOS_CHAT_MODEL")
    # Measured execution binding of the consumer inference path: the operator ModelCatalog document holding the
    # REGISTERED measured profiles (empty = not configured; local model calls are then refused, never run unbound).
    model_catalog_path: str = Field(default="", alias="PADOS_MODEL_CATALOG")
    # Wall-clock bound of one local model call; recorded in measured-execution evidence (not re-tuned yet).
    local_inference_timeout_seconds: int = Field(
        default=30, ge=1, le=600, alias="PADOS_LOCAL_INFERENCE_TIMEOUT_SECONDS"
    )
    # AI Chat: the wall-clock bound of one whole streamed answer, model loading included.
    chat_timeout_seconds: int = Field(default=180, ge=5, le=1800, alias="PADOS_CHAT_TIMEOUT_SECONDS")
    # The waiting line for model capacity on this machine (pados.runtime_plane.reservations). How many calls may use
    # the GPU at once is PADOS_LOCAL_LLM_CONCURRENCY.
    model_queue_length: int = Field(default=8, ge=1, le=64, alias="PADOS_MODEL_QUEUE_LENGTH")
    model_queue_wait_seconds: int = Field(default=120, ge=1, le=1800, alias="PADOS_MODEL_QUEUE_WAIT_SECONDS")
    fast_provider: str = Field(default="", alias="PADOS_FAST_PROVIDER")
    fast_model: str = Field(default="", alias="PADOS_FAST_MODEL")
    executor_provider: str = Field(default="", alias="PADOS_EXECUTOR_PROVIDER")
    executor_model: str = Field(default="", alias="PADOS_EXECUTOR_MODEL")
    local_llm_concurrency: int = Field(default=1, alias="PADOS_LOCAL_LLM_CONCURRENCY")
    deterministic_workers: int = Field(default=4, alias="PADOS_DETERMINISTIC_WORKERS")
    max_active_worktrees: int = Field(default=2, alias="PADOS_MAX_ACTIVE_WORKTREES")
    control_api_token_hash: str = Field(
        default="85B427ADA27FF59781973AB29E5F90991D5ABA85771991E0B2D4F9169AB08492",
        alias="PADOS_CONTROL_API_TOKEN_HASH",
    )
    control_request_max_bytes: int = Field(default=8192, alias="PADOS_CONTROL_REQUEST_MAX_BYTES")
    # How long an approved WORK_ROUTE approval may authorize new work (RC2 SEC-4); 5 minutes to 7 days.
    approval_ttl_seconds: int = Field(default=86400, ge=300, le=604800, alias="PADOS_APPROVAL_TTL_SECONDS")
    # Runs a person started go on in the server without an open page (pados.step_driver). Off: the page steps them.
    step_driver_enabled: bool = Field(default=True, alias="PADOS_STEP_DRIVER_ENABLED")
    # Schedules ask for their work when it is due (pados.schedules); each time still needs an approval.
    schedules_enabled: bool = Field(default=True, alias="PADOS_SCHEDULES_ENABLED")
    step_driver_workers: int = Field(default=2, ge=1, le=8, alias="PADOS_STEP_DRIVER_WORKERS")
    product_workspace_root: str = Field(default="", alias="PADOS_PRODUCT_WORKSPACE_ROOT")
    product_object_root: str = Field(default="", alias="PADOS_PRODUCT_OBJECT_ROOT")
    # Optional storage policy document (pados.lifecycle.storage_policy: budget, warning fractions, retention windows)
    # read by the Control Center's Resources summary; unset means the documented defaults (no byte budget).
    storage_policy_path: str = Field(default="", alias="PADOS_STORAGE_POLICY")
    # Where worker jobs write handoffs and outputs. Receipts record these paths and verification re-reads them, so
    # operator surfaces resolve it to an absolute path (never relative to whatever directory the server runs in).
    artifact_root: str = Field(default="runtime/artifacts", alias="PADOS_ARTIFACT_ROOT")
    product_database_name: str = Field(default="", alias="PADOS_PRODUCT_DATABASE_NAME")
    # A proof DB for P6.10 acceptance must not implicitly enable the separate Product Loop runtime.
    product_loop_enabled: bool = Field(default=False, alias="PADOS_PRODUCT_LOOP_ENABLED")
    product_loop_provider: str = Field(default="AUTO", alias="PADOS_PRODUCT_LOOP_PROVIDER")
    # Windows only. Lets Codex write its workspace; its commands can then also read this account's files and connect.
    product_loop_codex_unelevated_sandbox: bool = Field(default=False, alias="PADOS_PRODUCT_LOOP_CODEX_UNELEVATED_SANDBOX")
    # RC2 SEC-2: the most sensitive project data the Product Loop may send to a cloud worker. Parsed fail-closed at
    # dispatch; RESTRICTED is never released, whatever is configured. Projects default to ``internal``, so by default
    # only a project explicitly classified PUBLIC is released; raising the ceiling is an operator decision.
    product_loop_cloud_max_classification: str = Field(
        default="PUBLIC", alias="PADOS_PRODUCT_LOOP_CLOUD_MAX_CLASSIFICATION"
    )
    # Optional Enterprise Capability Pack manifest file; unset never affects Core readiness.
    enterprise_config: str = Field(default="", alias="PADOS_ENTERPRISE_CONFIG")
    # Optional Local Compute Node registry; unset never affects Core readiness.
    compute_nodes_config: str = Field(default="", alias="PADOS_COMPUTE_NODES_CONFIG")
    # Owner-only provider setup (pados.providers.setup): connection settings and narrowing policy per AI provider. Never
    # holds a key value; a missing file means no narrowing. Not a catalog and not an authority.
    providers_setup_path: str = Field(default="runtime/local/providers.json", alias="PADOS_PROVIDERS_SETUP")
    # Owner-only folder of MCP clients and servers, skills and external runtimes (pados.extensions.store).
    extensions_dir: str = Field(default="runtime/local/extensions", alias="PADOS_EXTENSIONS_DIR")
    # Owner-only list of the commands a work request may name for a project (pados.work_kinds.project_checks).
    project_checks_path: str = Field(default="runtime/local/project-checks.json", alias="PADOS_PROJECT_CHECKS")
    # Owner-only list of the language servers a work request may name (pados.work_kinds.language_servers).
    language_servers_path: str = Field(default="runtime/local/language-servers.json", alias="PADOS_LANGUAGE_SERVERS")
    # Optional Remote Operations config; unset means remote mode is off.
    remote_config: str = Field(default="", alias="PADOS_REMOTE_CONFIG")
    learning_config: str = Field(default="", alias="PADOS_LEARNING_CONFIG")  # pados.operations.learning_health
    # Optional connectivity probes/projection; unset never affects Core readiness.
    connectivity_config: str = Field(default="", alias="PADOS_CONNECTIVITY_CONFIG")
    # Optional Herdr telemetry adapter; unset never affects Core readiness (telemetry only, no authority).
    herdr_config: str = Field(default="", alias="PADOS_HERDR_CONFIG")
    # Optional machine inventory (references only, never passwords); unset never affects Core readiness.
    machines_config: str = Field(default="", alias="PADOS_MACHINES_CONFIG")
    # Project knowledge (docs/product/KNOWLEDGE_BASE.md). Scanner "clamav:/absolute/path"; unset falls back to the
    # remote configuration's scanner. OCR runs only the Tesseract program named here; nothing is searched for or fetched.
    knowledge_malware_scanner: str = Field(default="", alias="PADOS_KNOWLEDGE_MALWARE_SCANNER")
    knowledge_tesseract_path: str = Field(default="", alias="PADOS_KNOWLEDGE_TESSERACT_PATH")
    knowledge_tesseract_version: str = Field(default="n/a", alias="PADOS_KNOWLEDGE_TESSERACT_VERSION")
    knowledge_tessdata_dir: str = Field(default="", alias="PADOS_KNOWLEDGE_TESSDATA_DIR")
    knowledge_ocr_languages: str = Field(default="eng", pattern=r"^[a-z]{3}(_[a-z]{3,4})?(\+[a-z]{3}(_[a-z]{3,4})?){0,7}$",
                                         alias="PADOS_KNOWLEDGE_OCR_LANGUAGES")
    knowledge_ocr_max_seconds: int = Field(default=1800, ge=60, le=86400, alias="PADOS_KNOWLEDGE_OCR_MAX_SECONDS")  # one scanned PDF
    knowledge_embedding_enabled: bool = Field(default=True, alias="PADOS_KNOWLEDGE_EMBEDDING_ENABLED")
    # Unified Identity & Session phase 1 (docs/identity/UNIFIED_IDENTITY_SESSION_DESIGN.md). Off by default: off, the
    # /identity/v1 routes answer IDENTITY_DISABLED (GET /session reports enabled:false) and session cookies are ignored.
    identity_sessions_enabled: bool = Field(default=False, alias="PADOS_IDENTITY_SESSIONS_ENABLED")
    identity_store_dir: str = Field(default="runtime/local/identity", alias="PADOS_IDENTITY_STORE_DIR")
    identity_session_ttl_seconds: int = Field(
        default=86400, ge=300, le=2592000, alias="PADOS_IDENTITY_SESSION_TTL_SECONDS"
    )
    identity_idle_timeout_seconds: int = Field(
        default=7200, ge=120, le=2592000, alias="PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS"
    )
    identity_cookie_secure: Literal["auto", "always", "never"] = Field(
        default="auto", alias="PADOS_IDENTITY_COOKIE_SECURE"
    )
    identity_allowed_origins: str = Field(
        default=IDENTITY_ALLOWED_ORIGINS_DEFAULT, alias="PADOS_IDENTITY_ALLOWED_ORIGINS"
    )
    # Phase 2 (design §4): OIDC sign-in and PADOS actors. Both unset by default: no provider is offered and every
    # OIDC endpoint answers OIDC_PROVIDER_NOT_CONFIGURED. The OIDC file names environment variables, never secrets.
    identity_oidc_config: str = Field(default="", alias="PADOS_IDENTITY_OIDC_CONFIG")
    identity_actors_config: str = Field(default="", alias="PADOS_IDENTITY_ACTORS_CONFIG")

    @field_validator("identity_cookie_secure", mode="before")
    @classmethod
    def _cookie_policy_lowercase(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("identity_allowed_origins")
    @classmethod
    def _origins_are_exact(cls, value: str) -> str:
        return ",".join(parse_allowed_origins(value))

    @model_validator(mode="after")
    def _idle_within_lifetime(self) -> "Settings":
        if self.identity_idle_timeout_seconds > self.identity_session_ttl_seconds:
            raise ValueError("PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS must not exceed PADOS_IDENTITY_SESSION_TTL_SECONDS")
        return self

    @property
    def identity_origins(self) -> tuple[str, ...]:
        return tuple(self.identity_allowed_origins.split(",")) if self.identity_allowed_origins else ()

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg://{quote(self.db_user, safe='')}:{quote(self.db_password, safe='')}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def safe_database_url(self) -> str:
        return f"postgresql+psycopg://{self.db_user}:***@{self.db_host}:{self.db_port}/{self.db_name}"


@lru_cache
def get_settings() -> Settings:
    return Settings()


PROOF_REVISION_HEAD = "p6_21p_0015"
# The P6.19B proof graph requires exactly this main schema inside the proof DB
# (migrations/p6_19b/env.py). It is fixed history and does not move with the
# operational lane, which continues past it (20260930_0014 memory authority).
PROOF_FORMAL_MAIN_HEADS = ("20260730_0011", "20260808_0013")


def lane_revisions_accepted(settings: Settings, lane: str, revisions: list[str]) -> bool:
    """Return whether a database lane's main ``alembic_version`` rows are an exact accepted set.

    P6.15 separation is an invariant: the operational lane holds exactly its own
    head, the Corpus lane exactly its own head, and the proof lane (a separate
    database) exactly the fixed P6.19B formal main schema its proof graph requires.
    The excluded revision is never accepted on any lane.
    """
    current = sorted(revisions)
    if settings.excluded_revision in current:
        return False
    if lane == "operational":
        return current == [settings.operational_revision]
    if lane == "corpus":
        return current == [settings.corpus_revision]
    if lane == "proof":
        return current == sorted(PROOF_FORMAL_MAIN_HEADS)
    return False


def lane_settings(settings: Settings, database: str) -> Settings:
    """Bind shared connection settings to one lane's database."""
    return settings.model_copy(update={"db_name": database})
