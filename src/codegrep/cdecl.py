"""Clean up the names ast-grep reports for C and C++ declarators.

A rule's `$NAME` is the declarator's source text, so it carries whatever sits
between the tokens: a qualified name broken after `::` keeps the newline and
indent (`basic_string<T>::\\n  swap`), a comment or an `#ifdef` line inside it
is kept, and a declaration that starts with a macro tree-sitter cannot expand
(`_GLIBCXX20_CONSTEXPR pair<A, B> minmax(...)`) is read with the macro as the
type, so the return type becomes part of the declarator (`pair<A, B>\\n minmax`).
"""

from __future__ import annotations

import re
from typing import Final

# Comments, and preprocessor lines, inside a declarator's text.
_NOISE: Final = re.compile(r"/\*.*?\*/|//[^\n]*|^[ \t]*#[^\n]*", re.DOTALL | re.MULTILINE)
_AFTER_SCOPE: Final = re.compile(r"::\s+")
_OPERATOR: Final = re.compile(r"(?<![\w$])operator(?![\w$])")
_TEMPLATE_ARGS: Final = re.compile(r"<[^<>]*>")
_OPEN: Final = frozenset("<([")
_CLOSE: Final = frozenset(">)]")


def needs_cleaning(name: str) -> bool:
    return any(c.isspace() for c in name) or "/" in name or "#" in name


def declarator_name(raw: str) -> str:
    """The name a declarator defines: `A<T>::f`, `::g`, `operator new`, with no type before it.

    A type that ended up in front is separated from the name by whitespace
    outside any `<>`, `()` or `[]`, so the last such token is the name; a
    multi-word operator (`operator new[]`, `operator<<`) is kept whole, with
    the class it is qualified by.
    """
    text = _AFTER_SCOPE.sub("::", _NOISE.sub(" ", raw)).strip()
    if (op := _OPERATOR.search(text)) is not None:
        head, tail = text[: op.start()], text[op.start() :]
        scope = "" if not head or head[-1].isspace() else _last_token(head)
        return " ".join(f"{scope}{tail}".split())
    return " ".join(_last_token(text).split())


def _last_token(text: str) -> str:
    """The last run of `text` not split by whitespace at bracket depth 0."""
    depth = 0
    start = 0
    for i, c in enumerate(text):
        if c in _OPEN:
            depth += 1
        elif c in _CLOSE:
            depth = max(0, depth - 1)
        elif c.isspace() and depth == 0:
            start = i + 1
    return text[start:]


def without_template_args(name: str) -> str:
    """`B<T>::swap` as `B::swap`, `S<A, B<C>>` as `S`.

    A class template's members are defined with its arguments, and a
    specialisation's name carries them, but the name being defined is the part
    without them.
    """
    while (stripped := _TEMPLATE_ARGS.sub("", name)) != name:
        name = stripped
    return name


_COMMENT: Final = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_SPACE_INSIDE: Final = re.compile(r"(?<=<)\s+|\s+(?=[>,])|,\s*(?=>)")


def one_line(name: str) -> str:
    """A name that spans lines (a Rust `impl` over a multi-line generic type), on one.

    Comments are dropped, whitespace runs become one space, and none is kept just
    inside `<>` or before a comma, nor a trailing comma before `>`.
    """
    return _SPACE_INSIDE.sub("", " ".join(_COMMENT.sub(" ", name).split()))
