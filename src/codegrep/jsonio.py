"""Typed accessors for the JSON that ast-grep and ripgrep emit.

Both binaries are external boundaries, so their output is `object` until proven
otherwise. Rather than scattering `isinstance(..., dict)` plus casts through
every parser, the shape check lives here once as a `TypeIs` guard and the
accessors narrow on the way out. That keeps pyright in strict mode without a
single `Any` or `type: ignore` at the call sites.
"""

from __future__ import annotations

import json
from typing import TypeIs

type JsonValue = str | int | float | bool | list["JsonValue"] | dict[str, "JsonValue"] | None
type JsonObject = dict[str, JsonValue]


def is_object(value: JsonValue) -> TypeIs[JsonObject]:
    return isinstance(value, dict)


def is_array(value: JsonValue) -> TypeIs[list[JsonValue]]:
    return isinstance(value, list)


def loads(text: str) -> JsonValue:
    """Parse JSON into the closed `JsonValue` union rather than `Any`."""
    parsed: object = json.loads(text)
    return parsed  # pyright: ignore[reportReturnType]  -- json.loads is Any by construction


def obj(value: JsonValue) -> JsonObject:
    """`value` as an object, or an empty one. Never raises: a malformed record
    should degrade to "no fields", not abort a whole search."""
    return value if is_object(value) else {}


def array(value: JsonValue) -> list[JsonValue]:
    return value if is_array(value) else []


def get_obj(source: JsonObject, key: str) -> JsonObject:
    return obj(source.get(key))


def get_array(source: JsonObject, key: str) -> list[JsonValue]:
    return array(source.get(key))


def get_str(source: JsonObject, key: str, default: str = "") -> str:
    value = source.get(key)
    return value if isinstance(value, str) else default


def get_int(source: JsonObject, key: str, default: int = 0) -> int:
    value = source.get(key)
    # bool is an int subclass; excluded so `true` never reads as 1.
    if isinstance(value, bool):
        return default
    return value if isinstance(value, int) else default


def get_bool(source: JsonObject, key: str, *, default: bool = False) -> bool:
    value = source.get(key)
    return value if isinstance(value, bool) else default
