from __future__ import annotations

from typing import Any

import pytest

from pados.extensions.json_schema import check_schema, problems
from pados.extensions.store import ExtensionError

OBJECT: dict[str, Any] = {"type": "object"}


def obj(**properties: Any) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "additionalProperties": False}


@pytest.mark.parametrize("schema", [
    None, [], True, {}, {"type": "string"}, {"type": "object", "patternProperties": {}},
    obj(a={"type": "string", "pattern": "(a+)+$"}), obj(a={"not": {}}), obj(a={"type": "whatever"}),
    obj(a={"$ref": "https://example.com/x"}), obj(a={"$ref": "#/$defs/missing"}), obj(a={"minLength": -1}),
    obj(a={"minLength": True}), obj(a={"enum": "ab"}), obj(a={"anyOf": []}), {"type": "object", "properties": []},
    {"type": "object", "required": [1]}, obj(a={"description": "x" * 70_000}), obj(a={"type": []}),
], ids=range(19))
def test_what_cannot_be_enforced_is_refused(schema: Any) -> None:
    with pytest.raises(ExtensionError) as caught:
        check_schema(schema)
    assert caught.value.code == "MCP_TOOL_SCHEMA_UNSUPPORTED"


@pytest.mark.parametrize(("part", "good", "bad"), [
    ({"type": "string", "minLength": 2, "maxLength": 3}, "ab", "a"), ({"type": "integer"}, 1.0, 1.5),
    ({"type": "integer"}, 3, True), ({"type": "number", "minimum": 1, "exclusiveMaximum": 2}, 1, 2),
    ({"type": "number", "exclusiveMinimum": 1}, 1.1, 1), ({"type": ["string", "null"]}, None, 1), ({"enum": [1, "a"]}, 1.0, True),
    ({"const": {"a": [1]}}, {"a": [1]}, {"a": [2]}), ({"type": "array", "items": {"type": "string"}, "maxItems": 2}, ["a"], [1]),
    ({"type": "array", "uniqueItems": True}, [1, 2], [1, 1]), ({"anyOf": [{"type": "string"}, {"type": "null"}]}, None, 4),
    ({"oneOf": [{"type": "integer"}, {"type": "number"}]}, 1.5, 1), ({"allOf": [{"minimum": 1}, {"maximum": 2}]}, 2, 3),
    (obj(b={"type": "boolean"}), {"b": False}, {"c": 1}), ({"$ref": "#/$defs/name"}, "x", ""), (False, None, None),
])
def test_values(part: Any, good: Any, bad: Any) -> None:
    schema = {**obj(a=part), "required": ["a"], "$defs": {"name": {"type": "string", "minLength": 1}}}
    check_schema(schema)
    if part is not False:
        assert problems(schema, {"a": good}) == []
    assert problems(schema, {"a": bad}) and problems(schema, {}) == ["arguments.a: required"]


def test_a_problem_never_repeats_what_was_typed() -> None:
    found = problems(obj(a={"type": "string"}), {"a": 1, "hunter2": "hunter2"})
    assert len(found) == 2 and "hunter2" not in " ".join(found)


def test_a_schema_that_refers_to_itself_ends() -> None:
    loop = {"anyOf": [{"$ref": "#/$defs/loop"}, {"$ref": "#/$defs/loop"}]}
    schema = {**obj(a={"$ref": "#/$defs/loop"}), "$defs": {"loop": loop}}
    check_schema(schema)
    assert problems(schema, {"a": 1})
