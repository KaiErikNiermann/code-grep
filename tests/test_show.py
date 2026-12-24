"""Target parsing and node-bounded resolution.

The resolution tests need a real parser, so they are skipped without ast-grep
rather than mocked -- a mocked outline would test the mock, not the behaviour
that matters (that a read stops exactly at a definition's last line).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from codegrep.show import WHOLE_FILE_LIMIT, TargetError, parse_target, resolve

pytestmark = pytest.mark.usefixtures("has_ast_grep")


class TestParseTarget:
    def test_bare_file(self) -> None:
        t = parse_target("src/a.py")
        assert (t.file, t.line, t.symbol) == ("src/a.py", None, None)

    def test_file_and_line(self) -> None:
        t = parse_target("src/a.py:42")
        assert (t.file, t.line, t.symbol) == ("src/a.py", 42, None)

    def test_accepts_the_line_col_form_that_rg_and_cg_emit(self) -> None:
        # So a location can be copied straight out of `cg find` output.
        t = parse_target("src/a.py:42:9")
        assert (t.file, t.line) == ("src/a.py", 42)

    def test_file_and_symbol(self) -> None:
        t = parse_target("src/a.py@Greeter.greet")
        assert (t.file, t.symbol) == ("src/a.py", "Greeter.greet")

    def test_windows_style_drive_letter_is_not_read_as_a_line(self) -> None:
        assert parse_target("C:/x/a.py").file == "C:/x/a.py"


class TestResolve:
    def test_symbol_lookup_bounds_the_read_to_the_definition(
        self, py_file: Path, has_ast_grep: bool
    ) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        exc = resolve(parse_target(f"{py_file}@free_function"))
        assert exc.lines[0].startswith("def free_function")
        assert exc.lines[-1].strip() == "return total"
        # Crucially: the read stops at the definition, not N lines later.
        assert "TRAILING" not in "\n".join(exc.lines)

    def test_line_inside_a_method_resolves_to_that_method(
        self, py_file: Path, has_ast_grep: bool
    ) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        joined_line = next(
            i for i, ln in enumerate(py_file.read_text().splitlines(), 1) if "joined = " in ln
        )
        exc = resolve(parse_target(f"{py_file}:{joined_line}"))
        assert exc.symbol is not None
        assert exc.symbol.name == "greet"
        assert exc.span.contains(joined_line)
        assert exc.lines[0].strip().startswith("def greet")

    def test_dotted_symbol_path(self, py_file: Path, has_ast_grep: bool) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        exc = resolve(parse_target(f"{py_file}@Greeter.shout"))
        assert exc.symbol is not None
        assert exc.symbol.name == "shout"

    def test_dotted_path_wins_over_a_nested_dotted_name(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        # From OCaml's pr6752_bad.ml: `type Common.msg += ...` inside `M1` is named
        # `Common.msg`, and that exact name won over module `Common`'s `msg`.
        path = tmp_path / "m.ml"
        path.write_text(
            "module Common = struct\n  type msg = ..\nend\n\n"
            "module M1 = struct\n  type Common.msg += Reload of string\nend\n"
        )
        assert resolve(parse_target(f"{path}@Common.msg")).span.start == 2
        assert resolve(parse_target(f"{path}@M1.Common.msg")).span.start == 6

    def test_rust_resolves_through_the_same_path(self, rs_file: Path, has_ast_grep: bool) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        exc = resolve(parse_target(f"{rs_file}@area"))
        assert exc.lines[0].startswith("pub fn area")
        assert exc.lines[-1].strip() == "}"

    def test_context_pads_symmetrically(self, py_file: Path, has_ast_grep: bool) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        tight = resolve(parse_target(f"{py_file}@free_function"))
        padded = resolve(parse_target(f"{py_file}@free_function"), context=2)
        assert padded.span.start == tight.span.start - 2
        assert padded.span.end == tight.span.end + 2

    @pytest.mark.parametrize(("context", "span"), [(0, (5, 5)), (2, (3, 7)), (99, (1, 9))])
    def test_context_with_a_line_is_a_window_around_that_line(
        self, tmp_path: Path, has_ast_grep: bool, context: int, span: tuple[int, int]
    ) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        path = tmp_path / "long.py"
        path.write_text("def f():\n" + "".join(f"    v{i} = {i}\n" for i in range(8)))
        exc = resolve(parse_target(f"{path}:5"), context=context)
        assert (exc.span.start, exc.span.end) == span
        assert exc.symbol is not None
        assert exc.symbol.name == "f"

    def test_module_level_line_falls_back_to_a_window(
        self, py_file: Path, has_ast_grep: bool
    ) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        exc = resolve(parse_target(f"{py_file}:2"), window=6)
        assert exc.symbol is None or exc.symbol.span.contains(2)
        assert "window" in exc.reason or exc.symbol is not None

    def test_missing_file_raises(self) -> None:
        with pytest.raises(TargetError, match="no such file"):
            resolve(parse_target("does/not/exist.py"))

    def test_unknown_symbol_lists_known_names(self, py_file: Path, has_ast_grep: bool) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        with pytest.raises(TargetError, match="Known:"):
            resolve(parse_target(f"{py_file}@nope"))

    def test_out_of_range_line_raises(self, py_file: Path) -> None:
        with pytest.raises(TargetError, match="out of range"):
            resolve(parse_target(f"{py_file}:99999"))

    def test_short_whole_file_is_allowed(self, py_file: Path) -> None:
        exc = resolve(parse_target(str(py_file)))
        assert exc.reason == "whole file"
        assert exc.span.start == 1

    def test_long_whole_file_is_refused_and_points_at_outline(self, tmp_path: Path) -> None:
        big = tmp_path / "big.py"
        big.write_text("\n".join(f"x = {i}" for i in range(WHOLE_FILE_LIMIT + 50)))
        with pytest.raises(TargetError, match="cg outline"):
            resolve(parse_target(str(big)))
