"""Typed data model shared by every `cg` subcommand.

Line numbers are **1-indexed and inclusive** everywhere in this module, matching
what editors, `grep -n` and the LSP tool's `line` parameter all display.
ast-grep's JSON is 0-indexed; the conversion happens once, at the parse boundary
in `astgrep.py`, and never leaks past it.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field, replace
from typing import Literal


class SymbolKind(enum.StrEnum):
    """Normalised symbol categories across every language ast-grep can parse.

    ast-grep's own `symbolType` vocabulary is language-flavoured (`struct` in
    Rust, `interface` in TypeScript, `module` in OCaml). We keep the raw string
    on `Symbol.raw_kind` and map into this closed set so filters like
    `--kind function` behave the same in every language.
    """

    FUNCTION = "function"
    CLASS = "class"
    METHOD = "method"
    FIELD = "field"
    TYPE = "type"
    VARIABLE = "variable"
    MODULE = "module"
    IMPORT = "import"
    CONSTANT = "constant"
    OTHER = "other"


class Severity(enum.StrEnum):
    """Diagnostic severity, normalised across toolchains."""

    ERROR = "error"
    WARNING = "warning"
    NOTE = "note"


Language = Literal[
    "python",
    "rust",
    "typescript",
    "tsx",
    "javascript",
    "go",
    "c",
    "cpp",
    "java",
    "ruby",
    "ocaml",
    "html",
    "css",
    "bash",
    "yaml",
    "json",
    "lua",
    "elixir",
    "kotlin",
    "scala",
    "swift",
    "php",
    "csharp",
]


@dataclass(frozen=True, slots=True)
class Span:
    """An inclusive 1-indexed line range."""

    start: int
    end: int

    def contains(self, line: int) -> bool:
        return self.start <= line <= self.end

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    def __str__(self) -> str:
        return f"{self.start}-{self.end}" if self.start != self.end else str(self.start)


@dataclass(frozen=True, slots=True)
class Position:
    """A 1-indexed line/character position, in the exact shape the LSP tool wants.

    The `character` is the column of the *identifier*, not of the node start, so
    that `LSP(operation=..., filePath=file, line=line, character=character)` lands
    on the symbol name and resolves. Locating a position is the step that makes
    LSP expensive to reach from a cold start; emitting it here is the whole point.
    """

    file: str
    line: int
    character: int

    def __str__(self) -> str:
        return f"{self.file}:{self.line}:{self.character}"


@dataclass(frozen=True, slots=True)
class Symbol:
    """One item from a file outline: a definition and the span it occupies."""

    name: str
    kind: SymbolKind
    raw_kind: str
    span: Span
    signature: str
    file: str
    name_line: int
    name_column: int
    exported: bool = False
    is_import: bool = False
    members: tuple[Symbol, ...] = field(default_factory=tuple)

    @property
    def position(self) -> Position:
        """LSP-ready coordinates for this symbol's identifier."""
        return Position(file=self.file, line=self.name_line, character=self.name_column)

    def walk(self) -> tuple[Symbol, ...]:
        """This symbol followed by every descendant, depth-first."""
        out: list[Symbol] = [self]
        for m in self.members:
            out.extend(m.walk())
        return tuple(out)


def _only(symbols: tuple[Symbol, ...], kinds: frozenset[SymbolKind]) -> tuple[Symbol, ...]:
    return tuple(
        replace(s, members=members)
        for s in symbols
        if (members := _only(s.members, kinds)) or s.kind in kinds
    )


@dataclass(frozen=True, slots=True)
class Outline:
    """Every top-level symbol in one file."""

    file: str
    language: str
    symbols: tuple[Symbol, ...]

    def flat(self) -> tuple[Symbol, ...]:
        return tuple(s for top in self.symbols for s in top.walk())

    def only(self, kinds: frozenset[SymbolKind]) -> Outline:
        """This outline cut down to symbols of `kinds`, at any depth.

        A symbol of another kind stays when it holds one of them, so a method is
        still listed under its class.
        """
        return replace(self, symbols=_only(self.symbols, kinds))

    def enclosing(self, line: int) -> Symbol | None:
        """The innermost symbol whose span contains `line`, or None.

        Innermost wins so that a hit inside a method resolves to the method
        rather than to its class -- that tightness is what keeps a node-bounded
        read from dumping a 400-line class to show a 6-line function.
        """
        best: Symbol | None = None
        for s in self.flat():
            if s.span.contains(line) and (best is None or s.span.length < best.span.length):
                best = s
        return best

    def following(self, line: int, *, within: Symbol | None = None) -> Symbol | None:
        """The first symbol that starts after `line` (inside `within`, if given), or None.

        A decorator or attribute line sits above the span `ast-grep` reports for
        the definition it belongs to, so `enclosing` misses it (or returns the
        surrounding class); the definition it decorates is the next one to start.
        `within` keeps a dangling decorator at the end of a class from reaching
        past the class to whatever is defined after it.
        """
        later = [
            s
            for s in self.flat()
            if s.span.start > line and (within is None or within.span.contains(s.span.start))
        ]
        return min(later, key=lambda s: s.span.start, default=None)


@dataclass(frozen=True, slots=True)
class ContextLine:
    """A non-matching line shown around a search hit (`cg find -A/-B/-C`)."""

    line: int
    text: str


@dataclass(frozen=True, slots=True)
class Hit:
    """One search match, annotated with the definition that encloses it."""

    file: str
    line: int
    column: int
    text: str
    enclosing: Symbol | None = None
    before: tuple[ContextLine, ...] = ()
    after: tuple[ContextLine, ...] = ()

    @property
    def position(self) -> Position:
        return Position(file=self.file, line=self.line, character=self.column)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One normalised compiler/test/linter message."""

    tool: str
    severity: Severity
    file: str | None
    line: int | None
    column: int | None
    code: str | None
    message: str

    @property
    def position(self) -> Position | None:
        if self.file is None or self.line is None:
            return None
        return Position(file=self.file, line=self.line, character=self.column or 1)
