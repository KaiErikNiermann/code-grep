"""Outline CSS (`.css`) with tree-sitter-css.

ast-grep parses CSS but has no outline rules for it, and its rules can name an
item only after one captured node, while a CSS rule is named by its whole
selector list or at-rule prelude. So outlines are built here with py-tree-sitter,
as GDScript's and OCaml's are; `cg ast --lang css` still goes to ast-grep.

Each rule is listed under its selectors (`html, body`), each block at-rule under
its prelude (`@layer base`, `@media (min-width: 40rem)`, `@theme`), with the
rules, at-rules and custom properties (`--gap`) inside as members, to any depth
(native nesting included). Keyframe selectors (`from`, `50%`) are members of
their `@keyframes`. Statement at-rules (`@import`, `@layer a, b;`, `@charset`)
define nothing and are left out.
"""

from __future__ import annotations

import functools
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Final

import tree_sitter_css
from tree_sitter import Language, Node, Parser

from codegrep.models import Outline, Symbol, SymbolKind
from codegrep.tsnode import SourceLines, text

LANG: Final = "css"
LANGUAGE_NAME: Final = "Css"
EXTENSIONS: Final = frozenset({".css"})

_RULE: Final = "rule"
_AT_RULE: Final = "at-rule"
_VARIABLE: Final = "variable"
# Every at-rule with a `{ ... }` body; tree-sitter-css gives the common ones
# their own node type and the rest (`@layer`, `@theme`, `@container`) `at_rule`.
_AT_RULES: Final = frozenset(
    {"at_rule", "media_statement", "supports_statement", "keyframes_statement", "scope_statement"}
)
_RULES: Final = frozenset({"rule_set", "keyframe_block"})
_BODIES: Final = frozenset({"block", "keyframe_block_list"})


@functools.cache
def _parser() -> Parser:
    return Parser(Language(tree_sitter_css.language()))


def is_css(path: str, lang: str | None = None) -> bool:
    """Whether `path` is outlined here: named `--lang css`, or a `.css` with no `--lang`."""
    if lang is not None:
        return lang == LANG
    return Path(path).suffix.lower() in EXTENSIONS


def outline(path: str, *, members: bool = True) -> Outline:
    """Outline of one stylesheet; `members=False` for a directory's top-level view."""
    source = Path(path).read_bytes()
    src = SourceLines(path, source)
    symbols = tuple(_items(src, _parser().parse(source).root_node))
    if not members:
        symbols = tuple(replace(s, members=()) for s in symbols)
    return Outline(file=path, language=LANGUAGE_NAME, symbols=symbols)


def _items(src: SourceLines, container: Node) -> Iterator[Symbol]:
    for node in container.named_children:
        if node.type in _RULES or (node.type in _AT_RULES and _body(node) is not None):
            yield _symbol(src, node)
        elif node.type == "declaration" and (prop := _custom_property(node)) is not None:
            yield _symbol(src, node, name=prop)


def _symbol(src: SourceLines, node: Node, *, name: Node | None = None) -> Symbol:
    if name is not None:
        label, kind, raw, members = text(name), SymbolKind.VARIABLE, _VARIABLE, ()
    else:
        body = _body(node)
        label = _prelude(node, body)
        is_rule = node.type in _RULES
        kind, raw = (SymbolKind.OTHER, _RULE) if is_rule else (SymbolKind.MODULE, _AT_RULE)
        members = tuple(_items(src, body)) if body is not None else ()
    anchor = name or node
    return Symbol(
        name=label,
        kind=kind,
        raw_kind=raw,
        span=src.span(node),
        signature=src.line(node.start_point.row + 1).strip(),
        file=src.path,
        name_line=anchor.start_point.row + 1,
        name_column=src.column(anchor),
        exported=True,
        members=members,
    )


def _body(node: Node) -> Node | None:
    return next((c for c in node.named_children if c.type in _BODIES), None)


def _prelude(node: Node, body: Node | None) -> str:
    """`node`'s source before its `{`: the selectors or the at-rule and its query."""
    raw = node.text or b""
    if body is not None:
        raw = raw[: body.start_byte - node.start_byte]
    return " ".join(raw.decode("utf-8", errors="replace").split())


def _custom_property(declaration: Node) -> Node | None:
    """The name of a `--custom-property: value` declaration; `None` for any other property."""
    prop = next((c for c in declaration.named_children if c.type == "property_name"), None)
    return prop if prop is not None and text(prop).startswith("--") else None
