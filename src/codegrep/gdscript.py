"""Outline GDScript (Godot's `.gd`) with tree-sitter-gdscript.

ast-grep has no GDScript grammar, and the wheel's compiled grammar does not
export the symbol ast-grep's `customLanguages` loads, so `.gd` files are parsed
here with py-tree-sitter instead. Only outlines come from this module: `cg ast`
still needs ast-grep and refuses GDScript.

A script is itself a class, so its top-level declarations are listed as they
appear (`class_name`, signals, enums, constants, variables, functions) and an
inner `class` lists its own as members. An anonymous `enum { A, B }` adds its
names as constants of the script, which is how GDScript exposes them.
"""

from __future__ import annotations

import functools
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Final, NamedTuple

import tree_sitter_gdscript
from tree_sitter import Language, Node, Parser

from codegrep.models import Outline, Span, Symbol, SymbolKind

EXTENSIONS: Final = frozenset({".gd"})
LANG: Final = "gdscript"
LANGUAGE_NAME: Final = "GDScript"


class _Kind(NamedTuple):
    kind: SymbolKind
    raw: str


# tree-sitter node type -> how it is listed. Functions are `method`s inside an
# inner class and `function`s at the top of a script, as Python's are.
_DECLARATIONS: Final[dict[str, _Kind]] = {
    "class_name_statement": _Kind(SymbolKind.CLASS, "class"),
    "class_definition": _Kind(SymbolKind.CLASS, "class"),
    "signal_statement": _Kind(SymbolKind.OTHER, "signal"),
    "enum_definition": _Kind(SymbolKind.TYPE, "enum"),
    "const_statement": _Kind(SymbolKind.CONSTANT, "constant"),
    "variable_statement": _Kind(SymbolKind.VARIABLE, "variable"),
    "function_definition": _Kind(SymbolKind.FUNCTION, "function"),
    "constructor_definition": _Kind(SymbolKind.FUNCTION, "function"),
}
_MEMBER_RAW: Final[dict[str, _Kind]] = {
    "function": _Kind(SymbolKind.METHOD, "method"),
    "variable": _Kind(SymbolKind.FIELD, "field"),
}
_ENUMERATOR: Final = _Kind(SymbolKind.FIELD, "enumMember")
_UNNAMED_ENUMERATOR: Final = _Kind(SymbolKind.CONSTANT, "constant")


@functools.cache
def _parser() -> Parser:
    return Parser(Language(tree_sitter_gdscript.language()))


def is_gdscript(path: str, lang: str | None = None) -> bool:
    """Whether `path` is outlined here: named `--lang gdscript`, or a `.gd` with no `--lang`."""
    if lang is not None:
        return lang == LANG
    return Path(path).suffix.lower() in EXTENSIONS


def outline(path: str, *, members: bool = True) -> Outline:
    """Outline of one GDScript file; `members=False` for a directory's top-level view."""
    source = Path(path).read_bytes()
    file = _File(path, source.decode("utf-8", errors="replace").splitlines())
    tree = _parser().parse(source)
    root = tree.root_node
    symbols = tuple(file.symbols(root.named_children, in_class=False))
    if not members:
        symbols = tuple(replace(s, members=()) for s in symbols)
    return Outline(file=path, language=LANGUAGE_NAME, symbols=symbols)


class _File:
    def __init__(self, path: str, lines: list[str]) -> None:
        self.path = path
        self.lines = lines

    def symbols(self, nodes: list[Node], *, in_class: bool) -> Iterator[Symbol]:
        for node in nodes:
            if (kind := _DECLARATIONS.get(node.type)) is None:
                continue
            if node.type == "enum_definition" and node.child_by_field_name("name") is None:
                yield from self._enumerators(node, _UNNAMED_ENUMERATOR)
                continue
            if in_class:
                kind = _MEMBER_RAW.get(kind.raw, kind)
            yield self._symbol(node, kind, self._members(node))

    def _members(self, node: Node) -> tuple[Symbol, ...]:
        match node.type:
            case "class_definition" if body := node.child_by_field_name("body"):
                return tuple(self.symbols(body.named_children, in_class=True))
            case "enum_definition":
                return tuple(self._enumerators(node, _ENUMERATOR))
            case _:
                return ()

    def _enumerators(self, enum: Node, kind: _Kind) -> Iterator[Symbol]:
        if (body := enum.child_by_field_name("body")) is None:
            return
        for e in body.named_children:
            if e.type == "enumerator" and (
                name := e.child_by_field_name("left") or _first_named(e)
            ):
                yield self._symbol(e, kind, (), name_node=name)

    def _symbol(
        self, node: Node, kind: _Kind, members: tuple[Symbol, ...], *, name_node: Node | None = None
    ) -> Symbol:
        name = name_node or node.child_by_field_name("name")
        # `func _init()` is a constructor_definition, which has no name node.
        text = _text(name) if name is not None else "_init"
        anchor = name or node
        line = anchor.start_point.row + 1
        return Symbol(
            name=text,
            kind=kind.kind,
            raw_kind=kind.raw,
            span=self._span(node),
            signature=self._line(line).strip(),
            file=self.path,
            name_line=line,
            name_column=self._column(anchor) if name is not None else self._init_column(line),
            members=members,
        )

    def _span(self, node: Node) -> Span:
        start = node.start_point.row + 1
        # A node that ends at column 0 ended on the line before: its last newline.
        end = node.end_point.row + (0 if node.end_point.column == 0 else 1)
        return Span(start=start, end=max(start, end))

    def _line(self, line_1: int) -> str:
        return self.lines[line_1 - 1] if 0 < line_1 <= len(self.lines) else ""

    def _init_column(self, line_1: int) -> int:
        return self._line(line_1).find("_init") + 1 or 1

    def _column(self, node: Node) -> int:
        """1-indexed character column of `node`; tree-sitter counts bytes."""
        prefix = self._line(node.start_point.row + 1).encode()[: node.start_point.column]
        return len(prefix.decode("utf-8", errors="replace")) + 1


def _first_named(node: Node) -> Node | None:
    return node.named_children[0] if node.named_children else None


def _text(node: Node) -> str:
    return (node.text or b"").decode("utf-8", errors="replace")
