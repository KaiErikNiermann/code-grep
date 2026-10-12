"""Pure model behaviour -- no subprocesses, so these run everywhere."""

from __future__ import annotations

import pytest

from codegrep.models import Outline, Position, Span, Symbol, SymbolKind


def _sym(name: str, start: int, end: int, members: tuple[Symbol, ...] = ()) -> Symbol:
    return Symbol(
        name=name,
        kind=SymbolKind.FUNCTION,
        raw_kind="function",
        span=Span(start, end),
        signature="",
        file="f.py",
        name_line=start,
        name_column=5,
        members=members,
    )


class TestSpan:
    @pytest.mark.parametrize(
        ("line", "expected"), [(4, False), (5, True), (7, True), (10, True), (11, False)]
    )
    def test_contains_is_inclusive(self, line: int, expected: bool) -> None:
        assert Span(5, 10).contains(line) is expected

    def test_length_counts_both_endpoints(self) -> None:
        assert Span(5, 10).length == 6
        assert Span(7, 7).length == 1

    def test_str_collapses_single_line(self) -> None:
        assert str(Span(7, 7)) == "7"
        assert str(Span(7, 9)) == "7-9"


class TestOutlineEnclosing:
    def test_picks_innermost_symbol(self) -> None:
        inner = _sym("method", 12, 15)
        outer = _sym("Class", 10, 30, members=(inner,))
        o = Outline(file="f.py", language="Python", symbols=(outer,))
        # The tightest span wins -- otherwise a hit in a 6-line method would
        # print its entire 200-line class.
        assert (got := o.enclosing(13)) is not None
        assert got.name == "method"

    def test_falls_back_to_outer_when_between_members(self) -> None:
        inner = _sym("method", 12, 15)
        outer = _sym("Class", 10, 30, members=(inner,))
        o = Outline(file="f.py", language="Python", symbols=(outer,))
        assert (got := o.enclosing(20)) is not None
        assert got.name == "Class"

    def test_returns_none_outside_every_span(self) -> None:
        o = Outline(file="f.py", language="Python", symbols=(_sym("f", 10, 20),))
        assert o.enclosing(3) is None

    def test_flat_includes_descendants(self) -> None:
        o = Outline(
            file="f.py",
            language="Python",
            symbols=(_sym("C", 1, 20, members=(_sym("m", 2, 5), _sym("n", 6, 9))),),
        )
        assert {s.name for s in o.flat()} == {"C", "m", "n"}


def test_position_renders_as_lsp_coordinates() -> None:
    assert str(Position(file="a/b.py", line=12, character=5)) == "a/b.py:12:5"


def test_symbol_position_uses_name_column() -> None:
    assert _sym("f", 10, 20).position == Position(file="f.py", line=10, character=5)
