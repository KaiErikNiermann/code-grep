"""Outline a Lean 4 file from tree-sitter-lean4's parse of each of its commands.

Each command (see `commands`) is parsed on its own, through tree-sitter's
included ranges over the whole file, so positions stay those of the file.

Listed: `def`, `theorem`, `lemma`, `abbrev`, `opaque`, `axiom` and `instance`
declarations with the definitions of their `where` clause as members;
`structure` and `class` with their fields; `inductive` types with their
constructors; and `namespace ... end` blocks with the declarations inside them,
so a member's dotted path is its full Lean name. Sections open no namespace and
are not listed. An `instance` without a name is listed by its class, as
`instance : ToString Foo` reads. `example` names nothing.

A command the grammar cannot parse (a `mutual` block's header, `public` or
`meta` modifiers, commands defined by a library) is read from its tokens
instead: modifiers and attributes, then a declaration keyword and its name.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final, Literal, NamedTuple

from tree_sitter import Language, Node, Parser, Range

from codegrep.models import Outline, Span, Symbol, SymbolKind
from codegrep.plugins.lean.commands import Command, ends_in_string, ranges, split
from codegrep.tsnode import SourceLines, text

LANGUAGE_NAME: Final = "Lean"


class _Kind(NamedTuple):
    kind: SymbolKind
    raw: str


# Every declaration that has a value is a function to `--kind`; the outline
# shows Lean's own keyword.
_VALUE_KEYWORDS: Final = frozenset(
    {"def", "theorem", "lemma", "abbrev", "opaque", "axiom", "instance"}
)
_TYPE_KEYWORDS: Final = {
    "structure": _Kind(SymbolKind.CLASS, "structure"),
    "class": _Kind(SymbolKind.CLASS, "class"),
    "inductive": _Kind(SymbolKind.TYPE, "inductive"),
    "coinductive": _Kind(SymbolKind.TYPE, "coinductive"),
}
_NAMESPACE: Final = _Kind(SymbolKind.MODULE, "namespace")
_FIELD: Final = _Kind(SymbolKind.FIELD, "field")
_CONSTRUCTOR: Final = _Kind(SymbolKind.FIELD, "constructor")
_WHERE_DEF: Final = _Kind(SymbolKind.FUNCTION, "def")
# Tokens a declaration may start with before its keyword, in a command read from
# its tokens. `class inductive` is an inductive type.
_PREFIX_TOKENS: Final = frozenset(
    {"private", "protected", "noncomputable", "partial", "unsafe", "nonrec", "public", "meta"}
    | {"scoped", "local", "class"}
)


def _kind_of(keyword: str) -> _Kind | None:
    if keyword in _VALUE_KEYWORDS:
        return _Kind(SymbolKind.FUNCTION, keyword)
    return _TYPE_KEYWORDS.get(keyword)


def outline(path: str, language: Language, *, members: bool = True) -> Outline:
    """Outline of one Lean file; `members=False` for a directory's top-level view."""
    source = Path(path).read_bytes()
    reader = _File(SourceLines(path, source), source)
    parser = _parser(language)
    parsed = _without_cr(source)
    for command in split(parsed):
        if (root := _parse(parser, parsed, command)) is not None:
            reader.command(root, command.head.row + 1 if command.head else None, command.start.byte)
    symbols = reader.finish()
    if not members:
        symbols = tuple(map(_top_level, symbols))
    return Outline(file=path, language=LANGUAGE_NAME, symbols=symbols)


def _top_level(symbol: Symbol) -> Symbol:
    """`symbol` for a directory's view: a namespace keeps its declarations, nothing else
    keeps members. Most Lean files wrap everything in one namespace, which alone would
    tell nothing."""
    if symbol.raw_kind != _NAMESPACE.raw:
        return replace(symbol, members=())
    return replace(symbol, members=tuple(map(_top_level, symbol.members)))


@functools.cache
def _parser(language: Language) -> Parser:
    return Parser(language)


_COMMENTS: Final = frozenset({"comment", "block_comment"})
_GAP_CRLF: Final = re.compile(rb"\\\r\n")


def _without_cr(source: bytes) -> bytes:
    """`source` with each `\r` before a newline moved past it as a space.

    The scanner tracks indentation, and a `\r` before each newline changed which
    fields its error recovery found. A space keeps every byte offset; after a
    string gap's `\\` it goes to the start of the next line, inside the string,
    since `\\` and a space before the newline is no gap.
    """
    return _GAP_CRLF.sub(b"\\\n ", source).replace(b"\r\n", b" \n")


def _parse(parser: Parser, source: bytes, command: Command) -> Node | None:
    """The tree of one command, or None when nothing of it is left to parse."""
    spans = ranges(command)
    if not spans:
        # No included ranges would mean the whole file.
        return None
    parser.included_ranges = [
        Range((a.row, a.column), (b.row, b.column), a.byte, b.byte) for a, b in spans
    ]
    return parser.parse(source).root_node


type _ScopeKind = Literal["namespace", "section", "mutual"]


@dataclass
class _Scope:
    """An open `namespace`, `section` or `mutual` block, and the symbols inside it."""

    kind: _ScopeKind
    name: str
    node: Node
    name_node: Node | None
    members: list[Symbol] = field(default_factory=list[Symbol])

    def closed_by(self, name: str) -> bool:
        """Whether `end name` (`end` when `name` is empty) closes this scope."""
        return self.kind != "mutual" and self.name == name if name else not self.name


class _File:
    def __init__(self, src: SourceLines, source: bytes) -> None:
        self.src = src
        self.source = source
        self.top: list[Symbol] = []
        self.scopes: list[_Scope] = []
        self.last_end: Node | None = None

    # --- Scopes -------------------------------------------------------------

    def _current(self) -> list[Symbol]:
        return self.scopes[-1].members if self.scopes else self.top

    def _emit(self, symbol: Symbol) -> None:
        self._current().append(symbol)

    def _extend_start(self, line: int) -> None:
        """Start the symbol just emitted at `line`, if that is earlier."""
        last = self._current()[-1]
        if line < last.span.start:
            self._current()[-1] = replace(last, span=Span(line, last.span.end))

    def _open(self, kind: _ScopeKind, node: Node, name: Node | None) -> None:
        self.scopes.append(_Scope(kind, text(name) if name else "", node, name))

    def _close(self, name: str, end: Node) -> None:
        """Close the innermost scope `end name` closes, and any left open inside it.

        An `end` that closes nothing open is ignored, so a stray one cannot close the
        namespace around it.
        """
        closes = [i for i, scope in enumerate(self.scopes) if scope.closed_by(name)]
        if not closes:
            return
        while len(self.scopes) > closes[-1]:
            self._finish(self.scopes.pop(), end)

    def _finish(self, scope: _Scope, end: Node | None) -> None:
        if scope.kind != "namespace" or scope.name_node is None:
            # A section's or `mutual` block's declarations belong to what encloses it.
            for member in scope.members:
                self._emit(member)
            return
        last = end or self.last_end or scope.node
        self._emit(
            self._symbol(scope.node, scope.name_node, _NAMESPACE, tuple(scope.members), end=last)
        )

    def finish(self) -> tuple[Symbol, ...]:
        """Every symbol, closing a namespace left open at the end of the file."""
        while self.scopes:
            self._finish(self.scopes.pop(), None)
        return tuple(sorted(self.top, key=lambda s: (s.span.start, s.name_column)))

    # --- Commands -----------------------------------------------------------

    def command(self, root: Node, head_line: int | None, start: int) -> None:
        """Read one command's tree, which starts at byte `start`; its first
        declaration's span starts at `head_line`, so it takes in the attributes the
        parse left out."""
        leaf = next(_leaves(root), None)
        if leaf is not None and _token(leaf) == "mutual":
            self._open("mutual", leaf, None)
            return
        found, first = self._nodes(root, head_line, start)
        if not found and root.has_error:
            self._from_tokens(root)
        if root.named_children:
            self.last_end = root.named_children[-1]
            if first is not None and root.has_error and (code := _last_code(root)):
                # Recovery can end the declaration early and leave the rest of the
                # command in an `ERROR` beside it; the command's code is the
                # declaration, and comments after it are not.
                _extend_end(*first, self.src.span(code).end)

    def _nodes(
        self, root: Node, head_line: int | None, start: int
    ) -> tuple[bool, tuple[list[Symbol], int] | None]:
        """Read `root`'s command nodes: whether one was a declaration or a scope, and
        where the first symbol went."""
        found = False
        first: tuple[list[Symbol], int] | None = None
        for node in root.named_children:
            if node.type == "declaration" and ends_in_string(self.source[start : node.start_byte]):
                # Recovery read words of a string as a declaration: `axiom shows`
                # in an option's `descr`.
                continue
            emitted = len(self._current())
            found |= self._node(node)
            if first is None and len(self._current()) > emitted:
                first = (self._current(), emitted)
                if head_line is not None:
                    self._extend_start(head_line)
        return found, first

    def _node(self, node: Node) -> bool:
        """Read one command node; whether it was a declaration or a scope."""
        match node.type:
            case "namespace" | "section":
                self._open(node.type, node, _name_of(node))
            case "end":
                name = _name_of(node)
                self._close(text(name) if name else "", node)
            case "declaration":
                symbol = self._declaration(node)
                if symbol is None:
                    return False
                self._emit(symbol)
            case _:
                return False
        return True

    def _declaration(self, node: Node) -> Symbol | None:
        inner = node.named_children[-1] if node.named_children else None
        if inner is None:
            return None
        match inner.type:
            case "definition" | "instance":
                return self._value(node, inner)
            case "structure":
                fields = tuple(self._fields(inner))
                return self._typed(node, inner, fields)
            case "inductive":
                ctors = tuple(
                    self._symbol(c, n, _CONSTRUCTOR)
                    for c in inner.named_children
                    if c.type == "constructor" and (n := _name_of(c))
                )
                return self._typed(node, inner, ctors)
            case _:
                return None

    def _value(self, node: Node, inner: Node) -> Symbol | None:
        keyword = _keyword(inner)
        kind = _kind_of(keyword) if keyword else None
        name = _name_of(inner)
        if name is None and keyword == "instance":
            # Lean names it after the class; list it by the class, as written.
            name = inner.child_by_field_name("type")
        if kind is None or name is None:
            return None
        return self._symbol(node, name, kind, tuple(self._where(inner)), signature_at=inner)

    def _where(self, inner: Node) -> Iterator[Symbol]:
        """The definitions of a declaration's `where` clause."""
        for clause in inner.named_children:
            if clause.type == "where_clause":
                for w in clause.named_children:
                    if w.type == "where_declaration" and (name := _name_of(w)):
                        yield self._symbol(w, name, _WHERE_DEF)

    def _typed(self, node: Node, inner: Node, members: tuple[Symbol, ...]) -> Symbol | None:
        keyword = _keyword(inner)
        kind = _kind_of(keyword) if keyword else None
        name = _name_of(inner)
        if kind is None or name is None or (keyword == "class" and _token(name) == "inductive"):
            # The grammar reads `class inductive T` as a class named `inductive`.
            return None
        return self._symbol(node, name, kind, members, signature_at=inner)

    def _fields(self, structure: Node) -> Iterator[Symbol]:
        """The structure's fields, those error recovery put in an `ERROR` included.

        tree-sitter-lean4 has `let` only as a statement, so a field type with one
        (`le :\n let := ord\n LE A := by ...`, in Lean's own sources) is an `ERROR`
        holding the fields before it, and recovery reads names out of the rest:
        `LE A` after `let x := ord;`, `exact x` in the default's proof. A field is
        kept when it starts its line, modifiers included, at the column of the
        first such field; a name after a kept one on its line is kept too (`x y :
        Nat` declares both).
        """
        names = _field_candidates(structure)
        # A field's modifiers (`private state : T`) are part of its node.
        line_starts = [item for item, _ in names if self._starts_line(item)]
        column = self.src.column(line_starts[0]) if line_starts else None
        kept: Node | None = None
        for item, name in names:
            if column is None or self._follows(name, kept) or self._at_column(item, name, column):
                kept = name
                # A recovered field can start in the lines of the one before it.
                symbol = self._symbol(item, name, _FIELD)
                yield replace(symbol, span=self.src.span(name, item))

    def _starts_line(self, node: Node) -> bool:
        return not self.src.before(node).strip()

    def _follows(self, name: Node, kept: Node | None) -> bool:
        """Whether `name` comes right after `kept` on its line, as `y` in `x y : Nat`."""
        gap = None if kept is None else self.src.between(kept, name)
        return gap is not None and not gap.strip()

    def _at_column(self, item: Node, name: Node, column: int) -> bool:
        """Whether `name` is the first of a field that starts its line at `column`."""
        return (
            name == _field_names(item)[0]
            and self._starts_line(item)
            and self.src.column(item) == column
        )

    # --- Commands the grammar could not parse ---------------------------------

    def _from_tokens(self, root: Node) -> None:
        tokens = _declaration_tokens(root)
        if len(tokens) < 2:
            return
        keyword, name = _token(tokens[0]), tokens[1]
        if keyword == "namespace":
            self._open("namespace", tokens[0], name)
        elif keyword == "end":
            self._close(_token(name), tokens[0])
        elif (kind := _kind_of(keyword)) is not None and _is_name(name):
            self._emit(self._symbol(tokens[0], name, kind, end=_last(root)))

    # --- Symbols --------------------------------------------------------------

    def _symbol(
        self,
        node: Node,
        name: Node,
        kind: _Kind,
        members: tuple[Symbol, ...] = (),
        *,
        end: Node | None = None,
        signature_at: Node | None = None,
    ) -> Symbol:
        return Symbol(
            name=text(name),
            kind=kind.kind,
            raw_kind=kind.raw,
            span=self.src.span(node, end),
            signature=self.src.line((signature_at or node).start_point.row + 1).strip(),
            file=self.src.path,
            name_line=name.start_point.row + 1,
            name_column=self.src.column(name),
            exported=True,
            members=members,
        )


def _name_of(node: Node) -> Node | None:
    """`node`'s `name` field, unless error recovery made it up."""
    name = node.child_by_field_name("name")
    return name if name is not None and _is_real(name) else None


def _extend_end(symbols: list[Symbol], index: int, line: int) -> None:
    """End `symbols[index]` at `line`, if that is later."""
    symbol = symbols[index]
    if line > symbol.span.end:
        symbols[index] = replace(symbol, span=Span(symbol.span.start, line))


def _field_candidates(structure: Node) -> list[tuple[Node, Node]]:
    """Each `(structure_field, name)` of `structure`, one level into an `ERROR` too."""
    return [
        (item, name)
        for child in structure.named_children
        for item in (child.named_children if child.type == "ERROR" else (child,))
        if item.type == "structure_field"
        for name in _field_names(item)
        if _is_real(name)
    ]


def _field_names(item: Node) -> list[Node]:
    """The names a `structure_field` declares: all of `x y : Nat`, but only `f` of
    `f a := e`, a default whose other names are its binders."""
    names = item.children_by_field_name("name")
    return names if item.child_by_field_name("type") is not None else names[:1]


def _is_real(node: Node) -> bool:
    """Not a node tree-sitter inserted to recover from an error; those have no text."""
    return not node.is_missing and bool(node.text)


def _last_code(root: Node) -> Node | None:
    """`root`'s last token that is code: not a comment, nor inserted by recovery."""
    code = [t for t in _leaves(root) if t.type not in _COMMENTS and _is_real(t)]
    return code[-1] if code else None


def _declaration_tokens(root: Node) -> list[Node]:
    """`root`'s tokens from its keyword on: no comments, attributes or modifiers."""
    tokens = _without_attributes([t for t in _leaves(root) if t.type not in _COMMENTS])
    while tokens and _token(tokens[0]) in _PREFIX_TOKENS:
        following = _token(tokens[1]) if len(tokens) > 1 else ""
        # `class inductive` is an inductive type; `class Foo` is a class.
        if _token(tokens[0]) == "class" and following != "inductive":
            break
        tokens = tokens[1:]
    return tokens


def _keyword(node: Node) -> str | None:
    """The declaration keyword: a `kind` field, else the node's first token."""
    keyword = node.child_by_field_name("kind") or (node.children[0] if node.children else None)
    return _token(keyword) if keyword is not None else None


def _token(node: Node) -> str:
    return (node.text or b"").decode("utf-8", errors="replace")


def _is_name(node: Node) -> bool:
    return node.type == "identifier" or (node.is_named is False and _token(node).isidentifier())


def _leaves(node: Node) -> Iterator[Node]:
    if node.child_count == 0:
        yield node
        return
    for child in node.children:
        yield from _leaves(child)


def _last(node: Node) -> Node:
    while node.children:
        node = node.children[-1]
    return node


def _without_attributes(tokens: list[Node]) -> list[Node]:
    """`tokens` without a leading run of `@[...]` attribute lists."""
    while tokens and _token(tokens[0]) == "@[":
        depth = 0
        for i, token in enumerate(tokens):
            depth += {"@[": 1, "[": 1, "]": -1}.get(_token(token), 0)
            if depth == 0:
                tokens = tokens[i + 1 :]
                break
        else:
            return []
    return tokens
