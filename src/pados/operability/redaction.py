# SPDX-License-Identifier: AGPL-3.0-only
"""The one place that takes secrets out of what PADOS shows about itself: logs, errors, metric labels, diagnostics.

``redact_text`` replaces the secret and keeps the words around it. Whatever the stricter detector of model context
(``pados.execution.context.redact``) still finds afterwards makes the whole text disappear, so this module never lets
through what that one would stop. ``redact_value`` also goes by the name of a field: a value under ``passphrase`` is
hidden whatever it looks like. Neither replaces the rule that code does not log secrets in the first place.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, MutableMapping, Set
from typing import Any

from pados.execution.context import redact as context_redact

REDACTED = "[REDACTED]"
TRUNCATED = "[TRUNCATED]"
MAX_TEXT = 64 * 1024
_MAX_DEPTH = 12
_MAX_ITEMS = 1000

_NAMES = (r"pg_?pass(?:word)?|mysql_?pwd|pados_?(?:session|actor|oidc_?preauth)|sessionid|api_?key|secret(?:_?key)?|client_?secret|access_?key|private_?key|pass(?:word|wd|phrase)|pwd|token|authorization"
          r"|cookie|credentials?|recovery_?key|pairing_?code|step_?up_?code|verification_?code|one_?time_?(?:code|password)"
          r"|otp|code_?verifier|assertion|database_?url|dsn")
_SECRET_NAME = re.compile(rf"(?:^|_)(?:{_NAMES})$")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")

_LINE_HEADERS = re.compile(r"\b((?:proxy-)?authorization|set-cookie|cookie)(\\?[\"']?\s{0,8}[:=]\s{0,8}+\\?[\"']?+)"
                           r"(?!\[REDACTED\])[^\r\n\"'\\]{1,8192}", re.IGNORECASE)
_ASSIGNMENT = re.compile(
    r"(?<![A-Za-z0-9])((?:[A-Za-z0-9]{1,32}[_-]){0,4}(?:" + _NAMES.replace("_?", "[_-]?") + r"))(?![A-Za-z0-9_])"
    r"(\\?[\"']?\s{0,16}[:=]\s{0,16})(?:\\?\"((?:[^\"\\\r\n]|\\[^\"\r\n]){1,8192})(?=\\?\"|$)|'([^'\r\n]{1,8192})'"
    r"|(?!(?:true|false|null|none|secretref:)(?![A-Za-z0-9])|\[REDACTED\])(?:[^\s\"',;&{}\[\]()<>\\]"
    # Punctuation inside a value belongs to it, unless the text around it goes on: a space, a quote or another name=.
    r"|[,;&{}\[\]()<>](?![\s\"'\\]|[A-Za-z0-9_.-]{1,64}=|$)){1,8192})", re.IGNORECASE)
_OPTION = re.compile(r"(?<![A-Za-z0-9-])(--(?:[a-z0-9]{1,32}-){0,4}(?:" + _NAMES.replace("_?", "-?")
                     + r")\s{1,16})(?!-|\[REDACTED\])(?:\"[^\"\r\n]{1,8192}\"|'[^'\r\n]{1,8192}'|[^\s\"']{1,8192})", re.IGNORECASE)
_PEM = re.compile(r"-----BEGIN[A-Z0-9 ]{0,40}PRIVATE KEY-----(?:(?!-----END)[\s\S]){0,20000}(?:-----END[A-Z0-9 ]{0,40}-----)?")
# A password with / or @ in it, up to the last @. Digits and a slash after the colon are a port, not a password.
_USER_PASSWORD = re.compile(r"(://)[^\s/@:\"']{0,256}:(?!\d{1,5}(?:[/?#\s]|$))[^\s\"']{1,512}@")
_USERINFO = re.compile(r"(://)[^\s/@\"']{1,512}@")
# Parameters that carry a credential or a one-time code in the address of a sign-in or of a signed link.
_QUERY = re.compile(r"([?&](?:code|state|sig|signature|key|ticket|x-amz-signature|x-amz-credential)=)[^\s&#\"'\\]{1,8192}",
                    re.IGNORECASE)
_SHAPES = re.compile(
    r"(?i:bearer|basic)\s{1,16}(?=[A-Za-z0-9._~+/=-]{8})[A-Za-z0-9._~+/=-]{8,8192}"
    r"|(?<![A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{8,512}|gh[pousr]_[A-Za-z0-9]{8,512}|github_pat_[A-Za-z0-9_]{16,512}"
    r"|xox[a-z]-[A-Za-z0-9-]{8,512}|eyJ[A-Za-z0-9_-]{8,8192}\.[A-Za-z0-9_-]{8,8192}\.[A-Za-z0-9_-]{0,8192})"
    r"|(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{12,16}(?![A-Z0-9])")


def is_secret_name(name: object) -> bool:
    return _SECRET_NAME.search(_CAMEL.sub("_", str(name)).replace("-", "_").lower()) is not None


def redact_text(text: str) -> str:
    """The text without secrets. Text longer than ``MAX_TEXT`` is cut first, which bounds the work."""
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + TRUNCATED
    result = _PEM.sub(REDACTED, text)
    result = _USERINFO.sub(rf"\1{REDACTED}@", _USER_PASSWORD.sub(rf"\1{REDACTED}@", result))
    result = _LINE_HEADERS.sub(rf"\1\2{REDACTED}", result)
    result = _QUERY.sub(rf"\1{REDACTED}", result)
    result = _ASSIGNMENT.sub(rf"\1\2{REDACTED}", result)
    result = _OPTION.sub(rf"\1{REDACTED}", result)
    result = _SHAPES.sub(REDACTED, result)
    return REDACTED if context_redact(result) != result else result


def holds_secret(text: str) -> bool:
    return redact_text(text) != text


def redact_value(value: Any, *, name: object = "", depth: int = 0) -> Any:
    """A copy of a nested structure without secrets. Unknown objects become their redacted text."""
    if value is None or isinstance(value, bool):
        return value
    if is_secret_name(name):
        return REDACTED
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, (bytes, bytearray)):
        return redact_text(bytes(value).decode("utf-8", errors="replace"))
    if depth >= _MAX_DEPTH:
        return TRUNCATED
    if isinstance(value, Mapping):
        return _mapping(value, depth)
    if isinstance(value, (list, tuple, Set)):
        return _sequence(value, depth)
    return redact_exception(value) if isinstance(value, BaseException) else redact_text(str(value))


def _mapping(value: Mapping[Any, Any], depth: int) -> dict[Any, Any]:
    items = list(value.items())[:_MAX_ITEMS]
    # {"name": "Authorization", "value": ...} and {"loc": ["body", "passphrase"], "input": ...} name their secret inside.
    named = value.get("name", value.get("key", value.get("header")))
    location = value.get("loc")
    if isinstance(location, (list, tuple)):
        named = next((part for part in location if is_secret_name(part)), named)
    hidden = {"value", "input"} if isinstance(named, str) and is_secret_name(named) else set()
    return {(redact_text(key) if isinstance(key, str) else key):
            REDACTED if key in hidden and item is not None else redact_value(item, name=key, depth=depth + 1)
            for key, item in items}


def _sequence(value: list[Any] | tuple[Any, ...] | Set[Any], depth: int) -> list[Any]:
    items = list(value)[:_MAX_ITEMS]
    if len(items) == 2 and isinstance(items[0], (str, bytes)):  # a header as a pair
        name = items[0].decode("latin-1") if isinstance(items[0], bytes) else items[0]
        if is_secret_name(name):
            return [name, REDACTED]
    return [redact_value(item, depth=depth + 1) for item in items]


def redact_exception(error: BaseException) -> str:
    """Type and message of an exception and of its causes, redacted; no stack and no local values."""
    parts, seen, current = list[str](), set[int](), error
    while id(current) not in seen and len(parts) < 5:
        seen.add(id(current))
        parts.append(f"{type(current).__name__}: {redact_text(str(current))}")
        following = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
        if following is None:
            break
        current = following
    return " <- ".join(parts)


def redact_event(_logger: Any, _method: str, event: MutableMapping[str, Any]) -> dict[str, Any]:
    """The structlog processor, placed last before rendering."""
    return {str(key): redact_value(value, name=key) for key, value in event.items()}
