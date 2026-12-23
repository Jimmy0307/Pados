# SPDX-License-Identifier: AGPL-3.0-only
"""A closed part of JSON Schema (2020-12) for tool arguments. What it does not know, it refuses.

``check_schema`` refuses a schema with a keyword PADOS cannot enforce, so "the arguments fit" is never said about a
rule that was skipped. ``pattern`` is refused as well: a pattern of a stranger can take unbounded time. ``problems``
names the place and the broken rule, never the value.
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from typing import Any

from pados.extensions.store import ExtensionError

MAX_SCHEMA_BYTES = 64 * 1024
MAX_DEPTH = 24
MAX_PROBLEMS = 10
MAX_STEPS = 20_000
UNSUPPORTED = "MCP_TOOL_SCHEMA_UNSUPPORTED"
_ANNOTATIONS = frozenset({"title", "description", "default", "examples", "$schema", "$comment", "format", "deprecated",
                          "readOnly", "writeOnly", "$id"})
_COUNTS = frozenset({"minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties"})
_NUMBERS = frozenset({"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"})
_RULES = _COUNTS | _NUMBERS | {"type", "enum", "const", "properties", "required", "additionalProperties", "items",
                               "uniqueItems", "anyOf", "oneOf", "allOf", "$ref", "$defs", "definitions"}
_TYPES: Mapping[str, Callable[[Any], bool]] = {
    "object": lambda v: isinstance(v, dict), "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str), "boolean": lambda v: isinstance(v, bool), "null": lambda v: v is None,
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v),
    "integer": lambda v: not isinstance(v, bool) and (isinstance(v, int)
                                                      or (isinstance(v, float) and v.is_integer())),
}


def _refuse() -> ExtensionError:
    return ExtensionError(UNSUPPORTED)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _children(schema: Mapping[str, Any]) -> list[Any]:
    """Every place that must itself be a schema."""
    found: list[Any] = []
    for key in ("properties", "$defs", "definitions"):
        if key in schema:
            if not isinstance(schema[key], dict):
                raise _refuse()
            found += schema[key].values()
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            if not isinstance(schema[key], list) or not schema[key]:
                raise _refuse()
            found += schema[key]
    found += [schema[key] for key in ("items", "additionalProperties") if key in schema]
    return found


def _check_values(schema: Mapping[str, Any], root: Mapping[str, Any]) -> None:
    kinds = schema.get("type")
    names = [kinds] if isinstance(kinds, str) else kinds
    if kinds is not None and (not isinstance(names, list) or not names or any(name not in _TYPES for name in names)):
        raise _refuse()
    if any(key in schema and (not isinstance(schema[key], int) or isinstance(schema[key], bool) or schema[key] < 0)
           for key in _COUNTS) or any(key in schema and not _is_number(schema[key]) for key in _NUMBERS):
        raise _refuse()
    if "enum" in schema and not isinstance(schema["enum"], list):
        raise _refuse()
    if "uniqueItems" in schema and not isinstance(schema["uniqueItems"], bool):
        raise _refuse()
    required = schema.get("required", [])
    if not isinstance(required, list) or any(not isinstance(item, str) for item in required):
        raise _refuse()
    if "$ref" in schema:
        _resolve(schema["$ref"], root)


def _resolve(ref: object, root: Mapping[str, Any]) -> Any:
    """Only ``#/$defs/<name>`` of the same schema: nothing is ever fetched."""
    parts = ref.split("/") if isinstance(ref, str) else []
    if len(parts) != 3 or parts[0] != "#" or parts[1] not in ("$defs", "definitions"):
        raise _refuse()
    group = root.get(parts[1])
    if not isinstance(group, dict) or parts[2] not in group:
        raise _refuse()
    return group[parts[2]]


def _walk(schema: Any, root: Mapping[str, Any], depth: int) -> None:
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict) or depth > MAX_DEPTH or set(schema) - _RULES - _ANNOTATIONS:
        raise _refuse()
    _check_values(schema, root)
    for child in _children(schema):
        _walk(child, root, depth + 1)


def check_schema(schema: Any) -> None:
    """Refuse a tool's input schema that PADOS cannot enforce completely."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise _refuse()
    if len(json.dumps(schema)) > MAX_SCHEMA_BYTES:
        raise _refuse()
    _walk(schema, schema, 0)


def _same(left: Any, right: Any) -> bool:
    """JSON equality: ``1`` is not ``true``, but ``1`` is ``1.0``."""
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right, strict=True))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same(left[key], right[key]) for key in left)
    return bool(left == right)


class _Check:
    def __init__(self, root: Mapping[str, Any]) -> None:
        self._root = root
        self._steps = 0
        self.exhausted = False  # then nothing was decided, also inside an alternative

    def run(self, schema: Any, value: Any, place: str, depth: int) -> list[str]:
        self._steps += 1
        if depth > MAX_DEPTH * 2 or self._steps > MAX_STEPS:
            self.exhausted = True
            return [f"{place}: too deep"]
        if isinstance(schema, bool):
            return [] if schema else [f"{place}: not allowed"]
        found = self._own(schema, value, place)
        if "$ref" in schema:
            found += self.run(_resolve(schema["$ref"], self._root), value, place, depth + 1)
        found += self._combined(schema, value, place, depth)
        if isinstance(value, dict):
            found += self._object(schema, value, place, depth)
        elif isinstance(value, list):
            found += self._array(schema, value, place, depth)
        return found[:MAX_PROBLEMS]

    @staticmethod
    def _own(schema: Mapping[str, Any], value: Any, place: str) -> list[str]:
        kinds = schema.get("type")
        names = [kinds] if isinstance(kinds, str) else kinds
        if names and not any(_TYPES[name](value) for name in names):
            return [f"{place}: type must be {' or '.join(names)}"]
        found = []
        if "enum" in schema and not any(_same(value, item) for item in schema["enum"]):
            found.append(f"{place}: not one of the allowed values")
        if "const" in schema and not _same(value, schema["const"]):
            found.append(f"{place}: not the required value")
        if isinstance(value, str | list | dict):
            kind = "Length" if isinstance(value, str) else "Items" if isinstance(value, list) else "Properties"
            if len(value) < schema.get(f"min{kind}", 0) or len(value) > schema.get(f"max{kind}", math.inf):
                found.append(f"{place}: size out of range")
        elif _is_number(value) and (
                value < schema.get("minimum", -math.inf) or value > schema.get("maximum", math.inf)
                or ("exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"])
                or ("exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"])):
            found.append(f"{place}: number out of range")
        return found

    def _combined(self, schema: Mapping[str, Any], value: Any, place: str, depth: int) -> list[str]:
        found: list[str] = []
        for part in schema.get("allOf", []):
            found += self.run(part, value, place, depth + 1)
        for key in ("anyOf", "oneOf"):
            if key in schema:
                fitting = sum(not self.run(part, value, place, depth + 1) for part in schema[key])
                if fitting == 0 or (key == "oneOf" and fitting != 1):
                    found.append(f"{place}: fits none of the alternatives" if fitting == 0
                                 else f"{place}: fits more than one alternative")
        return found

    def _object(self, schema: Mapping[str, Any], value: Mapping[str, Any], place: str, depth: int) -> list[str]:
        known = schema.get("properties", {})
        found = [f"{place}.{name}: required" for name in schema.get("required", []) if name not in value]
        for name, item in value.items():
            if name in known:
                found += self.run(known[name], item, f"{place}.{name}", depth + 1)
            elif schema.get("additionalProperties", True) is not True:
                # The name was typed by the caller, so it is not repeated.
                found += self.run(schema["additionalProperties"], item, f"{place}.(other)", depth + 1)
        return found

    def _array(self, schema: Mapping[str, Any], value: list[Any], place: str, depth: int) -> list[str]:
        found: list[str] = []
        if schema.get("uniqueItems") is True:
            seen = [json.dumps(item, sort_keys=True) for item in value]
            if len(set(seen)) != len(seen):
                found.append(f"{place}: items must differ")
        if "items" in schema:
            for index, item in enumerate(value):
                found += self.run(schema["items"], item, f"{place}[{index}]", depth + 1)
                if len(found) >= MAX_PROBLEMS:
                    break
        return found


def problems(schema: Mapping[str, Any], value: Any) -> list[str]:
    """Why ``value`` does not fit a schema that ``check_schema`` accepted; empty when it fits."""
    check = _Check(schema)
    found = check.run(schema, value, "arguments", 0)
    return found or (["arguments: too deep"] if check.exhausted else [])
