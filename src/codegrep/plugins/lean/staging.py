"""Lean files staged for ast-grep, so `cg ast` does not lose what follows an error.

ast-grep parses a whole file, and in Lean one construct the grammar does not
know can swallow the rest of the file (see `commands`). Each file is staged as:

- a copy in which every command that does not parse is blanked (every byte but
  its newlines made a space), so the commands around it parse as they would on
  their own, at their own positions;
- each blanked command on its own, at its own columns, to be searched by
  itself: ast-grep still matches inside what it could parse.

`public` and `meta` are blanked everywhere, as the grammar does not know them.
Attributes stay, so a pattern can name them.
"""

from __future__ import annotations

import functools

from tree_sitter import Language, Parser, Range

from codegrep.plugins import SearchPart
from codegrep.plugins.lean.commands import Command, split


@functools.cache
def _parser(language: Language) -> Parser:
    return Parser(language)


def parts(source: bytes, language: Language) -> tuple[SearchPart, ...]:
    """The pieces of `source` for ast-grep to search in its place."""
    commands = split(source)
    staged = bytearray(source)
    for command in commands:
        for hidden in command.hidden:
            if not hidden.attribute:
                _blank(staged, hidden.start.byte, hidden.end.byte)
    text = bytes(staged)
    failed = [c for c in commands if _fails(text, c, language)]
    for command in failed:
        _blank(staged, command.start.byte, command.end.byte)
    return (
        SearchPart(bytes(staged), 0),
        *(
            SearchPart(b" " * c.start.column + text[c.start.byte : c.end.byte], c.start.row)
            for c in failed
        ),
    )


def _fails(text: bytes, command: Command, language: Language) -> bool:
    start, end = command.start, command.end
    if end.byte <= start.byte:
        return False
    parser = _parser(language)
    parser.included_ranges = [
        Range((start.row, start.column), (end.row, end.column), start.byte, end.byte)
    ]
    return parser.parse(text).root_node.has_error


def _blank(staged: bytearray, start: int, end: int) -> None:
    """Every byte of `staged[start:end]` but newlines made a space."""
    staged[start:end] = bytes(b if b == 0x0A else 0x20 for b in staged[start:end])
