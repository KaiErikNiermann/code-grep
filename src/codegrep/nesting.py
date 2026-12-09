"""Members of types nested in types, which ast-grep's outline does not reach.

ast-grep's outline is two levels deep: an item and its members. A class nested
in a class is therefore listed without its own members (Python, Kotlin, Scala,
C++), or not at all, its methods flattened into the outer class (Java, C#,
Swift, Ruby); a namespace lists nothing inside it (TypeScript), and in Ruby a
class inside a module loses its members.

So the body of each container is outlined again as if it were a file, with
everything else blanked, which keeps every line and column where it was. What
that finds inside a body replaces what ast-grep listed there: a nested
container takes the place of the members that fell inside it, with its own
members, and a container ast-grep listed with no members (a namespace) gets
everything found in its body. Containers found in a body are expanded the same
way, one ast-grep run per level.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Final, Literal

from codegrep.lines import blank
from codegrep.models import Symbol

type Outliner = Callable[[str], tuple[Symbol, ...]]
type Style = Literal["braces", "indent", "end"]

# ast-grep's own symbol types (and cg's display names) that can hold members.
# An enum is left out: its body (`A, B, C`) does not read as a file.
CONTAINERS: Final = frozenset(
    {"class", "struct", "interface", "object", "module", "namespace", "trait", "impl"}
)
# What is put in place of the members it covers when found in a body: an enum's
# body is not read again, but one found in another body comes with its members.
_PLACED: Final = CONTAINERS | {"enum"}
# A scope ast-grep lists no members of (a TypeScript namespace) is always read
# again; any other container only when its body looks like it declares a type.
_SCOPES: Final = frozenset({"module", "namespace"})
# Rust is left out: `astgrep._with_module_bodies` expands its modules already.
_STYLES: Final[dict[str, Style]] = {
    "Python": "indent",
    "Ruby": "end",
    **dict.fromkeys(
        ("Java", "CSharp", "Kotlin", "Scala", "Swift", "Cpp", "TypeScript", "Tsx",
         "JavaScript", "Php"),
        "braces",
    ),
}  # fmt: skip
# Otherwise a body is outlined again only when a line in it starts like a type
# declaration (after modifiers and annotations: `@Keep public static class X`,
# `data class X`, `export namespace X`), so a class of plain methods costs no
# extra run. `Foo.class` or a word in a comment does not
# count, though a comment line that starts with one does: that costs a run, no more.
_NESTED_HINT: Final = re.compile(
    r"^[ \t]*(?:[@\w.]+(?:\([^)\n]*\))?[ \t]+)*?"
    r"(?:class|struct|interface|object|module|namespace|trait|enum|record|impl)[ \t]+[A-Za-z_]",
    re.MULTILINE,
)
_OPENERS: Final = {"(": ")", "[": "]"}
# A C++ access label (`public:`, Qt's `public slots:` and `signals:`) opens no
# statement at file level, so in a class body outlined as a file tree-sitter-cpp
# took the struct after it for an expression and dropped its members.
_CPP_ACCESS_LABEL: Final = re.compile(
    r"^[ \t]*+(?:(?:public|private|protected)(?:[ \t]++(?:slots|Q_SLOTS))?|signals|Q_SIGNALS)"
    r"[ \t]*+:(?!:)",
    re.MULTILINE,
)


def supported(language: str) -> bool:
    return language in _STYLES


def nest(
    symbols: tuple[Symbol, ...], source: str, language: str, outline: Outliner
) -> tuple[Symbol, ...]:
    """`symbols` with the members of their nested containers filled in.

    `outline` outlines a text of the same length and lines as `source`, which is
    the text `symbols` were read from.
    """
    style = _STYLES.get(language)
    if style is None:
        return symbols
    lines = _Lines(source)
    bodies = {n: body for n, s in enumerate(symbols) if (body := _worth_reading(s, lines, style))}
    if not bodies:
        return symbols
    text = _only(source, bodies.values())
    if language == "Cpp":
        text = _CPP_ACCESS_LABEL.sub(lambda m: blank(m[0]), text)
    inner = nest(outline(text), source, language, outline)
    found = [(lines.offset(s.name_line, s.name_column), s) for s in inner]
    out = list(symbols)
    for n, (lo, hi) in bodies.items():
        within = [s for at, s in found if lo <= at < hi]
        out[n] = replace(symbols[n], members=_merged(symbols[n].members, within, lines))
    return tuple(out)


def _worth_reading(s: Symbol, lines: _Lines, style: Style) -> tuple[int, int] | None:
    """The body of `s`, when it is a container whose body may hold what ast-grep missed."""
    if s.raw_kind not in CONTAINERS or (body := _body(s, lines, style)) is None:
        return None
    if (not s.members and s.raw_kind in _SCOPES) or declares_a_type(lines.text, *body):
        return body
    return None


def _merged(listed: tuple[Symbol, ...], found: list[Symbol], lines: _Lines) -> tuple[Symbol, ...]:
    if not listed:
        return tuple(found)
    containers = [s for s in found if s.raw_kind in _PLACED]
    if not containers:
        return listed

    def covered(s: Symbol) -> bool:
        at = lines.offset(s.name_line, s.name_column)
        return any(
            lines.offset(c.span.start, 1) <= at < lines.line_end(c.span.end) for c in containers
        )

    kept = [s for s in listed if not covered(s)]
    return tuple(sorted((*kept, *containers), key=lambda s: (s.name_line, s.name_column)))


def _body(s: Symbol, lines: _Lines, style: Style) -> tuple[int, int] | None:
    start = lines.offset(s.name_line, s.name_column) + len(s.name)
    return body_of(lines.text, start, lines.line_end(s.span.end), style)


def body_of(text: str, start: int, end: int, style: Style) -> tuple[int, int] | None:
    """The offsets of the body of the item whose name ends at `start` and which ends
    at `end`, or None when it cannot be found safely."""
    match style:
        case "braces":
            return _brace_body(text, start, end)
        case "indent":
            return _indented_body(text, start, end)
        case "end":
            return _end_body(text, start, end)


def declares_a_type(text: str, start: int = 0, end: int | None = None) -> bool:
    """Whether a line of `text[start:end]` starts like a type declaration."""
    return _NESTED_HINT.search(text, start, len(text) if end is None else end) is not None


def _brace_body(text: str, start: int, end: int) -> tuple[int, int] | None:
    """Inside the first `{` after the name, when its match is the item's last `}`."""
    depth = 0
    i = start
    while i < end:
        c = text[i]
        if c in _OPENERS:
            depth += 1
        elif c in _OPENERS.values():
            depth -= 1
        elif c in "{;" and depth == 0:
            break
        i += 1
    if i == end or text[i] != "{":
        return None
    close = _matching_brace(text, i, end)
    if close is None or close != text.rfind("}", i, end):
        return None
    return i + 1, close


def _matching_brace(text: str, opener: int, end: int) -> int | None:
    depth = 0
    for i in range(opener, end):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def _indented_body(text: str, start: int, end: int) -> tuple[int, int] | None:
    """The lines after a Python header that ends in `:` (not a one-line body)."""
    depth = 0
    for i in range(start, end):
        c = text[i]
        if c in _OPENERS:
            depth += 1
        elif c in _OPENERS.values():
            depth -= 1
        elif c == ":" and depth == 0:
            newline = text.find("\n", i, end)
            rest = text[i + 1 : newline if newline != -1 else end].strip()
            if newline == -1 or (rest and not rest.startswith("#")):
                return None
            return newline + 1, end
    return None


def _end_body(text: str, start: int, end: int) -> tuple[int, int] | None:
    """The lines after a Ruby header, up to the item's closing `end`."""
    newline = text.find("\n", start, end)
    close = text.rfind("end", start, end)
    if newline == -1 or close <= newline or text[close:end].strip() != "end":
        return None
    return newline + 1, close


def _only(source: str, ranges: Iterable[tuple[int, int]]) -> str:
    """`source` with everything outside `ranges` blanked, as `lines.blank` does."""
    kept = [blank(c) for c in source]
    for lo, hi in ranges:
        kept[lo:hi] = source[lo:hi]
    return "".join(kept)


class _Lines:
    """Offsets in `text` from 1-based lines and columns."""

    def __init__(self, text: str) -> None:
        self.text = text
        self._starts = [0, *(m.end() for m in re.finditer("\n", text))]

    def offset(self, line: int, column: int) -> int:
        line = min(max(line, 1), len(self._starts))
        return min(self._starts[line - 1] + max(column - 1, 0), len(self.text))

    def line_end(self, line: int) -> int:
        """The offset just past `line`'s last character, before its newline."""
        if line >= len(self._starts):
            return len(self.text)
        return self._starts[line] - 1
