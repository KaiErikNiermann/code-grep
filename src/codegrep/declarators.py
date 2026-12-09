"""Every name a field declaration declares, where ast-grep lists only the first.

ast-grep's default field rules (0.51.0) bind `$NAME` to the first declarator, and
once a member has matched, its subtree is skipped (`collect_scoped_members` in
`crates/outline/src/combined_extractor.rs`), so no outline rule can list the
rest: `int x, y;` lists `x` alone. Each later name is read here from the
declaration's text, split at its top-level commas, and listed as a member of
its own beside the first, positioned at its name.
"""

from __future__ import annotations

import re
from typing import Final

from codegrep import jsonio
from codegrep.jsonio import JsonObject, JsonValue
from codegrep.lines import characters

LANGUAGES: Final = frozenset({"Java", "CSharp", "C", "Cpp", "Go"})
_DECLARATIONS: Final = frozenset({"field_declaration", "constant_declaration"})
_FIELD_KINDS: Final = frozenset({"field", "constant"})
# The declarator's name: after any `*` and `&` of a C pointer or reference.
_NAME: Final = re.compile(rb"[\s*&]*([A-Za-z_]\w*)")
_OPEN: Final = b"([{<"
_CLOSE: Final = b")]}>"
_QUOTES: Final = b"\"'`"
_COMMA: Final = ord(",")
_BACKSLASH: Final = ord("\\")
_BACKTICK: Final = ord("`")


def with_later_declarators(items: list[JsonValue], source: bytes) -> list[JsonValue]:
    """`items` with each field declaration's later names added beside its first."""
    return [_item(jsonio.obj(i), source) for i in items]


def _item(item: JsonObject, source: bytes) -> JsonObject:
    members = jsonio.get_array(item, "members")
    if not members:
        return item
    out: list[JsonValue] = []
    for member in map(jsonio.obj, members):
        out.append(member)
        out.extend(_later(member, source))
    return {**item, "members": out}


def _later(member: JsonObject, source: bytes) -> list[JsonObject]:
    if (
        jsonio.get_str(member, "astKind") not in _DECLARATIONS
        or jsonio.get_str(member, "symbolType") not in _FIELD_KINDS
    ):
        return []
    offsets = jsonio.get_obj(jsonio.get_obj(member, "range"), "byteOffset")
    start, end = jsonio.get_int(offsets, "start"), jsonio.get_int(offsets, "end")
    first, *later = _parts(source[start:end])
    # The first part holds the first name, unless a rewrite parsed other text:
    # `DECLARE_FLEX_ARRAY(int, b);` read as `int  b ;` is `int, b);` in the file,
    # and its comma is no second declarator.
    if not re.search(rb"\b%s\b" % re.escape(jsonio.get_str(member, "name").encode()), first[1]):
        return []
    return [
        _at(member, source, start + at + offset, name)
        for at, part in later
        if (found := _name(part)) is not None
        for offset, name in [found]
    ]


def _name(part: bytes) -> tuple[int, str] | None:
    """The offset and text of the name a declarator part starts with, past any
    comments, `*` and `&`."""
    i = 0
    while i < len(part):
        if part[i : i + 1].isspace():
            i += 1
        elif part.startswith((b"//", b"/*"), i):
            i = _skipped(part, i)
        else:
            break
    m = _NAME.match(part, i)
    return None if m is None else (m.start(1), m[1].decode())


def _parts(text: bytes) -> list[tuple[int, bytes]]:
    """`text` split at the commas outside brackets, string literals and comments,
    with each part's offset."""
    parts: list[tuple[int, bytes]] = []
    depth = begin = i = 0
    while i < len(text):
        if (after := _skipped(text, i)) > i:
            i = after
            continue
        c = text[i]
        if c in _OPEN:
            depth += 1
        elif c in _CLOSE:
            # `>` in an initializer (`x = a > b`) must not go below the top level.
            depth = max(depth - 1, 0)
        elif c == _COMMA and depth == 0:
            parts.append((begin, text[begin:i]))
            begin = i + 1
        i += 1
    parts.append((begin, text[begin:]))
    return parts


def _skipped(text: bytes, i: int) -> int:
    """The offset after the comment or string literal starting at `i`, or `i`."""
    if text.startswith(b"//", i):
        end = text.find(b"\n", i)
        return len(text) if end == -1 else end
    if text.startswith(b"/*", i):
        end = text.find(b"*/", i + 2)
        return len(text) if end == -1 else end + 2
    quote = text[i]
    if quote not in _QUOTES:
        return i
    j = i + 1
    while j < len(text) and text[j] != quote:
        j += 2 if text[j] == _BACKSLASH and quote != _BACKTICK else 1
    return min(j + 1, len(text))


def _at(member: JsonObject, source: bytes, offset: int, name: str) -> JsonObject:
    line = source.count(b"\n", 0, offset)
    column = characters(source[source.rfind(b"\n", 0, offset) + 1 : offset])
    rng = jsonio.get_obj(member, "range")
    return {
        **member,
        "name": name,
        "range": {
            **rng,
            "byteOffset": {**jsonio.get_obj(rng, "byteOffset"), "start": offset},
            "start": {"line": line, "column": column},
        },
    }
