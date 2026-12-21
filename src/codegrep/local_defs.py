"""Definitions an outline leaves out: the ones declared inside other code.

An outline is a table of contents, so it lists no function declared in a
function's body, in an `if` or `try` block, or in an object literal or callback.
`cg show FILE@name` still has to find one by name, so when the outline has no
match it asks here for every named definition in the file, at any depth, and
places each under the innermost definition around it: `outer.inner`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Final

from codegrep import astgrep, jsonio, ocaml, svelte
from codegrep.jsonio import JsonObject
from codegrep.lines import cached_lines
from codegrep.models import Outline, Symbol, SymbolKind

_FUNCTION: Final = (SymbolKind.FUNCTION, "function")
_CLASS: Final = (SymbolKind.CLASS, "class")
_TYPE: Final = (SymbolKind.TYPE, "type")


def _named(kind: str, field: str = "name") -> str:
    """A node of `kind`, with `$NAME` bound to its `field`."""
    return f"{{kind: {kind}, has: {{field: {field}, pattern: $NAME}}}}"


def _holding(kind: str, name: str, field: str, values: tuple[str, ...]) -> str:
    """A `kind` node that gives the name in its `name` field to a function or class."""
    any_of = ", ".join(f"{{kind: {v}}}" for v in values)
    return (
        f"{{kind: {kind}, all: [{{has: {{field: {name}, pattern: $NAME}}}}, "
        f"{{has: {{field: {field}, any: [{any_of}]}}}}]}}"
    )


def _declarator(kind: str) -> str:
    """A C or C++ `kind` named by the function declarator under its pointer wrappers."""
    return (
        f"{{kind: {kind}, has: {{field: declarator, stopBy: {{kind: function_declarator}}, "
        "kind: function_declarator, has: {field: declarator, pattern: $NAME}}}"
    )


_JS_VALUES: Final = ("arrow_function", "function_expression", "generator_function", "class")
_JS_RULES: Final = (
    (_FUNCTION, _named("function_declaration")),
    (_FUNCTION, _named("generator_function_declaration")),
    (_FUNCTION, _named("method_definition")),
    (_FUNCTION, _holding("variable_declarator", "name", "value", _JS_VALUES)),
    (_FUNCTION, _holding("pair", "key", "value", _JS_VALUES)),
    (_CLASS, _named("class_declaration")),
)
_TS_RULES: Final = (
    *_JS_RULES,
    (_TYPE, _named("interface_declaration")),
    (_TYPE, _named("type_alias_declaration")),
    (_TYPE, _named("enum_declaration")),
)
# C and C++ share these.
_C_RULES: Final = (
    (_FUNCTION, _declarator("function_definition")),
    (_CLASS, "{kind: struct_specifier, has: {field: name, pattern: $NAME}, all: "
             "[{has: {field: body, kind: field_declaration_list}}]}"),
)  # fmt: skip

# ast-grep's language name, lowercased, to the node kinds that define a name.
_RULES: Final[dict[str, tuple[tuple[tuple[SymbolKind, str], str], ...]]] = {
    "typescript": _TS_RULES,
    "tsx": _TS_RULES,
    "javascript": _JS_RULES,
    "python": ((_FUNCTION, _named("function_definition")), (_CLASS, _named("class_definition"))),
    "rust": (
        (_FUNCTION, _named("function_item")),
        (_FUNCTION, _holding("let_declaration", "pattern", "value", ("closure_expression",))),
        (_CLASS, _named("struct_item")),
        (_TYPE, _named("enum_item")),
        (_TYPE, _named("trait_item")),
        (_TYPE, _named("type_item")),
    ),
    "go": (
        (_FUNCTION, _named("function_declaration")),
        (_FUNCTION, "{kind: short_var_declaration, all: [{has: {field: right, has: "
                    "{kind: func_literal}}}], has: {field: left, has: "
                    "{kind: identifier, pattern: $NAME}}}"),
        (_TYPE, _named("type_spec")),
    ),
    "c": _C_RULES,
    "cpp": (
        *_C_RULES,
        (_CLASS, "{kind: class_specifier, has: {field: name, pattern: $NAME}, all: "
                 "[{has: {field: body, kind: field_declaration_list}}]}"),
        (_FUNCTION, _holding("init_declarator", "declarator", "value", ("lambda_expression",))),
    ),
    "java": (
        (_FUNCTION, _named("method_declaration")),
        (_CLASS, _named("class_declaration")),
        (_CLASS, _named("record_declaration")),
        (_TYPE, _named("interface_declaration")),
        (_TYPE, _named("enum_declaration")),
    ),
    "csharp": (
        (_FUNCTION, _named("local_function_statement")),
        (_FUNCTION, _named("method_declaration")),
        (_CLASS, _named("class_declaration")),
        (_CLASS, _named("struct_declaration")),
        (_CLASS, _named("record_declaration")),
        (_TYPE, _named("interface_declaration")),
        (_TYPE, _named("enum_declaration")),
    ),
    "kotlin": (
        (_FUNCTION, "{kind: function_declaration, has: {kind: simple_identifier, pattern: $NAME}}"),
        (_CLASS, "{kind: class_declaration, has: {kind: type_identifier, pattern: $NAME}}"),
        (_CLASS, "{kind: object_declaration, has: {kind: type_identifier, pattern: $NAME}}"),
    ),
    "swift": (
        (_FUNCTION, _named("function_declaration")),
        (_CLASS, _named("class_declaration")),
        (_TYPE, _named("protocol_declaration")),
    ),
    "scala": (
        (_FUNCTION, _named("function_definition")),
        (_CLASS, _named("class_definition")),
        (_CLASS, _named("object_definition")),
        (_TYPE, _named("trait_definition")),
    ),
    "php": (
        (_FUNCTION, _named("function_definition")),
        (_FUNCTION, _named("method_declaration")),
        (_CLASS, _named("class_declaration")),
    ),
    "ruby": (
        (_FUNCTION, _named("method")),
        (_FUNCTION, _named("singleton_method")),
        (_CLASS, _named("class")),
        (_CLASS, _named("module")),
    ),
    "lua": (
        (_FUNCTION, _named("function_declaration")),
    ),
    "haskell": ((_FUNCTION, _named("function")), (_FUNCTION, _named("bind"))),
}  # fmt: skip


def with_local_definitions(outline: Outline) -> Outline:
    """`outline` with every definition it leaves out, under the one around it."""
    listed = {(s.name_line, s.name) for s in outline.flat()}
    found = sorted(
        (s for s in _definitions(outline) if (s.name_line, s.name) not in listed),
        key=lambda s: (s.span.start, -s.span.end, s.name_column),
    )
    symbols = outline.symbols
    for symbol in found:
        symbols = _placed(symbols, symbol)
    return replace(outline, symbols=symbols)


def _placed(symbols: tuple[Symbol, ...], new: Symbol) -> tuple[Symbol, ...]:
    """`symbols` with `new` as a member of the innermost one whose lines hold its own.

    One that shares a single line with `new` is its neighbour, not its parent.
    """
    for n, s in enumerate(symbols):
        holds = s.span.start <= new.span.start and new.span.end <= s.span.end
        if holds and s.span.length > 1:
            inside = replace(s, members=_placed(s.members, new))
            return (*symbols[:n], inside, *symbols[n + 1 :])
    return (*symbols, new)


def _definitions(outline: Outline) -> Sequence[Symbol]:
    """Every named definition in the outlined file, at any depth, unplaced."""
    file = outline.file
    if outline.language == ocaml.LANGUAGE_NAME:
        return ocaml.all_definitions(file)
    if outline.language == svelte.LANGUAGE_NAME:
        component = svelte.parse(file)
        text = astgrep.only_ranges(file, component.scripts)
        return _scanned(file, text, component.script_lang)
    return _scanned(file, astgrep.lf_source(file), outline.language.lower())


def _scanned(file: str, source: str | None, lang: str) -> list[Symbol]:
    if source is None or (rules := _RULES.get(lang)) is None:
        return []
    # One document per rule, so each match says which kind of definition it is.
    documents = "\n---\n".join(
        f"id: '{n}'\nlanguage: {lang}\nrule: {rule}" for n, (_, rule) in enumerate(rules)
    )
    return [_symbol(file, m, rules) for m in astgrep.scan(documents, source)]


def _symbol(
    file: str, match: JsonObject, rules: tuple[tuple[tuple[SymbolKind, str], str], ...]
) -> Symbol:
    kind, raw_kind = rules[int(jsonio.get_str(match, "ruleId"))][0]
    single = jsonio.get_obj(jsonio.get_obj(match, "metaVariables"), "single")
    name = jsonio.get_obj(single, "NAME")
    start = jsonio.get_obj(jsonio.get_obj(name, "range"), "start")
    row, column = jsonio.get_int(start, "line"), jsonio.get_int(start, "column")
    span = astgrep.node_span(jsonio.get_obj(match, "range"))
    lines = cached_lines(file)
    return Symbol(
        name=jsonio.get_str(name, "text"),
        kind=kind,
        raw_kind=raw_kind,
        span=span,
        signature=lines[span.start - 1].strip() if span.start <= len(lines) else "",
        file=file,
        name_line=row + 1,
        name_column=astgrep.lsp_column(file, row, column),
    )
