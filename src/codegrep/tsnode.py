"""Line and column arithmetic for the outliners that read a file with py-tree-sitter.

tree-sitter counts rows from 0 and columns in bytes; an outline counts lines from
1 and columns in characters. `SourceLines` converts one to the other for the
file a tree was parsed from.
"""

from __future__ import annotations

from dataclasses import replace

from tree_sitter import Node

from codegrep.lines import BOM, characters
from codegrep.models import Outline, Span, Symbol


class SourceLines:
    def __init__(self, path: str, source: bytes) -> None:
        self.path = path
        # Split where tree-sitter counts a row, at `\n` only: `str.splitlines` also
        # breaks at a form feed, `\x1c`-`\x1e`, `\x85` and U+2028, which shifted every
        # later line's signature and column.
        self._raw = source.split(b"\n")

    def span(self, start: Node, end: Node | None = None) -> Span:
        """Lines from `start`'s first to `end`'s last (`end` defaults to `start`)."""
        last_node = end or start
        first = start.start_point.row + 1
        # A node that ends at column 0 ended on the line before: its last newline.
        last = last_node.end_point.row + (0 if last_node.end_point.column == 0 else 1)
        return Span(start=first, end=max(first, last))

    def line(self, line_1: int) -> str:
        """Line `line_1` (1-indexed) as text, without its line ending."""
        raw = self._raw[line_1 - 1] if 0 < line_1 <= len(self._raw) else b""
        raw = raw.removeprefix(BOM) if line_1 == 1 else raw
        return raw.decode("utf-8", errors="replace").removesuffix("\r")

    def before(self, node: Node) -> str:
        """The text of `node`'s first line before it."""
        row, col = node.start_point
        raw = self._raw[row] if row < len(self._raw) else b""
        return raw[:col].decode("utf-8", errors="replace")

    def between(self, first: Node, second: Node) -> str | None:
        """The text from `first`'s end to `second`'s start, when both are on one line."""
        (row, start), (end_row, end) = first.end_point, second.start_point
        if row != end_row:
            return None
        raw = self._raw[row] if row < len(self._raw) else b""
        return raw[start:end].decode("utf-8", errors="replace")

    def column(self, node: Node) -> int:
        """1-indexed character column of `node`; tree-sitter counts bytes."""
        row, col = node.start_point
        raw = self._raw[row] if row < len(self._raw) else b""
        # A byte order mark is no column (see `lines.split_lines`).
        if row == 0 and raw.startswith(BOM):
            raw, col = raw[len(BOM) :], max(0, col - len(BOM))
        return characters(raw[:col]) + 1


def text(node: Node) -> str:
    """`node`'s source, with each run of whitespace collapsed to one space."""
    return " ".join((node.text or b"").decode("utf-8", errors="replace").split())


def outline_of(path: str, language: str, symbols: tuple[Symbol, ...], *, members: bool) -> Outline:
    """A file's outline; `members=False` keeps only the top level, as for a directory."""
    if not members:
        symbols = tuple(replace(s, members=()) for s in symbols)
    return Outline(file=path, language=language, symbols=symbols)
