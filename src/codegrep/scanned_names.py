"""Top-level names that ast-grep's outline cannot list, read with `ast-grep scan`.

The outline takes one item from a declaration and skips whatever else is inside
it. So no outline rule can list the later names of a Go `type (...)` group or
of `local a, b`, nor a Kotlin or Swift property beside the function or class its
value declares. Each language here says which nodes declare and which nodes are
the names, and every name the outline lacks is added to its items.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Final, NamedTuple

from codegrep import jsonio
from codegrep.jsonio import JsonObject, JsonValue

type Scan = Callable[[str, str], list[JsonObject]]
# Whether a name is visible outside its file, from its rule, itself and its declaration.
type Exported = Callable[[str, str, str], bool]

_DECLARATION: Final = "declaration"


class _Language(NamedTuple):
    lang: str
    declarations: tuple[str, ...]
    # (symbol type, rule matching a name node); a symbol type may repeat.
    names: tuple[tuple[str, str], ...]
    exported: Exported
    # A name assigned again is no second definition (Lua's `X = 2`), and `_` is none.
    assigned: bool = False
    # Symbol types spanning their name alone: the names of one Go `var` spec can
    # run over thirty lines, and reading one should not print them all.
    by_name: frozenset[str] = frozenset()


def _go_declaration(kind: str) -> str:
    return (
        f"{{kind: {kind}, any: [{{inside: {{kind: var_declaration, inside: {{kind: source_file}}}}}}, "
        "{inside: {kind: type_declaration, inside: {kind: source_file}}}, {inside: {kind: "
        "var_spec_list, inside: {kind: var_declaration, inside: {kind: source_file}}}}]}"
    )


def _go_type_name(spec: str) -> str:
    return f"{{kind: type_identifier, inside: {{field: name, {spec[1:]}}}"


def _go_spec(kind: str, extra: str = "") -> str:
    return (
        f"{{kind: {kind}, {extra}inside: {{kind: type_declaration, "
        "inside: {kind: source_file}}}"
    )


_INTERFACE: Final = "{has: {field: type, kind: interface_type}}"
_PROPERTY: Final = "{kind: property_declaration, inside: {kind: source_file}}"
_LUA_ASSIGNMENT: Final = "{kind: assignment_statement, inside: {kind: chunk}}"
_LUA_LOCAL: Final = "{kind: variable_declaration, inside: {kind: chunk}}"
_PRIVATE: Final = re.compile(r"^[^={]*\b(?:private|fileprivate)\b")


def _lua_name(holder: str) -> str:
    return f"{{kind: identifier, inside: {{kind: variable_list, inside: {holder}}}}}"


def _capitalised(_rule: str, name: str, _declaration: str) -> bool:
    return name[:1].isupper()


def _global(rule: str, _name: str, _declaration: str) -> bool:
    return rule == "2"


def _public(_rule: str, _name: str, declaration: str) -> bool:
    return _PRIVATE.match(declaration) is None


_LANGUAGES: Final[dict[str, _Language]] = {
    "Go": _Language(
        "go",
        tuple(map(_go_declaration, ("type_spec", "type_alias", "var_spec"))),
        (
            ("interface", _go_type_name(_go_spec("type_spec", f"all: [{_INTERFACE}], "))),
            ("struct", _go_type_name(_go_spec("type_spec", f"not: {_INTERFACE}, "))),
            ("typeParameter", _go_type_name(_go_spec("type_alias"))),
            ("variable", f"{{kind: identifier, inside: {_go_declaration('var_spec')}}}"),
        ),
        _capitalised,
        by_name=frozenset({"variable"}),
    ),
    "Kotlin": _Language(
        "kotlin",
        (_PROPERTY,),
        (
            (
                "variable",
                "{kind: simple_identifier, inside: {kind: variable_declaration, any: ["
                f"{{inside: {_PROPERTY}}}, "
                f"{{inside: {{kind: multi_variable_declaration, inside: {_PROPERTY}}}}}]}}}}",
            ),
        ),
        _public,
    ),
    "Swift": _Language(
        "swift",
        (_PROPERTY,),
        (
            (
                "variable",
                "{kind: simple_identifier, inside: {kind: pattern, any: ["
                f"{{inside: {_PROPERTY}}}, {{inside: {{kind: pattern, inside: {_PROPERTY}}}}}]}}}}",
            ),
        ),
        _public,
    ),
    "Lua": _Language(
        "lua",
        (_LUA_LOCAL, _LUA_ASSIGNMENT),
        (
            (
                "variable",
                _lua_name(f"{{kind: assignment_statement, inside: {_LUA_LOCAL}}}"),
            ),
            ("variable", _lua_name(_LUA_LOCAL)),
            # A global, by the id `global`.
            ("variable", _lua_name(_LUA_ASSIGNMENT)),
        ),
        _global,
        assigned=True,
    ),
}


def supported(language: str) -> bool:
    return language in _LANGUAGES


def with_names(
    items: list[JsonValue], language: str, source: str, scan: Scan, *, exported_only: bool
) -> list[JsonValue]:
    """`items` with the top-level names of `source` they lack, each listed once;
    only the exported ones for a directory's view, which lists no others."""
    spec = _LANGUAGES[language]
    declarations, names = _matches(spec, source, scan)
    if spec.assigned:
        items = _without_reassignments(items, source.split("\n"))
    listed = {jsonio.get_str(jsonio.obj(i), "name") for i in items} | {"_"}
    # Placed by where each name is: two of one statement share its start.
    added: list[tuple[int, JsonValue]] = []
    for match in names:
        name = jsonio.get_str(match, "text")
        if name in listed or (declaration := _enclosing(declarations, match)) is None:
            continue
        item = _item(spec, match, declaration)
        if not exported_only or jsonio.get_bool(item, "isExported"):
            listed.add(name)
            added.append((_start(match), item))
    placed = [*((_start(jsonio.obj(i)), i) for i in items), *added]
    return [item for _, item in sorted(placed, key=lambda p: p[0])]


def _without_reassignments(items: list[JsonValue], lines: list[str]) -> list[JsonValue]:
    """`items` without `_` and without a global assigned again; a second `local` of
    a name is a new variable and stays."""
    seen: set[str] = set()
    kept: list[JsonValue] = []
    for item in map(jsonio.obj, items):
        name = jsonio.get_str(item, "name")
        row = jsonio.get_int(jsonio.get_obj(jsonio.get_obj(item, "range"), "start"), "line")
        again = name in seen and jsonio.get_str(item, "symbolType") == "variable"
        if name != "_" and (not again or lines[row].lstrip().startswith("local ")):
            kept.append(item)
        seen.add(name)
    return kept


def _matches(spec: _Language, source: str, scan: Scan) -> tuple[list[JsonObject], list[JsonObject]]:
    """The declarations in `source`, and the name nodes in file order."""
    rules = (
        *((f"{_DECLARATION}-{n}", rule) for n, rule in enumerate(spec.declarations)),
        *((str(n), rule) for n, (_, rule) in enumerate(spec.names)),
    )
    documents = (f"id: '{i}'\nlanguage: {spec.lang}\nrule: {rule}" for i, rule in rules)
    matches = scan("\n---\n".join(documents), source)
    declarations = [m for m in matches if _id(m).startswith(_DECLARATION)]
    names = [m for m in matches if not _id(m).startswith(_DECLARATION)]
    return declarations, sorted(names, key=_start)


def _item(spec: _Language, match: JsonObject, declaration: JsonObject) -> JsonObject:
    """An outline item for the name `match`, spanning its `declaration`."""
    name = jsonio.get_str(match, "text")
    text = jsonio.get_str(declaration, "text")
    symbol_type = spec.names[int(_id(match))][0]
    return {
        "name": name,
        "symbolType": symbol_type,
        "range": jsonio.get_obj(match if symbol_type in spec.by_name else declaration, "range"),
        "signature": text.partition("\n")[0].strip(),
        "isExported": spec.exported(_id(match), name, text),
        "members": [],
    }


def _id(match: JsonObject) -> str:
    return jsonio.get_str(match, "ruleId")


def _offset(match: JsonObject, end: str) -> int:
    return jsonio.get_int(jsonio.get_obj(jsonio.get_obj(match, "range"), "byteOffset"), end)


def _start(match: JsonObject) -> int:
    return _offset(match, "start")


def _enclosing(declarations: list[JsonObject], name: JsonObject) -> JsonObject | None:
    """The smallest declaration around `name`."""
    around = [
        d
        for d in declarations
        if _start(d) <= _start(name) and _offset(name, "end") <= _offset(d, "end")
    ]
    return min(around, key=lambda d: _offset(d, "end") - _start(d), default=None)
