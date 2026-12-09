"""Split a Lean file into its commands, so each can be parsed on its own.

Lean's parser is extensible: a file can use notation, tactics and commands that
a static tree-sitter grammar does not know. Parsed whole, one such construct
sends tree-sitter's error recovery down a path that swallows everything after
it into one expression, and every later declaration is lost (in 400 files of
Lean 4.35.0's sources, a quarter of all declarations). Parsed one command at a
time, an error stays inside its own command.

Where a command starts:

- at column 0, a command keyword, outside any block comment;
- indented, a declaration keyword (after any attributes and modifiers), as in
  `mutual` blocks and indented sections. Other indented commands (`open ... in`,
  `set_option ... in`) also occur inside proofs, so they start nothing;
- doc comments and attribute lists just before a command belong to it; one
  followed by anything else (an `inductive`'s next constructor, a structure's
  next field) starts nothing.

Each command also lists spans for the parser to leave out: its attribute lists
(`@[deprecated foo (since := "...")]` is past what the grammar parses, and an
outline needs nothing from it) and the module system's `public` and `meta`
modifiers, which the grammar does not know.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterable
from typing import Final, NamedTuple

_MODIFIER_WORDS: Final = [
    "private",
    "protected",
    "noncomputable",
    "partial",
    "unsafe",
    "nonrec",
    "public",
    "meta",
    "scoped",
    "local",
]
_DECLARATION_WORDS: Final = [
    "def",
    "theorem",
    "lemma",
    "abbrev",
    "instance",
    "structure",
    "class",
    "inductive",
    "coinductive",
    "axiom",
    "opaque",
]
# Keywords that begin a command at column 0 (`deriving instance` is one; a bare
# `deriving` line continues a declaration).
_COMMAND_WORDS: Final = [
    "example",
    "namespace",
    "section",
    "end",
    "open",
    "export",
    "variable",
    "universe",
    "set_option",
    "attribute",
    "mutual",
    "macro",
    "macro_rules",
    "syntax",
    "notation",
    "infix",
    "infixl",
    "infixr",
    "prefix",
    "postfix",
    "elab",
    "elab_rules",
    "declare_syntax_cat",
    "initialize",
    "builtin_initialize",
    "import",
    "module",
    "add_decl_doc",
    "run_cmd",
    "run_elab",
    "run_meta",
    "alias",
    "omit",
    "include",
    "irreducible_def",
    "assert_not_exists",
    "library_note",
    "register_option",
    "register_builtin_option",
    "register_error_explanation",
    "deprecated_syntax",
    "binder_predicate",
    "declare_config_elab",
    "docs_to_verso",
    "simproc",
    "builtin_simproc",
    "dsimproc",
    "grind_pattern",
    "recommended_spelling",
    "register_simp_attr",
    "unseal",
    "seal",
]


def _words(words: Iterable[str]) -> bytes:
    return b"(?:" + "|".join(words).encode() + rb")\b"


_ATTRIBUTES: Final = rb"(?:@\[[^\]]*\]\s*)*"
_COLUMN_0_START: Final = re.compile(
    _ATTRIBUTES
    + rb"(?:/-!|#[a-z_]|deriving\s+instance\b|"
    + _words([*_MODIFIER_WORDS, *_DECLARATION_WORDS, *_COMMAND_WORDS])
    + rb")"
)
_INDENTED_START: Final = re.compile(
    _ATTRIBUTES + rb"(?:" + _words(_MODIFIER_WORDS) + rb"\s+)*" + _words(_DECLARATION_WORDS)
)
_HIDDEN_MODIFIERS: Final = frozenset({b"public", b"meta"})
_KEPT_MODIFIERS: Final = frozenset(w.encode() for w in _MODIFIER_WORDS) - _HIDDEN_MODIFIERS
_WORD: Final = re.compile(rb"[A-Za-z_]+")
# A char literal: one character, possibly escaped (`'\\''`, `'\\u03bb'`), of up to four bytes.
_CHAR_LITERAL: Final = re.compile(rb"'(?:\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)|[^\\'\n]{1,4})'")
# A byte that ends an identifier, after which `'` is a prime (non-ASCII: `x\u2081'`).
_IDENTIFIER_END: Final = re.compile(rb"[A-Za-z0-9_'!?\x80-\xff]")


class Point(NamedTuple):
    """A place in the file: byte offset, and row and byte column (both 0-indexed)."""

    byte: int
    row: int
    column: int


class Hidden(NamedTuple):
    """A span the grammar is not shown: an attribute list, or a `public`/`meta` modifier."""

    start: Point
    end: Point
    attribute: bool


class Command(NamedTuple):
    """One command, from `start` up to (not including) `end`, less the `hidden` spans.

    `head` is where it starts after its doc comments: its first attribute, or its keyword.
    """

    start: Point
    end: Point
    hidden: tuple[Hidden, ...] = ()
    head: Point | None = None


class _Splitter:
    def __init__(self) -> None:
        self.starts: list[int] = []
        self.comment_depth = 0
        # Inside a string that goes on past its line (`"... \` continues it).
        self.in_string: bool = False
        # Open `[`s of an attribute list that goes on past its line.
        self.attribute_depth = 0
        # Where the doc comments and attributes before the next command began.
        self.prefix: int | None = None

    def line(self, offset: int, line: bytes) -> None:
        in_attribute = self.attribute_depth > 0
        if self.comment_depth == 0 and not self.in_string and not in_attribute:
            in_attribute = self._code_line(offset, line)
        scan = _scan(line, self.comment_depth, self.attribute_depth, string=self.in_string)
        self.comment_depth = scan.comment
        self.in_string = scan.string
        self.attribute_depth = scan.brackets if in_attribute else 0

    def _code_line(self, offset: int, line: bytes) -> bool:
        """Note where a command starts on `line`; whether it opens an attribute list."""
        stripped = line.lstrip()
        here = offset + len(line) - len(stripped)
        if not stripped or (stripped.startswith(b"--") and not stripped.startswith(b"/--")):
            return False
        if stripped.startswith(b"/--") or _is_attribute_only(stripped):
            self.prefix = here if self.prefix is None else self.prefix
            return stripped.startswith(b"@[")
        start = _COLUMN_0_START if here == offset else _INDENTED_START
        if start.match(stripped):
            self.starts.append(here if self.prefix is None else self.prefix)
        self.prefix = None
        return False


def _is_attribute_only(line: bytes) -> bool:
    """An attribute list with nothing but a line comment after it on its line, or one
    that goes on past it."""
    if not line.startswith(b"@["):
        return False
    scan = _scan(line, start=1, until_closed=True)
    rest = line[scan.end :].strip()
    return not scan.closed or not rest or rest.startswith(b"--")


class _Scan(NamedTuple):
    comment: int
    brackets: int
    end: int
    closed: bool = False
    string: bool = False


def _scan(
    text: bytes,
    comment: int = 0,
    brackets: int = 0,
    *,
    string: bool = False,
    start: int = 0,
    until_closed: bool = False,
) -> _Scan:
    """Block-comment and `[` nesting after `text`, from the nesting before it.

    `/-` and `-/` nest. Outside a block comment, `--` comments out the rest of the
    line, and neither a string's contents nor a comment's count. Inside one, `--`
    means nothing: `/-- A package -- its location -/` closes on its line.
    `until_closed` stops after the `]` that brings the brackets back to 0;
    `string` says `text` starts inside a string, and the result whether it ends inside one.
    """
    i = start
    if string:
        i, closed = _string_end(text, i)
        string = not closed
    while i < len(text) and not string:
        if comment or text.startswith(b"/-", i):
            i, comment = _comment_step(text, i, comment)
            continue
        i, string, change = _code_step(text, i)
        brackets += change
        if until_closed and change and brackets == 0:
            return _Scan(comment, 0, i, closed=True)
    return _Scan(comment, max(brackets, 0), i, string=string)


def _comment_step(text: bytes, i: int, depth: int) -> tuple[int, int]:
    """Past one byte, or one `/-` or `-/`, of a block comment: the index and depth after."""
    if text.startswith(b"/-", i):
        return i + 2, depth + 1
    if text.startswith(b"-/", i):
        return i + 2, depth - 1
    return i + 1, depth


def _code_step(text: bytes, i: int) -> tuple[int, bool, int]:
    """Past one token of code: the index after it, whether it is a string left open at the
    end of `text`, and how it changes the `[` nesting."""
    if text.startswith(b"--", i):
        newline = text.find(b"\n", i)
        return (len(text) if newline < 0 else newline), False, 0
    if text.startswith(b'"', i):
        end, closed = _string_end(text, i + 1)
        return end, not closed, 0
    if char := _char_literal(text, i):
        return char, False, 0
    return i + 1, False, {b"[": 1, b"]": -1}.get(text[i : i + 1], 0)


def comment_depth_after(line: bytes, depth: int) -> int:
    """Block-comment nesting after `line`, from `depth` before it."""
    return _scan(line, depth).comment


def ends_in_string(text: bytes) -> bool:
    """Whether `text`, from the start of a command, ends inside a string literal."""
    return _scan(text).string


def _char_literal(text: bytes, i: int) -> int:
    """The index after the char literal (`'"'`, `'\\x80'`) at `i`, or 0 if none starts there.

    A `'` right after an identifier is a prime (`x'`), not a literal.
    """
    if text[i : i + 1] != b"'" or (i and _IDENTIFIER_END.match(text, i - 1)):
        return 0
    found = _CHAR_LITERAL.match(text, i)
    return found.end() if found else 0


def _string_end(text: bytes, i: int) -> tuple[int, bool]:
    """The index after the string whose contents start at `i`, and whether it closed there
    (if not, the index is the end of `text`)."""
    while i < len(text):
        if text[i : i + 1] == b"\\":
            i += 2
        elif text[i : i + 1] == b'"':
            return i + 1, True
        else:
            i += 1
    return len(text), False


def _hidden_spans(source: bytes, start: int, end: int) -> list[tuple[int, int, bool]]:
    """Attribute lists and `public`/`meta` before the declaration keyword in `[start, end)`."""
    hidden: list[tuple[int, int, bool]] = []
    i = start
    while i < end:
        word = _WORD.match(source, i, end)
        if source[i : i + 1].isspace():
            i += 1
        elif source.startswith((b"/-", b"--"), i):
            # The end of the comment: where the first code byte after it is.
            i = _comment_end(source, i, end)
        elif source.startswith(b"@[", i):
            scan = _scan(source[:end], start=i + 1, until_closed=True)
            hidden.append((i, scan.end, True))
            i = scan.end
        elif word and word[0] in _KEPT_MODIFIERS:
            i = word.end()
        elif word and word[0] in _HIDDEN_MODIFIERS:
            hidden.append((i, word.end(), False))
            i = word.end()
        else:
            break
    return hidden


def _comment_end(source: bytes, i: int, end: int) -> int:
    """The index after the comment (line or block) that starts at `i`."""
    if source.startswith(b"--", i):
        newline = source.find(b"\n", i, end)
        return end if newline < 0 else newline
    depth = 0
    while i < end:
        if source.startswith(b"/-", i):
            depth, i = depth + 1, i + 2
        elif source.startswith(b"-/", i):
            depth, i = depth - 1, i + 2
            if depth == 0:
                return i
        else:
            i += 1
    return end


class _Points:
    """Byte offsets to points, for one file."""

    def __init__(self, source: bytes) -> None:
        self.line_starts = [0, *(m.end() for m in re.finditer(rb"\n", source))]

    def at(self, byte: int) -> Point:
        row = bisect.bisect_right(self.line_starts, byte) - 1
        return Point(byte, row, byte - self.line_starts[row])


def split(source: bytes) -> tuple[Command, ...]:
    """The commands of `source`, in order; text before the first is its own command."""
    splitter = _Splitter()
    offset = 0
    for line in source.split(b"\n"):
        splitter.line(offset, line)
        offset += len(line) + 1
    starts = splitter.starts
    if not starts or starts[0] != 0:
        starts.insert(0, 0)
    points = _Points(source)
    return tuple(
        Command(
            points.at(a),
            points.at(b),
            tuple(
                Hidden(points.at(h0), points.at(h1), attribute)
                for h0, h1, attribute in _hidden_spans(source, a, b)
            ),
            points.at(_head(source, a, b)),
        )
        for a, b in zip(starts, [*starts[1:], len(source)], strict=True)
    )


def _head(source: bytes, i: int, end: int) -> int:
    """The first byte in `[i, end)` that is not whitespace or a comment."""
    while i < end:
        if source[i : i + 1].isspace():
            i += 1
        elif source.startswith((b"/-", b"--"), i) and not source.startswith(b"/-!", i):
            i = _comment_end(source, i, end)
        else:
            return i
    return end


def ranges(command: Command) -> list[tuple[Point, Point]]:
    """The spans of `command` to parse: all of it but its hidden spans."""
    out: list[tuple[Point, Point]] = []
    start = command.start
    for hide_start, hide_end, _ in command.hidden:
        if hide_start.byte > start.byte:
            out.append((start, hide_start))
        start = hide_end
    if command.end.byte > start.byte:
        out.append((start, command.end))
    return out
