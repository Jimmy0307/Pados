# SPDX-License-Identifier: AGPL-3.0-only
"""Which settings of a ``PADOS-Data`` that came from another place stay (``pados.install.carried_data``).

Each setting that PADOS knows stands in exactly one of four lists, and a test demands it for every new one. A plain value stays when it
has the form that belongs to it. The place of a store is one of the folders that PADOS makes, never the path in the file. What leads to the
database and to the page is written by PADOS. Everything else, also what nobody knows, is left out and named to the person."""
from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

from pados.config import Settings
from pados.install.control_token import HASH_KEY
from pados.install.envfile import LIBPQ_PASSFILE_REF, MANAGED_KEY, PASSFILE_KEY, PASSWORD_REF_KEY, is_managed
from pados.install.local_postgres import HOST, PASSWORD_REF, ROLE

_NUMBER = re.compile(r"\d{1,10}")
_SWITCH = re.compile(r"(?i)true|false|yes|no|on|off|1|0")
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_LANGUAGES = re.compile(r"[A-Za-z_]{2,20}([+,][A-Za-z_]{2,20}){0,9}")
_DATABASE = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_MODEL = re.compile(r"(?![A-Za-z]:[\\/])(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._:/+-]{0,199}")

KEPT: Mapping[str, re.Pattern[str]] = {
    **dict.fromkeys(("PADOS_LOG_MAX_BYTES", "PADOS_LOG_FILES", "PADOS_DB_PORT", "PADOS_API_PORT", "PADOS_LOCAL_INFERENCE_TIMEOUT_SECONDS",
                     "PADOS_CHAT_TIMEOUT_SECONDS", "PADOS_MODEL_QUEUE_LENGTH", "PADOS_MODEL_QUEUE_WAIT_SECONDS", "PADOS_LOCAL_LLM_CONCURRENCY",
                     "PADOS_DETERMINISTIC_WORKERS", "PADOS_MAX_ACTIVE_WORKTREES", "PADOS_CONTROL_REQUEST_MAX_BYTES", "PADOS_APPROVAL_TTL_SECONDS",
                     "PADOS_STEP_DRIVER_WORKERS", "PADOS_KNOWLEDGE_OCR_MAX_SECONDS", "PADOS_IDENTITY_SESSION_TTL_SECONDS",
                     "PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS"), _NUMBER),
    **dict.fromkeys(("PADOS_STEP_DRIVER_ENABLED", "PADOS_SCHEDULES_ENABLED", "PADOS_KNOWLEDGE_EMBEDDING_ENABLED"), _SWITCH),
    **dict.fromkeys(("PADOS_LOG_LEVEL", "PADOS_CHAT_PROVIDER", "PADOS_FAST_PROVIDER", "PADOS_EXECUTOR_PROVIDER", "PADOS_PRODUCT_LOOP_PROVIDER"), _WORD),
    **dict.fromkeys(("PADOS_CHAT_MODEL", "PADOS_FAST_MODEL", "PADOS_EXECUTOR_MODEL"), _MODEL),
    **dict.fromkeys(("PADOS_DB_NAME", "PADOS_OPERATIONAL_DATABASE_NAME", "PADOS_CORPUS_DATABASE_NAME", "PADOS_PRODUCT_DATABASE_NAME"), _DATABASE),
    "PADOS_KNOWLEDGE_OCR_LANGUAGES": _LANGUAGES,
}
FOLDERS: Mapping[str, str] = {"PADOS_PRODUCT_WORKSPACE_ROOT": "workspace", "PADOS_PRODUCT_OBJECT_ROOT": "objects", "PADOS_ARTIFACT_ROOT": "artifacts",
                              "PADOS_CORPUS_RUNTIME_ARTIFACT_ROOT": "corpus"}
_SESSIONS, _ORIGINS, _API_HOST, _DB_HOST, _DB_USER = (
    "PADOS_IDENTITY_SESSIONS_ENABLED", "PADOS_IDENTITY_ALLOWED_ORIGINS", "PADOS_API_HOST", "PADOS_DB_HOST", "PADOS_DB_USER")
WRITTEN = frozenset({"PADOS_ENV", "PADOS_RUNTIME_MODE", _API_HOST, _SESSIONS, _ORIGINS, HASH_KEY, MANAGED_KEY, _DB_HOST, _DB_USER,
                     "PADOS_DB_PASSWORD", PASSWORD_REF_KEY, PASSFILE_KEY})
# Paths, programs, addresses, secrets, and what gives a permission or takes a protection away.
LEFT_OUT = frozenset({
    "OLLAMA_BASE_URL", "PADOS_ARTIFACT_EXCHANGE", "PADOS_BACKUP_ROOT", "PADOS_CLAUDE_CODE", "PADOS_CLI_DEV", "PADOS_CLI_DEV_APP",
    "PADOS_CLI_DEV_PYTHON", "PADOS_CLI_DEV_PYTHONPATH", "PADOS_CODEX_CLI", "PADOS_COLD_STORAGE_ROOT", "PADOS_COMPUTE_NODES_CONFIG",
    "PADOS_CONFIG_FILE", "PADOS_CONNECTIVITY_CONFIG", "PADOS_CORPUS_APPROVED_STAGING_ROOT", "PADOS_CORPUS_AUTHORIZATION_FILE",
    "PADOS_CORPUS_DB_HOST", "PADOS_CORPUS_DB_PORT", "PADOS_CORPUS_MAX_DOCUMENTS", "PADOS_CORPUS_MAX_FILE_BYTES",
    "PADOS_CORPUS_OPERATIONAL_DATABASE", "PADOS_CORPUS_OPERATOR_NAME", "PADOS_CORPUS_PYTHON", "PADOS_CORPUS_REVISION",
    "PADOS_CORPUS_TIMEOUT_SECONDS", "PADOS_CORRELATION_ID", "PADOS_DB_ECHO", "PADOS_DEBUG", "PADOS_ENTERPRISE_CONFIG", "PADOS_EXCLUDED_REVISION", "PADOS_EXTENSIONS_DIR",
    "PADOS_HERDR_CONFIG", "PADOS_HOME", "PADOS_IDENTITY_ACTORS_CONFIG", "PADOS_IDENTITY_COOKIE_SECURE", "PADOS_IDENTITY_OIDC_CONFIG",
    "PADOS_IDENTITY_STORE_DIR", "PADOS_KNOWLEDGE_MALWARE_SCANNER", "PADOS_KNOWLEDGE_TESSDATA_DIR", "PADOS_KNOWLEDGE_TESSERACT_PATH",
    "PADOS_KNOWLEDGE_TESSERACT_VERSION", "PADOS_LANGUAGE_SERVERS", "PADOS_LAUNCHER_EVENT", "PADOS_LEARNING_CONFIG", "PADOS_LOG_DIR",
    "PADOS_MACHINES_CONFIG", "PADOS_MCP_TOKEN", "PADOS_MODEL_API_KEY", "PADOS_MODEL_CATALOG", "PADOS_MODEL_ROOT",
    "PADOS_OBSIDIAN_MAX_CLASSIFICATION", "PADOS_OBSIDIAN_VAULT", "PADOS_OIDC_ENTRA_CLIENT_SECRET", "PADOS_OIDC_GOOGLE_CLIENT_SECRET",
    "PADOS_OPERATIONAL_REVISION", "PADOS_POSTGRES_DIR", "PADOS_PRODUCT_LOOP_CLOUD_MAX_CLASSIFICATION",
    "PADOS_PRODUCT_LOOP_CODEX_UNELEVATED_SANDBOX", "PADOS_PRODUCT_LOOP_ENABLED", "PADOS_PROJECT_CHECKS", "PADOS_PROVIDERS_SETUP",
    "PADOS_REMOTE_CONFIG", "PADOS_REQUEST_ID", "PADOS_RUNTIME_PACKAGE_DIR", "PADOS_SETTINGS_FILE", "PADOS_STORAGE_POLICY"})

_IN_DATA = re.compile(r".*[\\/]data[\\/](workspace|objects|artifacts|corpus|restored-\d{14}((?:[\\/][A-Za-z0-9_-]+)*))")
_OWN_HOSTS = frozenset({"127.0.0.1", "localhost"})
_OWN_REFS = frozenset({"secretref://env/PADOS_DB_PASSWORD", LIBPQ_PASSFILE_REF})
_DEFAULT_PORT = "8088"


def is_plain(name: str, value: str) -> bool:
    form = KEPT.get(name)
    return form is not None and form.fullmatch(value) is not None


def _folder(home: Path, name: str, value: str) -> str | None:
    """The folder of this home that a store has. The path in the file only says which: that of PADOS, or that of a restored backup."""
    found = _IN_DATA.fullmatch(value)
    if found is None:
        return None
    parts = re.split(r"[\\/]", found.group(1))
    place = home.joinpath("data", *parts)
    return str(place) if parts == [FOLDERS[name]] or (parts[0].startswith("restored-") and place.is_dir()) else None


def _origins(port: str) -> str:
    return ",".join(f"http://{host}:{port}" for host in ("127.0.0.1", "localhost"))


def _written(values: Mapping[str, str]) -> dict[str, str]:
    """As the first setup of the portable program writes them (packages/cli/lib/config.js)."""
    port = values.get("PADOS_API_PORT", "")
    result = {"PADOS_ENV": "local", "PADOS_RUNTIME_MODE": "native", _API_HOST: "127.0.0.1", _SESSIONS: "true",
              _ORIGINS: _origins(port if _NUMBER.fullmatch(port) else _DEFAULT_PORT), "PADOS_DB_PASSWORD": ""}
    if is_managed(values):
        return {**result, MANAGED_KEY: "true", _DB_HOST: HOST, _DB_USER: ROLE, PASSWORD_REF_KEY: PASSWORD_REF}
    own = {_DB_HOST: values.get(_DB_HOST) in _OWN_HOSTS, _DB_USER: bool(_WORD.fullmatch(values.get(_DB_USER, ""))),
           PASSWORD_REF_KEY: values.get(PASSWORD_REF_KEY) in _OWN_REFS}  # another name could be that of any secret of the account
    return {**result, **{name: values[name] for name, good in own.items() if good}}


def _is_default(name: str, value: str) -> bool:
    return any(field.alias == name and str(field.default) == value for field in Settings.model_fields.values())


def _same_page(name: str, value: str) -> bool:
    return (name == _API_HOST and value in _OWN_HOSTS) or name == HASH_KEY


def decide(home: Path, values: Mapping[str, str]) -> tuple[dict[str, str], list[str]]:
    """What the new file holds, and the names of the settings that the person has to enter again."""
    kept, left_out, written = {}, [], _written(values)
    for name, value in values.items():
        if name in written or not value or _same_page(name, value):
            if value and name in written and value != written[name] and not _same_page(name, value):
                left_out.append(name)
        elif name in FOLDERS and (place := _folder(home, name, value)) is not None:
            kept[name] = place
        elif is_plain(name, value):
            kept[name] = value
        elif not _is_default(name, value):
            left_out.append(name)
    return {**written, **kept}, sorted(left_out)


__all__ = ["FOLDERS", "KEPT", "LEFT_OUT", "WRITTEN", "decide", "is_plain"]
