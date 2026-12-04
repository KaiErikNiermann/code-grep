"""Parser tests against captured real-world output shapes.

Each fixture is the literal text the toolchain emits -- these are the exact
shapes the hand-written `grep '^error'` filters in the session logs were aimed
at, including the cases those filters get wrong.
"""

from __future__ import annotations

from pathlib import Path

from codegrep.diagnostics import (
    parse_all,
    parse_eslint,
    parse_gcc,
    parse_ocaml,
    parse_pyrefly,
    parse_pyright,
    parse_pytest,
    parse_ruff,
    parse_rustc,
    parse_tsc,
    parse_xenon,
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


FIXTURES = Path(__file__).parent / "fixtures" / "diagnostics"
PYREFLY_EXPECTED = (
    ("error", "sub dir/bad.py", 10, 9, "missing-override-decorator"),
    ("error", "sub dir/bad.py", 11, 16, "bad-return"),
    ("warning", "sub dir/bad.py", 15, 16, "unknown-name"),
)


class TestPyrefly:
    # Both captured from pyrefly 1.5.0 on one file, in a directory with a space.
    def test_full_text_takes_the_location_from_the_arrow_line(self) -> None:
        diags = parse_pyrefly((FIXTURES / "pyrefly-full.txt").read_text())
        assert [(d.severity.value, d.file, d.line, d.column, d.code) for d in diags] == list(
            PYREFLY_EXPECTED
        )
        assert diags[2].message == "Could not find name `undefined_name`"

    def test_min_text_gives_the_same_diagnostics(self) -> None:
        full = parse_pyrefly((FIXTURES / "pyrefly-full.txt").read_text())
        assert parse_pyrefly((FIXTURES / "pyrefly-min.txt").read_text()) == full

    def test_progress_and_summary_lines_are_not_diagnostics(self) -> None:
        assert parse_pyrefly(" INFO Checking project configured at `/p/pyproject.toml`\n") == ()
        assert parse_pyrefly(" INFO 2 errors (1 warning)\n") == ()

    def test_is_auto_detected_once(self) -> None:
        diags = parse_all((FIXTURES / "pyrefly-full.txt").read_text())
        assert [d.tool for d in diags] == ["pyrefly"] * 3


# `ruff check` in its default `full` format (ruff 0.16): the code and message
# head each diagnostic, and the location sits on the following `-->` line.
RUFF_FULL = """\
F401 [*] `os` imported but unused
 --> src/a.py:1:8
  |
1 | import os
  |        ^^
2 | def f():
  |
help: Remove unused import: `os`
  |
  - import os
1 | def f():
  |

F821 Undefined name `NOPE`
 --> src/a.py:3:12
  |
3 |     return NOPE
  |            ^^^^

invalid-syntax: Expected a parameter or the end of the parameter list
 --> src/syn.py:1:7
  |
1 | def g(:
  |       ^

Found 3 errors.
[*] 1 fixable with the `--fix` option.
"""


class TestRuff:
    def test_concise(self) -> None:
        (d,) = parse_ruff("src/a.py:3:1: F401 `os` imported but unused\n")
        assert (d.file, d.line, d.code) == ("src/a.py", 3, "F401")

    def test_full_format_recovers_location_from_following_arrow_line(self) -> None:
        diags = parse_ruff(RUFF_FULL)
        assert [(d.file, d.line, d.column, d.code) for d in diags] == [
            ("src/a.py", 1, 8, "F401"),
            ("src/a.py", 3, 12, "F821"),
            ("src/syn.py", 1, 7, "invalid-syntax"),
        ]
        assert diags[0].message == "[*] `os` imported but unused"

    def test_concise_syntax_error_has_no_rule_code(self) -> None:
        (d,) = parse_ruff("src/syn.py:1:7: invalid-syntax: Expected a parameter\n")
        assert (d.line, d.column, d.code, d.message) == (
            1,
            7,
            "invalid-syntax",
            "Expected a parameter",
        )

    def test_does_not_claim_rustc_heads(self) -> None:
        assert parse_ruff(RUSTC) == ()

    def test_auto_detect_reports_full_format_once(self) -> None:
        assert [d.tool for d in parse_all(RUFF_FULL)] == ["ruff"] * 3


class TestOthers:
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

    def test_xenon_every_infraction_form(self) -> None:
        # Message formats from xenon 0.9.3, `xenon/core.py` `find_infractions`,
        # as `logging` prints them (known issue 50).
        diags = parse_xenon(
            'ERROR:xenon:block "src/codegrep/paths.py:23 check_paths" has a rank of B\n'
            'ERROR:xenon:src/a.py:9 "K.m" block has a rank of D\n'
            "ERROR:xenon:module 'src/b.py' has a rank of C\n"
            "ERROR:xenon:'src/c.py' module has a rank of C\n"
            "ERROR:xenon:average complexity is ranked B\n"
            "WARNING:xenon:cannot parse src/d.py: invalid syntax\n"
        )
        assert [(d.file, d.line, d.code) for d in diags] == [
            ("src/codegrep/paths.py", 23, "rank-B"),
            ("src/a.py", 9, "rank-D"),
            ("src/b.py", None, "rank-C"),
            ("src/c.py", None, "rank-C"),
            (None, None, None),
        ]
        assert "check_paths" in diags[0].message
        assert all(d.severity is Severity.ERROR for d in diags)

    def test_xenon_is_auto_detected(self) -> None:
        (d,) = parse_all('ERROR:xenon:block "src/x.py:7 f" has a rank of C\n')
        assert (d.tool, d.file, d.line) == ("xenon", "src/x.py", 7)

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

    def test_ansi_colour_codes_do_not_hide_diagnostics(self) -> None:
        coloured = "\033[0m\033[91merror[E0308]: mismatched types\033[0m\n  --> src/main.rs:71:4\n"
        assert parse_all(coloured) == parse_all(
            "error[E0308]: mismatched types\n  --> src/main.rs:71:4\n"
        )
        assert parse_all(coloured, tool="cargo")

    def test_empty_input_is_empty_output(self) -> None:
        assert parse_all("") == ()

    def test_unknown_tool_raises(self) -> None:
        import pytest

        with pytest.raises(ValueError, match="unknown tool"):
            parse_all("x", tool="nope")
