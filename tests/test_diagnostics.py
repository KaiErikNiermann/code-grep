"""Parser tests against captured real-world output shapes.

Each fixture is the literal text the toolchain emits -- these are the exact
shapes the hand-written `grep '^error'` filters in the session logs were aimed
at, including the cases those filters get wrong.
"""

from __future__ import annotations

from codegrep.diagnostics import (
    parse_all,
    parse_eslint,
    parse_gcc,
    parse_ocaml,
    parse_pyright,
    parse_pytest,
    parse_ruff,
    parse_rustc,
    parse_tsc,
)
from codegrep.models import Severity

RUSTC = """\
   Compiling foo v0.1.0 (/home/x/foo)
error[E0308]: mismatched types
  --> src/main.rs:5:9
   |
 5 |     let x: u32 = "hello";
   |            ---   ^^^^^^^ expected `u32`, found `&str`
warning: unused variable: `y`
  --> src/lib.rs:12:5
error: aborting due to 1 previous error
"""


class TestRustc:
    def test_recovers_location_from_following_arrow_line(self) -> None:
        # The whole point: `grep '^error'` keeps the message and discards the
        # `-->` line, so the file and line are lost.
        diags = parse_rustc(RUSTC)
        assert (d := diags[0]).file == "src/main.rs"
        assert (d.line, d.column) == (5, 9)
        assert d.code == "E0308"
        assert d.message == "mismatched types"
        assert d.severity is Severity.ERROR

    def test_captures_warnings_too(self) -> None:
        warn = [d for d in parse_rustc(RUSTC) if d.severity is Severity.WARNING]
        assert len(warn) == 1
        assert warn[0].file == "src/lib.rs"

    def test_drops_the_aborting_summary_line(self) -> None:
        assert not any("aborting" in d.message for d in parse_rustc(RUSTC))


class TestTsc:
    def test_parses_both_paren_and_colon_forms(self) -> None:
        diags = parse_tsc(
            "src/app.ts(12,5): error TS2322: Type 'string' is not assignable.\n"
            "src/util.ts:40:11 - error TS2554: Expected 2 arguments, but got 1.\n"
        )
        assert [(d.file, d.line, d.column, d.code) for d in diags] == [
            ("src/app.ts", 12, 5, "TS2322"),
            ("src/util.ts", 40, 11, "TS2554"),
        ]


class TestPyright:
    def test_splits_rule_name_out_of_the_message(self) -> None:
        (d,) = parse_pyright(
            '  /x/a.py:12:5 - error: Cannot access attribute "foo" (reportAttributeAccessIssue)\n'
        )
        assert d.code == "reportAttributeAccessIssue"
        assert d.message.endswith('"foo"')
        assert "(report" not in d.message


class TestOthers:
    def test_ruff(self) -> None:
        (d,) = parse_ruff("src/a.py:3:1: F401 `os` imported but unused\n")
        assert (d.file, d.line, d.code) == ("src/a.py", 3, "F401")

    def test_gcc(self) -> None:
        (d,) = parse_gcc("main.c:10:3: error: expected ';' before '}' token\n")
        assert (d.file, d.line, d.column) == ("main.c", 10, 3)

    def test_ocaml_pairs_location_line_with_following_severity_line(self) -> None:
        diags = parse_ocaml(
            'File "src/auxl.ml", line 120, characters 4-9:\nError: Unbound value foo\n'
            'File "src/g.ml", line 7, characters 0-3:\nWarning 26: unused variable x.\n'
        )
        assert (diags[0].file, diags[0].line) == ("src/auxl.ml", 120)
        assert diags[0].severity is Severity.ERROR
        assert diags[1].severity is Severity.WARNING

    def test_pytest(self) -> None:
        (d,) = parse_pytest("FAILED tests/test_x.py::test_y - AssertionError: assert 1 == 2\n")
        assert (d.file, d.code) == ("tests/test_x.py", "test_y")

    def test_eslint_attaches_messages_to_the_preceding_file_header(self) -> None:
        diags = parse_eslint(
            "src/a.ts\n  12:5  error  Unexpected any  @typescript-eslint/no-explicit-any\n"
        )
        assert (diags[0].file, diags[0].line, diags[0].code) == (
            "src/a.ts",
            12,
            "@typescript-eslint/no-explicit-any",
        )


class TestAutoDetect:
    def test_handles_three_toolchains_in_one_log(self) -> None:
        # A single hand-written grep cannot do this; it is the reason auto-detect
        # runs every parser rather than picking one.
        diags = parse_all(
            "src/a.py:3:1: F401 `os` imported but unused\n"
            "FAILED tests/test_x.py::test_y - AssertionError\n"
            "error[E0433]: failed to resolve\n  --> src/main.rs:9:5\n"
        )
        assert {d.tool for d in diags} == {"ruff", "pytest", "cargo"}

    def test_deduplicates_overlapping_parser_claims(self) -> None:
        # ruff and cc share the `file:line:col:` prefix shape.
        diags = parse_all("src/a.py:3:1: F401 `os` imported but unused\n")
        assert len(diags) == 1

    def test_empty_input_is_empty_output(self) -> None:
        assert parse_all("") == ()

    def test_unknown_tool_raises(self) -> None:
        import pytest

        with pytest.raises(ValueError, match="unknown tool"):
            parse_all("x", tool="nope")
