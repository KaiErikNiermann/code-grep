"""Regression fixtures for the first 52 bugs fixed in `cg`, and the cases next to them.

Each class is named for the bug it guards, numbered in the order they were found. Beyond the issue's own repro, each
also pins the adjacent shapes found by stress-testing the fix: the other spellings,
path shapes, line endings and grammar forms the same bug would have reached.
Sample sources live in `tests/fixtures/`; captured tool output is used verbatim.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from rich.text import Text

from codegrep import astgrep, cachefile, cdecl, lines, plugins, ripgrep, search
from codegrep.cli import run
from codegrep.diagnostics import PARSERS, parse_all
from codegrep.models import Hit, Outline, Span
from codegrep.plugins import compix, redscript
from codegrep.search import SearchOptions
from codegrep.show import parse_target

FIXTURES = Path(__file__).parent / "fixtures"


def _need(flag: bool, name: str) -> None:
    if not flag:
        pytest.skip(f"{name} not installed")


def _cg(
    args: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> tuple[int, str, str]:
    """Run the real entry point; return (exit code, stdout, stderr)."""
    monkeypatch.setattr(sys, "argv", ["cg", *args])
    try:
        run()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 0
    else:
        code = 0
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _outline(path: Path, lang: str | None = None) -> Outline:
    (o,) = astgrep.outline((str(path),), lang=lang)
    return o


def _names(o: Outline) -> list[str]:
    return [s.name for s in o.flat()]


# --- 1. `cg find` validates its paths --------------------------------------------


class TestIssue1FindPaths:
    @pytest.mark.parametrize("order", ["missing_last", "missing_first"])
    def test_one_missing_path_among_real_ones_is_still_an_error(
        self,
        order: str,
        tree: Path,
        tmp_path: Path,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "rg")
        paths = [str(tree), str(tmp_path / "nope")]
        if order == "missing_first":
            paths.reverse()
        code, _, err = _cg(["find", "free_function", *paths], monkeypatch, capsys)
        assert code == 2
        assert "no such path" in err

    def test_broken_symlink_is_a_missing_path(
        self,
        tmp_path: Path,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "rg")
        link = tmp_path / "broken"
        link.symlink_to(tmp_path / "nowhere")
        code, _, err = _cg(["find", "x", str(link)], monkeypatch, capsys)
        assert code == 2
        assert "no such path" in err

    def test_existing_empty_directory_is_no_matches_not_an_error(
        self,
        tmp_path: Path,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "rg")
        (tmp_path / "empty").mkdir()
        code, out, _ = _cg(["find", "x", str(tmp_path / "empty")], monkeypatch, capsys)
        assert (code, out.strip()) == (1, "no matches")

    @pytest.fixture
    def locked(self, tree: Path) -> Iterator[Path]:
        if os.geteuid() == 0:
            pytest.skip("root reads a mode-000 directory anyway")
        d = tree / "locked"
        d.mkdir()
        (d / "c.py").write_text("def free_function(): ...\n")
        d.chmod(0)
        yield d
        d.chmod(0o755)

    @pytest.mark.usefixtures("locked")
    def test_unreadable_subdirectory_with_other_hits_warns(
        self, tree: Path, has_rg: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        # rg exits 2 but still reports the readable hits; dropping its complaint
        # would pass a partial result off as the whole one.
        _need(has_rg, "rg")
        with caplog.at_level(logging.WARNING, logger="codegrep"):
            hits = search.raw_hits("free_function", (str(tree),), SearchOptions())
        assert hits
        assert any("Permission denied" in r.getMessage() for r in caplog.records)

    def test_unreadable_directory_alone_is_an_error(self, locked: Path, has_rg: bool) -> None:
        # Since TASK-2 the path check refuses it before rg runs.
        _need(has_rg, "rg")
        with pytest.raises(RuntimeError, match="cannot read"):
            search.raw_hits("free_function", (str(locked),), SearchOptions())

    @pytest.mark.usefixtures("locked")
    def test_file_walk_past_an_unreadable_subdirectory_warns(
        self, tree: Path, has_rg: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        # The same shape in `rg --files` (directory outlines of GDScript, OCaml, CSS
        # and Svelte): exit 2 with output was taken as success, with no word.
        _need(has_rg, "rg")
        with caplog.at_level(logging.WARNING, logger="codegrep"):
            files = ripgrep.files((str(tree),), ("*.py",))
        assert files
        assert any("Permission denied" in r.getMessage() for r in caplog.records)


# --- 2. BRE habits get a hint, and only when they should -------------------------


class TestIssue2RegexHint:
    @pytest.mark.parametrize(
        ("pattern", "names"),
        [(r"zzz\|yyy", r"\|"), (r"zz\(z\)", r"\("), (r"z\{2\}", r"\{"), (r"z\+", r"\+")],
    )
    def test_each_bre_escape_is_named(
        self,
        pattern: str,
        names: str,
        tree: Path,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "rg")
        code, _, err = _cg(["find", pattern, str(tree)], monkeypatch, capsys)
        assert code == 1
        assert names in err

    @pytest.mark.parametrize(
        "args",
        [
            # `\\|` is an escaped backslash and then a real alternation.
            [r"zzz\\|yyy"],
            # A literal search asked for the backslash on purpose.
            [r"zzz\|", "--fixed"],
            [r"zzz\|", "-F"],
        ],
    )
    def test_no_hint_when_the_escape_is_not_a_bre_habit(
        self,
        args: list[str],
        tree: Path,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "rg")
        _, _, err = _cg(["find", args[0], str(tree), *args[1:]], monkeypatch, capsys)
        assert err == ""


# --- 3. ruff output, in every format and path shape ------------------------------

# What all of ruff's formats report for `tests/fixtures/diagnostics/ruff-*.txt`,
# captured from ruff 0.16.6 on a file under a directory with a space in its name.
RUFF_EXPECTED = {
    ("my dir/bait.py", 1, 1, "I001"),
    ("my dir/bait.py", 1, 8, "F401"),
    ("my dir/bait.py", 3, 12, "F821"),
    ("syn.py", 1, 7, "invalid-syntax"),
    ("syn.py", 1, 8, "invalid-syntax"),
}


class TestIssue3RuffFormats:
    @pytest.mark.parametrize("fmt", ["full", "concise", "grouped", "full-colour"])
    @pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["lf", "crlf"])
    def test_every_format_yields_every_diagnostic(self, fmt: str, eol: str) -> None:
        text = (FIXTURES / "diagnostics" / f"ruff-{fmt}.txt").read_text().replace("\n", eol)
        diags = parse_all(text)
        assert {(d.file, d.line, d.column, d.code) for d in diags} == RUFF_EXPECTED
        assert {d.tool for d in diags} == {"ruff"}

    @pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["lf", "crlf"])
    def test_pylint_format_has_no_column(self, eol: str) -> None:
        text = (FIXTURES / "diagnostics" / "ruff-pylint.txt").read_text().replace("\n", eol)
        diags = parse_all(text)
        assert {(d.file, d.line, d.code) for d in diags} == {
            (f, line, code) for f, line, _, code in RUFF_EXPECTED
        }
        assert {d.column for d in diags} == {None}


# One diagnostic per tool, with `{p}` where the file path goes, reported at line 3
# (cargo at line 71). Every parser must survive every path shape below.
PARSER_SAMPLES = {
    "cargo": "error[E0308]: mismatched types\n  --> {p}:71:4\n",
    "tsc": "{p}(3,5): error TS2322: Type 'x' is not assignable.\n",
    "pyright": '  {p}:3:12 - error: "NOPE" is not defined (reportUndefinedVariable)\n',
    "ruff": "{p}:3:12: F821 Undefined name `NOPE`\n",
    "cc": "{p}:3:12: error: expected ';' before '}}' token\n",
    "ocaml": 'File "{p}", line 3, characters 4-9:\nError: Unbound value x\n',
    "pytest": "FAILED {p}::test_x - AssertionError: boom\n",
    "eslint": "{p}\n  3:12  error  'x' is not defined  no-undef\n",
}
PATH_SHAPES = {
    "plain": "src/m.ts",
    "space": "my dir/m.ts",
    "drive": "C:\\proj\\m.ts",
    "dotslash": "./src/m.ts",
}


class TestIssue3PathShapes:
    @pytest.mark.parametrize("tool", sorted(PARSER_SAMPLES))
    @pytest.mark.parametrize("shape", sorted(PATH_SHAPES))
    @pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["lf", "crlf"])
    def test_parser_keeps_the_whole_path(self, tool: str, shape: str, eol: str) -> None:
        path = PATH_SHAPES[shape]
        text = PARSER_SAMPLES[tool].format(p=path).replace("\n", eol)
        # Through `parse_all`, as `cg errors -t TOOL` runs it, so input cleanup counts.
        (d,) = parse_all(text, tool=tool)
        assert d.file == path
        if tool != "pytest":
            assert d.line == (71 if tool == "cargo" else 3)

    @pytest.mark.parametrize(
        "header",
        [
            "/abs/src/a.mjs",
            "/abs/src/a.cjs",
            "/abs/src/a.mts",
            "/abs/src/App.vue",
            "/abs/src/routes/+page.svelte",
            "/abs/src/[id]/a.ts",
        ],
    )
    def test_eslint_header_is_any_linted_file(self, header: str) -> None:
        (d,) = PARSERS["eslint"](f"{header}\n  3:12  error  x is not defined  no-undef\n")
        assert (d.file, d.line, d.code) == (header, 3, "no-undef")


# --- 4. ripgrep's own flag spellings ---------------------------------------------


class TestIssue4FindFlags:
    @pytest.mark.parametrize("flag", ["--fixed", "--fixed-strings", "-F"])
    def test_fixed_string_spellings(
        self,
        flag: str,
        tmp_path: Path,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "rg")
        (tmp_path / "a.txt").write_text("call foo(x)\n")
        code, out, _ = _cg(["find", flag, "foo(", str(tmp_path)], monkeypatch, capsys)
        assert code == 0
        assert "call foo(x)" in out

    @pytest.mark.parametrize("flag", ["--word", "--word-regexp", "-W", "-w"])
    def test_whole_word_spellings(
        self,
        flag: str,
        tmp_path: Path,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "rg")
        (tmp_path / "a.txt").write_text("food\nfoo bar\n")
        code, out, _ = _cg(["find", flag, "foo", str(tmp_path)], monkeypatch, capsys)
        assert code == 0
        assert "foo bar" in out
        assert "food" not in out

    @pytest.mark.parametrize("args", [["-A", "-1"], ["-B", "-1"], ["-C", "-1"], ["-m", "0"]])
    def test_nonsense_counts_are_usage_errors(
        self,
        args: list[str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        code, _, err = _cg(["find", "x", str(tmp_path), *args], monkeypatch, capsys)
        assert code == 2
        # Typer's wording for the bound moved from click's "not in the range" to
        # "greater than or equal to" (0.29); the error box may wrap it.
        text = " ".join(Text.from_ansi(err).plain.replace("│", " ").split())
        assert re.search(r"range|greater than or equal to", text), text

    def test_context_does_not_leak_across_files(self, tmp_path: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        (tmp_path / "a.txt").write_text("x = 1\nhit\n")
        (tmp_path / "b.txt").write_text("hit\ny\n")
        opts = SearchOptions(before_context=2, after_context=2)
        hits = {h.file: h for h in search.find("hit", (str(tmp_path),), opts, annotated=False)}
        a, b = hits[str(tmp_path / "a.txt")], hits[str(tmp_path / "b.txt")]
        assert ([c.text for c in a.before], a.after) == (["x = 1"], ())
        assert (b.before, [c.text for c in b.after]) == ((), ["y"])


# --- 6. shell outlines, whatever the file is called ------------------------------

SHELL_FUNCTIONS = [
    "plain",
    "kw",
    "kw_paren",
    "my-dash",
    "ns::colon",
    "sub_shell",
    "outer",
    "inner",
    "spaced",
]


class TestIssue6ShellOutline:
    def test_every_definition_form_is_listed(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(FIXTURES / "shell" / "forms.sh")
        # `fake() {...}` inside a heredoc is text, not a function.
        assert _names(o) == SHELL_FUNCTIONS

    def test_spans_cover_multi_line_bodies(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        spans = {
            s.name: (s.span.start, s.span.end)
            for s in _outline(FIXTURES / "shell" / "forms.sh").flat()
        }
        assert spans["outer"] == (8, 11)
        assert spans["spaced"] == (15, 17)

    @pytest.mark.parametrize("lang", [None, "bash"])
    def test_extensionless_script_is_outlined_by_its_shebang(
        self, lang: str | None, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(FIXTURES / "shell" / "bin-script", lang=lang)
        assert o.language == "Bash"
        assert _names(o) == SHELL_FUNCTIONS

    def test_env_dash_s_shebang_with_versioned_interpreter(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(FIXTURES / "shell" / "py-tool")
        assert (o.language, _names(o)) == ("Python", ["go"])

    def test_unrecognised_file_named_explicitly_is_an_error_not_empty(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        notes = FIXTURES / "shell" / "notes.txt"
        code, out, err = _cg(["outline", str(notes)], monkeypatch, capsys)
        assert code == 2
        assert "does not recognise" in err
        assert "no symbols" not in out

    def test_unrecognised_file_inside_a_directory_is_skipped(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        outlines = astgrep.outline((str(FIXTURES / "shell"),))
        assert all(not o.file.endswith("notes.txt") for o in outlines)

    def test_show_by_name_in_an_extensionless_script(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        target = f"{FIXTURES / 'shell' / 'bin-script'}@outer"
        code, out, _ = _cg(["show", target], monkeypatch, capsys)
        assert code == 0
        assert "inner() { echo g; }" in out


# --- 7. decorator and attribute lines name what they decorate --------------------

DECORATOR_CASES = [
    # (fixture, line, expected enclosing symbol or None)
    ("deco.py", 4, "handler"),  # first of a stack
    ("deco.py", 5, "handler"),  # second of a stack, opening a call
    ("deco.py", 6, "handler"),  # continuation line of that call
    ("deco.py", 8, "handler"),  # its closing paren
    ("deco.py", 15, "p"),  # method decorator inside a class
    ("deco.py", 19, "s"),
    ("deco.py", 24, "D"),  # class decorator
    ("deco.py", 29, None),  # dangling decorator at end of file
    ("deco.rs", 1, None),  # inner attribute belongs to the module, not the next item
    ("deco.rs", 3, "S"),  # multi-line derive
    ("deco.rs", 4, "S"),
    ("deco.rs", 6, "S"),
    ("deco.rs", 9, "tests"),
    ("deco.rs", 11, "t"),  # attribute inside a module
    ("deco.ts", 1, "Comp"),  # TS class spans already include their decorators
    ("deco.ts", 2, "Comp"),
    ("deco.ts", 3, "Comp"),
    ("deco.ts", 5, "name"),  # decorator on the field's own line
    ("deco.ts", 6, "onClick"),
    ("signature.py", 1, "f"),
    ("signature.py", 3, "f"),  # a multi-line `def f(` is not a decorator's bracket
    ("signature.py", 5, "f"),
]


class TestIssue7Decorators:
    @pytest.mark.parametrize(("fixture", "line", "expected"), DECORATOR_CASES)
    def test_enclosing_symbol(
        self, fixture: str, line: int, expected: str | None, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        path = FIXTURES / "decorators" / fixture
        text = path.read_text().splitlines()[line - 1]
        (hit,) = search.annotate((Hit(file=str(path), line=line, column=1, text=text),))
        assert (hit.enclosing.name if hit.enclosing else None) == expected


# --- 8. terminal noise around diagnostics ----------------------------------------


class TestIssue8TerminalNoise:
    @pytest.mark.parametrize(
        "text",
        [
            "error[E0308]: mismatched types\r\n  --> src/main.rs:71:4\r\n",
            "\x1b[0m\x1b[91merror[E0308]: mismatched types\x1b[0m\r\n  --> src/main.rs:71:4\r\n",
            # A progress bar redrawn with a bare `\r` keeps only its final state.
            "Compiling 10%\rCompiling 100%\nerror[E0308]: mismatched types\n  --> src/main.rs:71:4\n",
            # Erase-line and cursor-column codes, as a TTY-captured CI log carries.
            "\x1b[2K\x1b[1Gerror[E0308]: mismatched types\n  --> src/main.rs:71:4\n",
            # OSC 8 hyperlink around the path (cargo/ruff `--hyperlinks`).
            "error[E0308]: mismatched types\n  --> \x1b]8;;file:///src/main.rs\x1b\\src/main.rs"
            "\x1b]8;;\x1b\\:71:4\n",
        ],
        ids=["crlf", "colour-crlf", "progress-cr", "erase-line", "osc8-link"],
    )
    def test_diagnostic_survives(self, text: str) -> None:
        (d,) = parse_all(text)
        assert (d.file, d.line, d.column, d.code) == ("src/main.rs", 71, 4, "E0308")


# --- 9. C/C++ outlines: pointer returns, macros, inline methods ------------------


class TestIssue9CFamily:
    def test_c_functions_of_every_declarator_shape(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(FIXTURES / "c_family" / "macros.c")
        assert _names(o) == [
            "triple",  # three levels of pointer
            "names",  # `const char *const *`
            "get_handler",  # returns a function pointer
            "crit",  # Py_BEGIN/END_CRITICAL_SECTION
            "threads_semi",  # Py_BEGIN/END_ALLOW_THREADS written with a `;`
            "trash",  # Py_TRASHCAN_BEGIN/END
            "after",  # still found after all of the above
        ]

    def test_function_pointer_return_resolves_by_name(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        target = f"{FIXTURES / 'c_family' / 'macros.c'}@get_handler"
        code, out, _ = _cg(["show", target], monkeypatch, capsys)
        assert code == 0
        assert "int (*get_handler(int k))(int)" in out

    def test_cpp_inline_methods_are_members(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(FIXTURES / "c_family" / "methods.cpp")
        members = {s.name: [m.name for m in s.members] for s in o.symbols if s.members}
        assert members == {
            "C": ["operator=", "member", "instance"],
            "Header": ["plain", "ptr"],
            "K": ["m"],
        }

    def test_cpp_reference_and_pointer_returns(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        top = [s.name for s in _outline(FIXTURES / "c_family" / "methods.cpp").symbols]
        for name in ("name", "moved", "ptr_const", "make", "trailing", "outside"):
            assert name in top


# --- 10. a symbol's position is its name -----------------------------------------

NAME_POSITIONS = [
    # (fixture, symbol, its raw kind, expected (line, column))
    ("gnu_style.c", "b", "function", (2, 1)),  # `b` also occurs inside `PyObject` above
    ("gnu_style.c", "node", "function", (7, 1)),  # and `node` as the struct tag above
    ("decorated.ts", "Comp", "class", (2, 7)),  # not the decorator's "Comp" string
    ("decorated.ts", "f", "function", (6, 21)),  # after a block comment on the same line
    ("receiver.go", "Name", "struct", (3, 6)),
    ("receiver.go", "Name", "method", (5, 15)),  # not the receiver type `(n Name)`
    ("fields.py", "Foo", "class", (1, 7)),
    ("fields.py", "Foo", "field", (3, 5)),  # same name as its class, one line down
    ("fields.py", "method", "method", (4, 9)),  # not the `method=None` parameter
    ("attrs.rs", "Foo", "struct", (2, 8)),  # not the `rename = "Foo"` attribute
    ("attrs.rs", "Foo", "object", (5, 6)),  # `impl Foo`
]


class TestIssue10NamePosition:
    @pytest.mark.parametrize(("fixture", "name", "raw_kind", "expected"), NAME_POSITIONS)
    def test_position_points_at_the_defining_identifier(
        self,
        fixture: str,
        name: str,
        raw_kind: str,
        expected: tuple[int, int],
        has_ast_grep: bool,
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        path = FIXTURES / "names" / fixture
        (sym,) = [s for s in _outline(path).flat() if s.name == name and s.raw_kind == raw_kind]
        assert (sym.position.line, sym.position.character) == expected
        line = path.read_text().splitlines()[sym.position.line - 1]
        assert line[sym.position.character - 1 :].startswith(name)


# --- 20. `cg show --lang` reads a file whose extension ast-grep does not know ----

CODON = FIXTURES / "lang" / "list.codon"


class TestIssue20ShowLang:
    def test_symbol_resolves_once_the_language_is_named(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(
            ["show", "--lang", "python", f"{CODON}@List.__iter__"], monkeypatch, capsys
        )
        assert code == 0
        assert ":12-16" in out
        assert "__getitem__" not in out

    def test_line_resolves_to_its_method_not_a_window(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", "-l", "python", f"{CODON}:9"], monkeypatch, capsys)
        assert code == 0
        assert ":7-10" in out
        assert "enclosing" in out

    def test_without_lang_the_symbol_error_names_the_flag(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, _, err = _cg(["show", f"{CODON}@__iter__"], monkeypatch, capsys)
        assert code == 2
        assert "--lang" in err

    def test_without_lang_the_line_window_says_why(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{CODON}:9"], monkeypatch, capsys)
        assert code == 0
        assert "language not recognised, pass --lang" in out

    # "ocaml" was the second case until issue 46: OCaml is now outlined, not refused.
    @pytest.mark.parametrize("lang", ["bogus"])
    def test_a_bad_lang_is_an_error_not_a_guessed_window(
        self,
        lang: str,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, err = _cg(["show", "--lang", lang, f"{CODON}:9"], monkeypatch, capsys)
        assert code == 2
        assert lang in err
        assert "window" not in out

    def test_lang_on_a_known_extension_changes_nothing(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        py = FIXTURES / "names" / "fields.py"
        code, out, _ = _cg(["show", "-l", "python", f"{py}@Foo.method"], monkeypatch, capsys)
        assert code == 0
        assert "definition of method" in out


# --- 21. `cg show FILE@NAME` finds a C++ method by its bare name ------------------

VISITOR = FIXTURES / "scoped" / "visitor.cpp"


class TestIssue21BareQualifiedName:
    def test_bare_name_resolves_to_its_one_qualified_definition(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{VISITOR}@visitName"], monkeypatch, capsys)
        assert code == 0
        assert "definition of Visitor::visitName" in out
        assert ":4-6" in out

    def test_a_name_two_scopes_define_is_ambiguous_and_names_both(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, _, err = _cg(["show", f"{VISITOR}@visitCall"], monkeypatch, capsys)
        assert code == 2
        assert "ambiguous" in err
        assert "Printer::visitCall" in err
        assert "Visitor::visitCall" in err

    def test_qualified_name_and_exact_name_still_win(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{VISITOR}@Printer::visitCall"], monkeypatch, capsys)
        assert code == 0
        assert ":8" in out
        code, out, _ = _cg(["show", f"{VISITOR}@plain"], monkeypatch, capsys)
        assert code == 0
        assert "definition of plain" in out


# --- 22. items inside a nested Rust `mod` are outlined ---------------------------

NESTED_RS = FIXTURES / "scoped" / "nested.rs"


class TestIssue22NestedRustModules:
    def test_module_lists_its_impls_traits_and_nested_modules(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(NESTED_RS)
        tree = {
            s.name: [(m.name, [g.name for g in m.members]) for m in s.members]
            for s in o.flat()
            if s.raw_kind == "module"
        }
        assert tree["printing"] == [
            ("ItemFn", ["to_tokens"]),
            ("Helper", ["help"]),
            ("free", []),
            ("deeper", ["super::ItemFn"]),
        ]
        assert tree["deeper"] == [("super::ItemFn", ["deep"])]
        assert tree["declared"] == []

    @pytest.mark.parametrize(
        ("line", "span", "name"),
        [
            (12, "12-16", "impl ItemFn"),  # the impl line itself
            (14, "13-15", "to_tokens"),  # a line in its method
            (26, "26", "deep"),  # two modules down
            (5, "4-6", "clone"),  # top level is unchanged
        ],
    )
    def test_line_resolves_to_the_impl_not_the_module(
        self,
        line: int,
        span: str,
        name: str,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{NESTED_RS}:{line}"], monkeypatch, capsys)
        assert code == 0
        first = out.splitlines()[0]
        assert f":{span} " in first
        assert name in first

    def test_positions_point_into_the_real_file(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        lines = NESTED_RS.read_text().splitlines()
        for sym in _outline(NESTED_RS).flat():
            text = lines[sym.position.line - 1]
            assert text[sym.position.character - 1 :].startswith(sym.name), sym


# --- 23. `.hlsl` and `.hlsli` are parsed as C++ ----------------------------------

HLSL = FIXTURES / "hlsl"


class TestIssue23Hlsl:
    @pytest.mark.parametrize(
        ("name", "symbols"),
        [
            ("lighting.hlsl", ["VS_INPUT", "GetTerrainHeight", "main"]),
            ("common.hlsli", ["Saturate01"]),
        ],
    )
    def test_file_outlines_without_lang(
        self, name: str, symbols: list[str], has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(HLSL / name)
        assert o.language == "Cpp"
        assert [s.name for s in o.symbols] == symbols

    def test_directory_outline_includes_shaders(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        files = {Path(o.file).name for o in astgrep.outline((str(HLSL),))}
        assert files == {"lighting.hlsl", "common.hlsli"}

    def test_find_names_the_enclosing_function(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["find", "GetTerrainHeight", str(HLSL)], monkeypatch, capsys)
        assert code == 0
        assert "fn main" in out
        assert "fn GetTerrainHeight" in out

    @pytest.mark.parametrize("lang", [[], ["--lang", "cpp"]])
    def test_ast_reaches_shaders(
        self,
        lang: list[str],
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        target = str(HLSL) if lang else str(HLSL / "lighting.hlsl")
        code, out, _ = _cg(["ast", *lang, "GetTerrainHeight($$$)", target], monkeypatch, capsys)
        assert code == 0
        assert "lighting.hlsl" in out
        assert "15:15" in out

    def test_find_lang_cpp_includes_shaders(self) -> None:
        assert "*.hlsl" in astgrep.extension_globs()["cpp"]
        assert "*.hlsli" in astgrep.extension_globs()["cpp"]


# --- 24. a bare C++ member name resolves to its out-of-line body -----------------

PARSER_CPP = FIXTURES / "scoped" / "parser.cpp"
LOOKALIKE_CPP = FIXTURES / "scoped" / "lookalike.cpp"


class TestIssue24OutOfLineMember:
    @pytest.mark.parametrize(
        ("file", "target", "header"),
        [
            (PARSER_CPP, "parse", ":8-12  fn TableParser::parse"),  # the issue's repro
            (PARSER_CPP, "TableParser.parse", ":8-12  fn TableParser::parse"),
            (PARSER_CPP, "TableParser::parse", ":8-12  fn TableParser::parse"),
            (PARSER_CPP, "count", ":5  fn count"),  # inline body stays in-class
            # `OtherTableParser::parse` ends with `TableParser::parse` but is not it.
            (LOOKALIKE_CPP, "parse", ":5  fn parse"),
            (LOOKALIKE_CPP, "TableParser.parse", ":5  fn parse"),
            (LOOKALIKE_CPP, "OtherTableParser.parse", ":12-15  fn OtherTableParser::parse"),
        ],
    )
    def test_member_resolves_to_its_body(
        self,
        file: Path,
        target: str,
        header: str,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{file}@{target}"], monkeypatch, capsys)
        assert code == 0
        assert header in out.splitlines()[0]


# --- 25. redscript (`.script`, `.reds`) is read as Swift ---------------------------

REDSCRIPT = FIXTURES / "redscript"
NPC_SCRIPT = REDSCRIPT / "npcState.script"
MOD_REDS = REDSCRIPT / "CoverTweaks.reds"


class TestIssue25Redscript:
    @pytest.mark.parametrize(
        ("file", "symbols"),
        [
            (
                NPC_SCRIPT,
                [
                    "ECoverPhase",
                    "StatHandle",
                    "FromName",  # body-less `import` declaration
                    "GetGlobalStats",
                    "cast",
                    "operator",
                    "NPCStateSignal",
                    "NPCStatesComponent",
                    "OnGameAttach",  # the issue's `tion`
                    "OnStateChanged",  # `event`
                    "GetOwner",
                    "IsInCombat",
                ],
            ),
            (MOD_REDS, ["CoverTweaksConfig", "IsEnabled", "OnStateChanged", "CoverTweaksLog"]),
        ],
    )
    def test_file_outlines_every_definition(
        self, file: Path, symbols: list[str], has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(file)
        assert o.language == "Swift"
        assert [s.name for o_sym in o.symbols for s in o_sym.walk()] == symbols

    @pytest.mark.parametrize("file", [NPC_SCRIPT, MOD_REDS])
    def test_positions_and_signatures_come_from_the_real_file(
        self, file: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        lines = file.read_text().splitlines()
        for sym in (s for top in _outline(file).symbols for s in top.walk()):
            text = lines[sym.position.line - 1]
            assert text[sym.position.character - 1 :].startswith(sym.name), sym
            assert sym.signature == text.strip(), sym

    def test_class_spans_the_whole_body(self, has_ast_grep: bool) -> None:
        # `default m = v;`, `weak< T >`, `T[ 8 ]` and attribute lines each ended
        # the class early under tree-sitter-swift.
        _need(has_ast_grep, "ast-grep")
        cls = next(s for s in _outline(NPC_SCRIPT).symbols if s.name == "NPCStatesComponent")
        assert (cls.span.start, cls.span.end) == (26, 63)
        assert cls.signature == "class NPCStatesComponent extends AINetStateComponent"

    def test_show_by_name(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{NPC_SCRIPT}@OnGameAttach"], monkeypatch, capsys)
        assert code == 0
        assert ":37-41  fn OnGameAttach" in out.splitlines()[0]

    def test_find_names_the_enclosing_symbol(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["find", "m_inCombat = false", str(REDSCRIPT)], monkeypatch, capsys)
        assert code == 0
        assert "fn OnStateChanged" in out

    def test_directory_outline_lists_unexported_top_level(self, has_ast_grep: bool) -> None:
        # Swift's `exports` keeps only `public` items; redscript marks no type public.
        _need(has_ast_grep, "ast-grep")
        by_file = {Path(o.file).name: o for o in astgrep.outline((str(REDSCRIPT),))}
        npc = by_file["npcState.script"]
        assert "NPCStatesComponent" in [s.name for s in npc.symbols]
        assert all(not s.members for s in npc.symbols)

    @pytest.mark.parametrize("file", [NPC_SCRIPT, MOD_REDS])
    def test_rewrite_keeps_every_line(self, file: Path) -> None:
        source = file.read_text()
        assert redscript.as_swift(source).count("\n") == source.count("\n")

    def test_find_lang_swift_includes_redscript(self) -> None:
        assert "*.script" in astgrep.extension_globs()["swift"]
        assert "*.reds" in astgrep.extension_globs()["swift"]


# --- 26. `cg find` accepts grep's `-n` and `-r` --------------------------------------


class TestIssue26GrepRnFlags:
    @pytest.mark.parametrize(
        "flags", [["-n"], ["-r"], ["-R"], ["-rn"], ["-nr"], ["--line-number", "--recursive"]]
    )
    def test_flags_change_nothing(
        self,
        flags: list[str],
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "ripgrep")
        target = str(REDSCRIPT)
        plain = _cg(["find", "m_inCombat", target], monkeypatch, capsys)
        assert plain[0] == 0
        assert _cg(["find", *flags, "m_inCombat", target], monkeypatch, capsys) == plain


# --- 27. a C++ `.h` header is outlined as C++ -----------------------------------------

CPP_HEADER = FIXTURES / "cpp_header"
ACTOR_STATE = CPP_HEADER / "by_syntax" / "ActorState.h"


class TestIssue27CppHeaders:
    @pytest.mark.parametrize(
        ("file", "language", "symbols"),
        [
            (
                ACTOR_STATE,
                "Cpp",
                [
                    ("ACTOR_LIFE_STATE", 6, 11),
                    ("ATTACK_STATE_ENUM", 13, 17),
                    ("ActorState", 19, 22),
                ],
            ),
            # No C++ syntax of its own, but a `.cpp` beside it says what it is.
            (
                CPP_HEADER / "by_sibling" / "widget.h",
                "Cpp",
                [("WidgetKind", 3, 7), ("widget_count", 9, 9)],
            ),
            # C++ words only in comments and strings: still C.
            (
                CPP_HEADER / "plain_c" / "plain.h",
                "C",
                [("usage", 7, 7), ("point", 9, 12)],
            ),
        ],
    )
    def test_header_language_and_spans(
        self, file: Path, language: str, symbols: list[tuple[str, int, int]], has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(file)
        assert o.language == language
        assert [(s.name, s.span.start, s.span.end) for s in o.symbols] == symbols

    def test_enum_members_are_listed(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        enum = next(s for s in _outline(ACTOR_STATE).symbols if s.name == "ACTOR_LIFE_STATE")
        assert [m.name for m in enum.members] == ["kAlive", "kDying", "kDead"]
        assert enum.signature == "enum class ACTOR_LIFE_STATE : std::uint32_t"

    def test_explicit_lang_c_is_kept(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        assert _outline(ACTOR_STATE, lang="c").language == "C"

    def test_directory_outline_lists_no_members(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        (o,) = astgrep.outline((str(ACTOR_STATE.parent),))
        assert o.language == "Cpp"
        assert [s.name for s in o.symbols] == [
            "ACTOR_LIFE_STATE",
            "ATTACK_STATE_ENUM",
            "ActorState",
        ]
        assert all(not s.members for s in o.symbols)

    def test_show_by_name(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{ACTOR_STATE}@ATTACK_STATE_ENUM"], monkeypatch, capsys)
        assert code == 0
        assert ":13-17" in out.splitlines()[0]


# --- 28. GDScript (`.gd`) is outlined with tree-sitter-gdscript --------------------------

GD_PLAYER = FIXTURES / "gdscript" / "player.gd"


class TestIssue28GdScript:
    def test_file_outlines_every_declaration(self) -> None:
        o = _outline(GD_PLAYER)
        assert o.language == "GDScript"
        assert [(s.name, s.raw_kind) for s in o.symbols] == [
            ("Player", "class"),
            ("health_changed", "signal"),
            ("died", "signal"),
            ("State", "enum"),
            ("UNNAMED_A", "constant"),  # an anonymous enum's names are the script's
            ("UNNAMED_B", "constant"),
            ("SPEED", "constant"),
            ("WALLS", "constant"),
            ("max_health", "variable"),
            ("mesh", "variable"),
            ("instances", "variable"),
            ("health", "variable"),
            ("_init", "function"),
            ("_ready", "function"),
            ("clamp_speed", "function"),
            ("take_damage", "function"),
            ("Inventory", "class"),
        ]

    def test_members_and_spans(self) -> None:
        by_name = {s.name: s for s in _outline(GD_PLAYER).symbols}
        assert [m.name for m in by_name["State"].members] == ["IDLE", "RUNNING", "JUMPING"]
        inventory = by_name["Inventory"]
        assert (inventory.span.start, inventory.span.end) == (46, 61)
        assert [(m.name, m.raw_kind) for m in inventory.members] == [
            ("changed", "signal"),
            ("MAX_SLOTS", "constant"),
            ("items", "field"),
            ("add", "method"),
            ("Slot", "class"),
        ]
        assert [m.name for m in inventory.members[-1].members] == ["count"]
        # The setter and getter belong to the variable, and a lambda to its function.
        assert (by_name["health"].span.start, by_name["health"].span.end) == (18, 24)
        assert not by_name["_ready"].members

    def test_positions_point_at_names(self) -> None:
        lines = GD_PLAYER.read_text().splitlines()
        for sym in (s for top in _outline(GD_PLAYER).symbols for s in top.walk()):
            text = lines[sym.position.line - 1]
            assert text[sym.position.character - 1 :].startswith(sym.name), sym

    def test_directory_outline_lists_no_members(self) -> None:
        (o,) = astgrep.outline((str(GD_PLAYER.parent),))
        assert o.language == "GDScript"
        assert all(not s.members for s in o.symbols)
        assert "Inventory" in [s.name for s in o.symbols]

    def test_lang_names_an_unmapped_file(self, tmp_path: Path) -> None:
        f = tmp_path / "player.gdscript.txt"
        f.write_text(GD_PLAYER.read_text())
        assert _outline(f, lang="gdscript").language == "GDScript"

    def test_show_by_name(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, out, _ = _cg(["show", f"{GD_PLAYER}@take_damage"], monkeypatch, capsys)
        assert code == 0
        assert ":40-43" in out.splitlines()[0]

    def test_find_names_the_enclosing_function(
        self,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "ripgrep")
        code, out, _ = _cg(["find", "-w", "MAX_SLOTS", str(GD_PLAYER)], monkeypatch, capsys)
        assert code == 0
        assert "fn add" in out

    def test_find_lang_gdscript_globs_gd_files(self) -> None:
        assert astgrep.extension_globs()["gdscript"] == ("*.gd",)

    def test_ast_refuses_with_a_reason(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, _, err = _cg(["ast", "f($$$)", str(GD_PLAYER)], monkeypatch, capsys)
        assert code == 2
        assert "no gdscript grammar" in err


# --- 31. `cargo test` failures read as "No diagnostics" ---------------------------
# `cargo-test-*.txt` are rustc 1.101.0-nightly logs of a crate with three failing
# unit tests (an `assert_eq!`, a `panic!`, an `Err` return) and a failing doctest.
CARGO_UNIT_EXPECTED = {
    ("src/lib.rs", 9, 15, "tests::eq", "assertion `left == right` failed; left: 2; right: 3"),
    ("src/lib.rs", 11, 16, "tests::msg", "plain message"),
    (None, None, None, "tests::err", 'Error: "returned"'),
}


class TestIssue31CargoTestPanics:
    def test_issue_repro(self) -> None:
        text = (
            "ledger_docs_are_current --- FAILED\n\n"
            "thread 'ledger_docs_are_current' (2504122) panicked at "
            "crates/app-core/tests/embedded_ledger.rs:24:5:\n"
            "docs/ledger.md is out of date\n\n"
            "failures:\n    ledger_docs_are_current\n"
            "test result: FAILED. 2 passed; 1 failed; 0 ignored\n"
        )
        for tool in (None, "cargo"):
            (d,) = parse_all(text, tool=tool)
            assert (d.file, d.line, d.column) == (
                "crates/app-core/tests/embedded_ledger.rs",
                24,
                5,
            )
            assert (d.code, d.message) == (
                "ledger_docs_are_current",
                "docs/ledger.md is out of date",
            )

    @pytest.mark.parametrize("log", ["q", "full"])
    def test_every_failing_unit_test_is_reported_once(self, log: str) -> None:
        text = (FIXTURES / "diagnostics" / f"cargo-test-{log}.txt").read_text()
        diags = parse_all(text)
        assert {(d.file, d.line, d.column, d.code, d.message) for d in diags} == (
            CARGO_UNIT_EXPECTED
        )
        assert len(diags) == len(CARGO_UNIT_EXPECTED)

    def test_doctest_panic_is_named_for_the_doctest(self) -> None:
        # The doctest binary panics on thread `main`; the `---- NAME stdout ----`
        # section is what names the test, and it must not be reported twice.
        (d,) = parse_all((FIXTURES / "diagnostics" / "cargo-test-doc.txt").read_text())
        assert (d.file, d.line, d.code) == ("src/lib.rs", 3, "src/lib.rs - foo (line 1)")

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            # Before Rust 1.73 the quoted message came first, on one line ...
            (
                "thread 'a::b' panicked at 'boom', src/x.rs:1:2\n",
                ("src/x.rs", 1, 2, "a::b", "boom"),
            ),
            # ... or over several, for `assert_eq!`.
            (
                "thread 'main' panicked at 'assertion failed: `(left == right)`\n"
                "  left: `1`,\n right: `2`', src/lib.rs:5:9\n",
                (
                    "src/lib.rs",
                    5,
                    9,
                    None,
                    "assertion failed: `(left == right)`; left: `1`,; right: `2`",
                ),
            ),
            # 1.73 to 1.8x: no thread id.
            (
                "thread 'it' panicked at C:\\w\\t.rs:3:4:\nnope\n",
                ("C:\\w\\t.rs", 3, 4, "it", "nope"),
            ),
            # A failed test with no panic and no `Error:` line still counts.
            ("test it ... FAILED\n", (None, None, None, "it", "test failed")),
        ],
        ids=["old-one-line", "old-multi-line", "no-thread-id-drive", "bare-failed"],
    )
    def test_panic_shapes(
        self, text: str, expected: tuple[str | None, int | None, int | None, str | None, str]
    ) -> None:
        (d,) = parse_all(text, tool="cargo")
        assert (d.file, d.line, d.column, d.code, d.message) == expected

    def test_two_location_less_failures_are_not_merged(self) -> None:
        diags = parse_all("test a ... FAILED\ntest b ... FAILED\n")
        assert [d.code for d in diags] == ["a", "b"]

    def test_cargo_rerun_hint_is_not_a_diagnostic(self) -> None:
        assert parse_all("error: test failed, to rerun pass `--lib`\n") == ()


# --- 29. C prototypes missing, `struct T` parameters listed as structs ------------
C_PROTOTYPES = FIXTURES / "c_prototypes"
# (kind, name, name_line, name_column) shared by the C and the C++ fixture: no
# `struct point` from a parameter, the typedef or `uses`'s `enum e`/`union u`;
# `struct opaque;` kept; `int (*handler)(int)` is not a function; `local`, a
# prototype inside a function body, is not top-level.
PROTOTYPES_COMMON = [
    ("class", "point", 1, 8),
    ("class", "opaque", 2, 8),
    ("function", "point_dist", 5, 5),
    ("function", "name_of", 6, 13),
    ("function", "deep", 7, 15),
]


class TestIssue29CPrototypes:
    def test_issue_repro(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        header = tmp_path / "p.h"
        header.write_text(
            "struct point { int x; };\n\n"
            "int point_dist(const struct point *a, const struct point *b);\n"
        )
        o = _outline(header)
        assert [(s.kind.value, s.name, s.name_line, s.name_column) for s in o.symbols] == [
            ("class", "point", 1, 8),
            ("function", "point_dist", 3, 5),
        ]

    def test_c_header(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(C_PROTOTYPES / "protos.h")
        assert o.language == "C"
        # The typedef and the function-pointer variable are listed since 33.
        assert [(s.kind.value, s.name, s.name_line, s.name_column) for s in o.symbols] == [
            *PROTOTYPES_COMMON[:2],
            ("type", "point_t", 3, 22),
            *PROTOTYPES_COMMON[2:],
            ("variable", "handler", 8, 14),
            ("variable", "counter", 9, 5),
            ("function", "done", 10, 6),
            ("function", "uses", 11, 6),
            ("function", "inner", 12, 6),
        ]

    def test_cpp_header(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(C_PROTOTYPES / "protos.hpp")
        assert o.language == "Cpp"
        # The typedef is listed since 38.
        assert [(s.kind.value, s.name, s.name_line, s.name_column) for s in o.symbols] == [
            *PROTOTYPES_COMMON[:2],
            ("type", "point_t", 3, 22),
            *PROTOTYPES_COMMON[2:],
            # Variables are listed in C++ since 43.
            ("variable", "handler", 8, 14),
            ("variable", "counter", 9, 5),
            ("function", "done", 10, 6),
            ("function", "uses", 11, 6),
            ("function", "inner", 12, 6),
            ("function", "in_ns", 13, 20),
            ("function", "ref_of", 14, 6),
            ("class", "Fwd", 15, 7),
        ]

    def test_prototype_shows_by_name(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        sym = next(s for s in _outline(C_PROTOTYPES / "protos.h").symbols if s.name == "name_of")
        assert sym.signature == "const char *name_of(struct point p);"


# --- 30. `.svelte` not outlined, `--lang typescript` silently half ----------------
SVELTE = FIXTURES / "svelte"
CARD = SVELTE / "lib" / "Card.svelte"
# The module and instance scripts' definitions, the props destructured from
# `$props()` (typed, so a default rule would otherwise claim them whole), and
# every snippet, including one passed to a child component and one nested in
# another. `inner`, destructured inside `toggle`, and the markup's `{@render}`
# and `<style>` define nothing.
CARD_EXPECTED = [
    ("constant", "VARIANTS", 2, 16),
    ("type", "Props", 6, 13),
    ("variable", "title", 10, 9),
    ("variable", "count", 10, 16),
    ("variable", "rest", 10, 30),
    ("constant", "primary", 11, 19),
    ("variable", "open", 12, 7),
    ("function", "toggle", 14, 12),
    ("function", "header", 20, 11),
    ("function", "row", 26, 13),
]


class TestIssue30Svelte:
    @pytest.mark.parametrize("lang", [None, "svelte", "typescript"])
    def test_component_outline(self, lang: str | None, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(CARD, lang=lang)
        assert o.language == "Svelte"
        assert _rows(o) == CARD_EXPECTED
        header = next(s for s in o.symbols if s.name == "header")
        assert (header.raw_kind, header.span.start, header.span.end) == ("snippet", 20, 23)
        assert [m.name for m in header.members] == ["badge"]

    def test_javascript_component(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        assert _rows(_outline(SVELTE / "lib" / "Plain.svelte")) == [
            ("variable", "label", 2, 14),
            ("function", "shout", 3, 12),
        ]

    def test_directory_outline_lists_components_without_members(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        outlines = {Path(o.file).name: o for o in astgrep.outline((str(SVELTE),))}
        assert set(outlines) == {"Card.svelte", "Plain.svelte"}
        assert all(not s.members for o in outlines.values() for s in o.symbols)

    def test_show_finds_a_snippet_and_a_script_function(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        has_ast_grep: bool,
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{CARD}@row"], monkeypatch, capsys)
        assert code == 0
        assert "{#snippet row(item)}" in out
        code, out, _ = _cg(["show", f"{CARD}@toggle"], monkeypatch, capsys)
        assert code == 0
        assert "open = !open;" in out

    def test_find_lang_svelte_and_enclosing_symbol(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        has_ast_grep: bool,
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(
            ["find", "--lang", "svelte", "open = !open", str(SVELTE)], monkeypatch, capsys
        )
        assert code == 0
        assert "16:5  fn toggle" in out

    def test_ast_refuses_with_a_reason(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, _, err = _cg(["ast", "toggle()", str(CARD)], monkeypatch, capsys)
        assert code == 2
        assert "no svelte grammar" in err


# Destructuring found while fixing 30: it applies to every TypeScript/JavaScript file.
def _rows(o: Outline) -> list[tuple[str, str, int, int]]:
    return [(s.kind.value, s.name, s.name_line, s.name_column) for s in o.symbols]


class TestDestructuredBindings:
    @pytest.mark.parametrize("ext", ["ts", "tsx", "js"])
    def test_top_level_bindings_are_listed_with_their_keyword(
        self, ext: str, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / f"m.{ext}"
        f.write_text(
            "let { a, b: c, d = 2, e: { f }, ...rest } = o;\n"
            "const [x, [y], ...zs] = g();\n"
            "export const { ex } = o;\n"
            "function h() { const { inner } = q(); }\n"
            "const cb = ({ param }) => param;\n"
        )
        assert _rows(_outline(f)) == [
            ("variable", "a", 1, 7),
            ("variable", "c", 1, 13),
            ("variable", "d", 1, 16),
            ("variable", "f", 1, 28),
            ("variable", "rest", 1, 36),
            ("constant", "x", 2, 8),
            ("constant", "y", 2, 12),
            ("constant", "zs", 2, 19),
            ("constant", "ex", 3, 16),
            ("function", "h", 4, 10),
            ("function", "cb", 5, 7),
        ]

    def test_typed_declarations_are_split_too(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "t.ts"
        f.write_text("let { u }: P = o;\nconst { v, w }: P = o;\nconst plain: number = 1;\n")
        assert _rows(_outline(f)) == [
            ("variable", "u", 1, 7),
            ("constant", "v", 2, 9),
            ("constant", "w", 2, 12),
            ("constant", "plain", 3, 7),
        ]


# --- 32. C++ names with a newline, or a macro-shifted type, in them ---------------
C_NAMES = FIXTURES / "c_names"


class TestIssue32CppNames:
    def test_issue_repro(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        assert _rows(_outline(C_NAMES / "names.hpp")) == [
            ("class", "basic_string", 1, 27),
            ("function", "basic_string<T>::swap", 5, 3),
            ("function", "minmax", 9, 3),
        ]

    def test_operators_keep_their_words_and_scope(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        assert _rows(_outline(C_NAMES / "ops.cpp")) == [
            ("class", "A", 1, 8),
            ("function", "A::operator new", 3, 3),
            ("function", "A::operator<", 4, 6),
            ("function", "operator<<", 6, 1),
        ]

    @pytest.mark.parametrize(
        ("raw", "name"),
        [
            (
                "basic_string<_CharT, _Traits, _Alloc>::\n    _M_erase",
                "basic_string<_CharT, _Traits, _Alloc>::_M_erase",
            ),
            ("pair<_FIter, _FIter>\n    equal_range", "equal_range"),
            ("_GLIBCXX17_CONSTEXPR\n      move_iterator", "move_iterator"),
            ("void\n      ::_txnal_cow_string_D1", "::_txnal_cow_string_D1"),
            ("move_iterator<_Iterator>\n    operator+", "operator+"),
            ("X::\n  #ifdef FEATURE // C++ >= 23\n  resize", "X::resize"),
            ("__rebind<_Tp, _Up,\n\t\t__void_t<int>>", "__rebind<_Tp, _Up, __void_t<int>>"),
            ("A::operator delete[]", "A::operator delete[]"),
        ],
    )
    def test_declarator_name(self, raw: str, name: str) -> None:
        assert cdecl.declarator_name(raw) == name

    def test_show_finds_a_template_member_defined_out_of_line(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        has_ast_grep: bool,
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{C_NAMES / 'names.hpp'}@swap"], monkeypatch, capsys)
        assert code == 0
        assert "swap(basic_string& s) {}" in out


# --- 33. C typedefs, function-pointer variables, structs inside a variable ------
C_TYPEDEFS = FIXTURES / "c_typedefs"


class TestIssue33CTypedefs:
    def test_every_shape(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(C_TYPEDEFS / "types.h")
        assert _rows(o) == [
            ("class", "point", 1, 16),
            ("type", "point_t", 1, 33),
            ("type", "anon_t", 2, 34),
            ("type", "cmp_fn", 3, 15),
            ("type", "color_t", 4, 29),
            ("type", "ulong_t", 5, 23),
            ("type", "point_ref_t", 6, 22),
            ("type", "name_t", 7, 14),
            ("class", "node", 8, 8),
            ("variable", "head", 8, 24),
            ("variable", "handler", 9, 14),
            ("variable", "table", 10, 7),
            ("variable", "with_init", 11, 7),
            ("function", "get_handler", 12, 7),
            ("function", "f", 13, 6),
        ]
        members = {s.name: [m.name for m in s.members] for s in o.symbols}
        assert members["anon_t"] == ["y", "z"]
        assert members["color_t"] == ["RED", "GREEN"]
        assert members["node"] == ["v"]

    def test_named_struct_inside_an_anonymous_typedef_is_its_member(
        self, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        (outer,) = _outline(C_TYPEDEFS / "nest.h").symbols
        assert (outer.kind.value, outer.name) == ("type", "outer_t")
        assert [(m.raw_kind, m.name) for m in outer.members] == [
            ("struct", "inner"),
            ("field", "in"),
            ("field", "b"),
        ]

    def test_show_a_typedef(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        has_ast_grep: bool,
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{C_TYPEDEFS / 'types.h'}@anon_t"], monkeypatch, capsys)
        assert code == 0
        assert "typedef struct { int y; int z; } anon_t;" in out


# --- 34. TS type alias listed as `struct`, typed `let` as `const` -----------------
class TestIssue34TsKinds:
    @pytest.mark.parametrize("ext", ["ts", "tsx"])
    def test_kinds_follow_the_declaration(
        self, ext: str, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / f"k.{ext}"
        f.write_text(
            "type Rating = 'a' | 'b';\n"
            "export type E = 1;\n"
            "let typed: number = 1;\n"
            "export let el: T = 2;\n"
            "const c: number = 3;\n"
            "let u;\n"
            'const s = "let me", t: X = 1;\n'
        )
        assert _rows(_outline(f)) == [
            ("type", "Rating", 1, 6),
            ("type", "E", 2, 13),
            ("variable", "typed", 3, 5),
            ("variable", "el", 4, 12),
            ("constant", "c", 5, 7),
            ("variable", "u", 6, 5),
            ("constant", "s", 7, 7),
            ("constant", "t", 7, 21),
        ]

    def test_kind_filter_finds_a_type_alias(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        has_ast_grep: bool,
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "k.ts"
        f.write_text("type Rating = 'a';\nclass C {}\n")
        code, out, _ = _cg(["outline", "--kind", "type", str(f)], monkeypatch, capsys)
        assert code == 0
        assert "Rating" in out
        assert " C" not in out


# --- 36. TS/JS `var` declarations not outlined ------------------------------------
class TestIssue36Var:
    @pytest.mark.parametrize("ext", ["ts", "tsx", "js"])
    def test_var_declarations(self, ext: str, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / f"v.{ext}"
        f.write_text(
            "var a = 1, b = () => 2;\n"
            "export var c = function () {};\n"
            "var { d } = o;\n"
            "function f() { var inner = 1; }\n"
            "for (var i = 0; i < 3; i++) {}\n"
        )
        assert _rows(_outline(f)) == [
            ("variable", "a", 1, 5),
            ("function", "b", 1, 12),
            ("function", "c", 2, 12),
            ("variable", "d", 3, 7),
            ("function", "f", 4, 10),
        ]

    def test_directory_outline_lists_only_exported_ones(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        (tmp_path / "m.js").write_text("var hidden = 1;\nexport var shown = 2;\n")
        (tmp_path / "d.ts").write_text("let { notExported } = o;\nexport const { yes } = o;\n")
        names = {s.name for o in astgrep.outline((str(tmp_path),)) for s in o.symbols}
        assert names == {"shown", "yes"}


# --- 37. C++ pointer-returning method declarations listed as fields --------------
class TestIssue37CppMembers:
    def test_member_kinds(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "m.hpp"
        f.write_text(
            "struct A {\n"
            "  void *f();\n"
            "  int &g() const;\n"
            "  int h();\n"
            "  int (*cb)(int);\n"
            "  int x = g2(1);\n"
            "  void* operator new(size_t n);\n"
            "  const char *const *names(int k);\n"
            "  void (S::* eat)();\n"
            "};\n"
        )
        (a,) = _outline(f).symbols
        assert [(m.kind.value, m.name, m.name_line) for m in a.members] == [
            ("method", "f", 2),
            ("method", "g", 3),
            ("method", "h", 4),
            ("field", "cb", 5),
            ("field", "x", 6),
            ("method", "operator new", 7),
            ("method", "names", 8),
            ("field", "eat", 9),
        ]


# --- 38. C++ typedefs and `using` aliases not outlined ----------------------------
class TestIssue38CppAliases:
    def test_aliases(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "a.hpp"
        f.write_text(
            "typedef int myint;\n"
            "typedef struct pt { int x; } pt_t;\n"
            "using V = std::vector<int>;\n"
            "template <class T> using Vec = std::vector<T>;\n"
            "namespace ns { using W = int; }\n"
            "struct C { using value_type = int; typedef int size_type; };\n"
            "using namespace std;\n"
            "using std::string;\n"
        )
        o = _outline(f)
        assert _rows(o) == [
            ("type", "myint", 1, 13),
            ("class", "pt", 2, 16),
            ("type", "pt_t", 2, 30),
            ("type", "V", 3, 7),
            ("type", "Vec", 4, 26),
            ("type", "W", 5, 22),
            ("class", "C", 6, 8),
        ]
        c = o.symbols[-1]
        assert [(m.kind.value, m.name) for m in c.members] == [
            ("type", "value_type"),
            ("type", "size_type"),
        ]


# --- 39. `cg show FILE@name` rejects names with `<`, `~`, `'`, `$`, `@` -----------
class TestIssue39ShowAnyName:
    @pytest.mark.parametrize(
        ("source", "ext", "name", "line"),
        [
            ("struct C { ~C(); };\nC::~C() {}\n", "cpp", "C::~C", "C::~C() {}"),
            (
                "struct A {};\nint operator<<(A, int) { return 0; }\n",
                "cpp",
                "operator<<",
                "operator<<",
            ),
            ("template <class T> struct W {};\nimpl<T> W<T> {}\n", "cpp", "W", "struct W"),
            (
                "struct S<'a>(u8);\nimpl<'a> S<'a> { fn f(&self) {} }\n",
                "rs",
                "S<'a>",
                "impl<'a> S<'a>",
            ),
            ("function $(x) { return x; }\n", "js", "$", "function $(x)"),
        ],
    )
    def test_symbol_names(
        self,
        source: str,
        ext: str,
        name: str,
        line: str,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        has_ast_grep: bool,
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / f"m.{ext}"
        f.write_text(source)
        code, out, err = _cg(["show", f"{f}@{name}"], monkeypatch, capsys)
        assert code == 0, err
        assert line in out

    def test_a_path_with_at_still_parses(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "@scope" / "pkg" / "x.ts"
        f.parent.mkdir(parents=True)
        f.write_text("export function hello() {}\n")
        target = parse_target(f"{f}@hello")
        assert (target.file, target.symbol) == (str(f), "hello")
        assert parse_target(f"{f}:1").line == 1


# --- 40. An empty or non-UTF-8 file "does not recognise its language" -------------
class TestIssue40EmptyAndLatin1:
    @pytest.mark.parametrize("ext", ["py", "cpp", "ts"])
    def test_empty_file(self, ext: str, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / f"e.{ext}"
        f.write_text("")
        assert _outline(f).symbols == ()

    def test_latin1_file(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "l.py"
        f.write_bytes(b"# -*- coding: iso-8859-1 -*-\ns = 'v\xe9rit\xe9'\ndef f():\n    pass\n")
        assert _rows(_outline(f)) == [("variable", "s", 2, 1), ("function", "f", 3, 5)]


# --- 41. Multi-line names outside C/C++, specialisation positions ------------------
class TestIssue41NamesAndPositions:
    def test_rust_impl_over_a_multi_line_type(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "i.rs"
        f.write_text("struct S<T>(T);\nimpl<T> Trait for S<\n    // comment\n    T,\n> {}\n")
        assert [s.name for s in _outline(f).symbols] == ["S", "S<T>"]

    def test_specialisation_is_placed_at_its_name(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "s.hpp"
        f.write_text(
            "template <class T, class U> struct Scan;\n"
            "template <class T>\n"
            "struct Scan<T,\n"
            "            std::integer_sequence<T>> {};\n"
        )
        spec = _outline(f).symbols[-1]
        assert (spec.name, spec.name_line, spec.name_column) == (
            "Scan<T, std::integer_sequence<T>>",
            3,
            8,
        )


# --- 42. C/C++ typedefs through a calling-convention macro or `extern "C"` --------
class TestIssue42WinapiTypedefs:
    def test_typedefs(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "w.cpp"
        f.write_text(
            "typedef LONG (WINAPI *t_Fn)(int);\n"
            'extern "C" typedef BOOL (WINAPI *t_X)(void);\n'
            'extern "C" typedef int myint;\n'
        )
        assert _rows(_outline(f)) == [
            ("type", "t_Fn", 1, 23),
            ("type", "t_X", 2, 34),
            ("type", "myint", 3, 24),
        ]


# --- 43. C++ variables not outlined -----------------------------------------------
class TestIssue43CppVariables:
    def test_variables(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "v.cpp"
        f.write_text(
            "int counter;\n"
            'static const char *names[] = {"a"};\n'
            "namespace ns { std::vector<int> v{1, 2}; extern int ext; }\n"
            "template <class T> constexpr bool is_x = false;\n"
            "int f(int);\n"
            "char *g(void);\n"
            "int (*fp)(int) = 0;\n"
            "void body() { int local = 1; }\n"
            "struct S { int field; static int count; };\n"
            "int S::count = 0;\n"
        )
        assert [(k, n) for k, n, _, _ in _rows(_outline(f))] == [
            ("variable", "counter"),
            ("variable", "names"),
            ("variable", "v"),
            ("variable", "ext"),
            ("variable", "is_x"),
            ("function", "f"),
            ("function", "g"),
            ("variable", "fp"),
            ("function", "body"),
            ("class", "S"),
            ("variable", "S::count"),
        ]


# --- 44. Region and namespace macros break whole C++ classes -----------------------
class TestIssue44RegionMacros:
    def test_class_after_a_region_macro_is_a_class(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "n.hpp"
        f.write_text(
            "namespace std _GLIBCXX_VISIBILITY(default)\n"
            "{\n"
            "_GLIBCXX_BEGIN_NAMESPACE_VERSION\n"
            "  template <typename _Val>\n"
            "    class _Node_handle_common\n"
            "    {\n"
            "    public:\n"
            "      using allocator_type = int;\n"
            "      bool empty() const noexcept { return true; }\n"
            "    };\n"
            "_GLIBCXX_END_NAMESPACE_VERSION\n"
            "}\n"
        )
        (cls,) = _outline(f).symbols
        assert (cls.kind.value, cls.name) == ("class", "_Node_handle_common")
        assert [m.name for m in cls.members] == ["allocator_type", "empty"]

    def test_an_enumerator_named_like_a_region_macro_is_kept(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "e.h"
        f.write_text("enum E {\n  A,\n  FOO_END\n};\n__BEGIN_DECLS\nint f(void);\n__END_DECLS\n")
        o = _outline(f)
        assert [s.name for s in o.symbols] == ["E", "f"]
        assert [m.name for m in o.symbols[0].members] == ["A", "FOO_END"]

    def test_class_with_a_long_head_keeps_its_body(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "m.hpp"
        f.write_text(
            "class map\n"
            "    : public base<int,\n"
            "                  long>\n"
            "{\n"
            "public:\n"
            "  int x;\n"
            "};\n"
            "class tagged { int y; } TAG;\n"
        )
        cls, tagged, var = _outline(f).symbols
        assert (cls.name, cls.span.start, cls.span.end) == ("map", 1, 7)
        assert [m.name for m in cls.members] == ["x"]
        # `class tagged {...} TAG;` declares a variable too, which must not hide the class.
        assert (tagged.name, var.kind.value, var.name) == ("tagged", "variable", "TAG")


# --- 48. compix (`.cx`) is read through a custom ast-grep language --------------------------

CX_SAMPLE = FIXTURES / "compix" / "sample.cx"


@pytest.fixture
def has_compix() -> bool:
    return compix.unavailable_reason() is None


class TestIssue48Compix:
    def test_outline_lists_definitions_and_top_level_bindings(
        self, has_ast_grep: bool, has_compix: bool
    ) -> None:
        _need(has_ast_grep and has_compix, "ast-grep with the compix grammar")
        o = _outline(CX_SAMPLE)
        assert o.language == "compix"
        assert [(s.name, s.raw_kind) for s in o.symbols] == [
            ("LIMIT", "constant"),
            ("counter", "variable"),
            ("name", "variable"),
            ("add", "function"),
            ("greet", "function"),
            ("loop", "function"),
        ]
        # A `let` inside a block is a local, not a definition.
        assert "local" not in _names(o)

    def test_spans_and_positions_point_at_names(self, has_ast_grep: bool, has_compix: bool) -> None:
        _need(has_ast_grep and has_compix, "ast-grep with the compix grammar")
        lines = CX_SAMPLE.read_text().splitlines()
        by_name = {s.name: s for s in _outline(CX_SAMPLE).symbols}
        assert (by_name["greet"].span.start, by_name["greet"].span.end) == (12, 22)
        for sym in by_name.values():
            assert lines[sym.position.line - 1][sym.position.character - 1 :].startswith(sym.name)

    def test_directory_outline_includes_cx_files(
        self, has_ast_grep: bool, has_compix: bool
    ) -> None:
        _need(has_ast_grep and has_compix, "ast-grep with the compix grammar")
        (o,) = astgrep.outline((str(CX_SAMPLE.parent),))
        assert o.language == "compix"
        assert {"add", "greet", "loop"} <= set(_names(o))

    def test_show_by_name_and_by_line(
        self,
        has_ast_grep: bool,
        has_compix: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep and has_compix, "ast-grep with the compix grammar")
        code, out, _ = _cg(["show", f"{CX_SAMPLE}@add"], monkeypatch, capsys)
        assert code == 0
        assert ":8-10" in out.splitlines()[0]
        code, out, _ = _cg(["show", f"{CX_SAMPLE}:18"], monkeypatch, capsys)
        assert code == 0
        assert ":12-22" in out.splitlines()[0]
        assert out.splitlines()[-1].startswith("22|")

    def test_find_names_the_enclosing_definition(
        self,
        has_ast_grep: bool,
        has_compix: bool,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep and has_compix and has_rg, "ast-grep with the compix grammar, ripgrep")
        code, out, _ = _cg(["find", "-w", "counter", str(CX_SAMPLE)], monkeypatch, capsys)
        assert code == 0
        assert "fn greet" in out
        assert "2 match(es)" in out

    def test_find_lang_compix_globs_cx_files(self) -> None:
        assert astgrep.extension_globs()["compix"] == ("*.cx",)

    def test_ast_matches_calls_by_shape(
        self,
        has_ast_grep: bool,
        has_compix: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep and has_compix, "ast-grep with the compix grammar")
        code, out, _ = _cg(["ast", "push($$$)", str(CX_SAMPLE)], monkeypatch, capsys)
        assert code == 0
        assert "push(seen, f)" in out
        assert "fn loop" in out

    def test_lang_names_an_unmapped_file(
        self, tmp_path: Path, has_ast_grep: bool, has_compix: bool
    ) -> None:
        _need(has_ast_grep and has_compix, "ast-grep with the compix grammar")
        f = tmp_path / "prog.txt"
        f.write_text(CX_SAMPLE.read_text())
        assert _outline(f, lang="compix").language == "compix"

    def test_without_the_grammar_other_languages_still_work_and_compix_says_why(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        has_ast_grep: bool,
        reload_plugins: Callable[[], None],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        monkeypatch.setattr(compix, "unavailable_reason", lambda: "no C compiler")
        # The fixture's teardown clears the caches again before the patch is undone.
        reload_plugins()
        assert '"compix"' not in plugins.ast_grep_config().path.read_text()
        assert compix.OUTLINE_RULES not in plugins.outline_rules()
        py = tmp_path / "a.py"
        py.write_text("def f():\n    pass\n")
        assert _names(_outline(py)) == ["f"]
        with pytest.raises(astgrep.UnsupportedLanguageError, match="no C compiler"):
            _outline(CX_SAMPLE)


# --- 49. `@name` returns a forward declaration although the body is in the file ------
DECLARATIONS = FIXTURES / "declarations"


class TestIssue49DeclarationResolvesToBody:
    @pytest.mark.parametrize(
        ("file", "target", "header"),
        [
            # The issue's shape: a static prototype at the top, the body below.
            ("forward.c", "helper", ":11-14  fn helper (definition of helper"),
            ("forward.c", "hel*", ":11-14  fn helper (definition of helper"),
            # The same bug for the other C forward declarations.
            ("forward.c", "counter", ":5  var counter (definition of counter"),
            ("forward.c", "node", ":7-9  struct node (definition of node"),
            ("forward.cpp", "free_fn", ":7-9  fn free_fn (definition of free_fn"),
            ("forward.cpp", "twice", ":12-14  fn twice (definition of twice"),
            # Declared in a namespace, defined as `ns::twice` outside it.
            ("namespaced.cpp", "twice", ":5-7  fn ns::twice (definition of ns::twice"),
            # `@overload` stubs precede the implementation, top level and in a class.
            ("overloads.py", "conv", ":8-10  fn conv (definition of conv"),
            ("overloads.py", "K.m", ":18-20  fn m (definition of m"),
            ("overloads.py", "m", ":18-20  fn m (definition of m"),
            # A header has no body to find: it says so instead of "definition".
            ("only.h", "proto", ":1  fn proto (declaration of proto, no body"),
            # A trait method and its impl are different scopes: the trait wins as before.
            ("trait.rs", "speak", ":2  fn speak (declaration of speak, no body"),
            ("trait.rs", "Dog.speak", ":8-10  fn speak (definition of speak"),
        ],
    )
    def test_name_resolves_to_its_body(
        self,
        file: str,
        target: str,
        header: str,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["show", f"{DECLARATIONS / file}@{target}"], monkeypatch, capsys)
        assert code == 0
        assert header in out.splitlines()[0]


# --- 45. A run of `static MACRO(args);` locals makes a function swallow the next ones -
STATIC_MACRO_CPP = FIXTURES / "c_family" / "static_macro.cpp"


class TestIssue45StaticMacroLocals:
    def test_functions_after_macro_locals_are_listed(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = _outline(STATIC_MACRO_CPP)
        assert [(s.raw_kind, s.name, s.span.start, s.span.end) for s in o.symbols] == [
            # A file-scope `static DEFINE_MUTEX(...)` keeps the parse it had.
            ("variable", "file_lock", 1, 1),
            ("function", "first", 3, 7),
            # `static Foo(z);` is a C++ local declared in parentheses, not a macro.
            ("function", "second", 9, 12),
            ("function", "third", 14, 14),
        ]

    def test_rewrite_keeps_columns(self) -> None:
        src = STATIC_MACRO_CPP.read_text()
        out = astgrep._without_statement_macros(src)  # pyright: ignore[reportPrivateUsage]
        assert [len(line) for line in out.splitlines()] == [len(line) for line in src.splitlines()]
        assert "  static Foo(z);" in out
        assert "static DEFINE_MUTEX(file_lock);" in out
        assert "  static EIGEN" not in out


# --- 46. OCaml cannot be outlined or shown ----------------------------------------
OCAML = FIXTURES / "ocaml"


class TestIssue46OCaml:
    def test_implementation_outline(self) -> None:
        o = _outline(OCAML / "items.ml")
        assert o.language == "OCaml"
        rows = [(s.raw_kind, s.name, s.name_line, s.name_column) for s in o.symbols]
        assert rows == [
            ("variable", "x", 2, 5),
            ("function", "f", 3, 9),
            ("function", "g", 3, 23),  # `and g`
            ("function", "(+++)", 4, 5),
            # `let () =` and `let _ =` bind nothing; a tuple binds each name.
            ("variable", "p", 7, 6),
            ("variable", "q", 7, 9),
            ("type", "t", 8, 6),
            ("type", "r", 9, 5),
            ("type", "box", 10, 9),
            ("exception", "Oops", 11, 11),
            ("function", "len", 12, 10),
            ("module", "M", 13, 8),
            ("interface", "S", 18, 13),
            ("module", "F", 22, 8),
            ("module", "A", 23, 8),
            ("class", "point", 24, 7),
            ("variable", "name", 28, 10),
        ]

    def test_members(self) -> None:
        by_name = {s.name: s for s in _outline(OCAML / "items.ml").symbols}
        assert [(m.raw_kind, m.name) for m in by_name["t"].members] == [
            ("enumMember", "A"),
            ("enumMember", "B"),
        ]
        assert [m.name for m in by_name["r"].members] == ["name", "n"]
        assert [m.name for m in by_name["M"].members] == ["inner", "u", "N"]
        assert [m.name for m in by_name["M"].members[2].members] == ["deep"]
        assert [m.name for m in by_name["S"].members] == ["v", "w"]
        assert [(m.raw_kind, m.name) for m in by_name["point"].members] == [
            ("field", "px"),
            ("method", "get"),
        ]
        assert by_name["M"].span == Span(13, 17)

    def test_interface_outline(self) -> None:
        o = _outline(OCAML / "items.mli")
        assert [(s.raw_kind, s.name) for s in o.flat()] == [
            ("variable", "x"),
            ("function", "f"),
            ("type", "t"),
            ("enumMember", "A"),
            ("enumMember", "B"),
            ("module", "M"),
            ("variable", "inner"),
            ("interface", "S"),
            ("variable", "v"),
            ("exception", "Oops"),
            ("function", "len"),
        ]

    @pytest.mark.parametrize(
        ("args", "first_line", "expect"),
        [
            (["show", "items.ml@M"], "items.ml:13-17  mod M (definition of M, 5 lines)", ""),
            (["show", "items.ml:17"], "items.ml:13-17  mod M (enclosing module M, 5 lines)", ""),
            # Each hit names its innermost definition: the instance variable, the method.
            (["find", "--lang", "ocaml", "px", "."], "items.ml", "25:15  field px"),
            (["find", "--lang", "ocaml", "px", "."], "items.ml", "26:16  fn get"),
            # 17 top-level items and their members.
            (["outline", "--lang", "ocaml", "items.ml"], "items.ml OCaml", "31 symbol(s)"),
            # A directory lists the top level only, as for every other language.
            (["outline", "."], "items.ml OCaml", "items.mli OCaml"),
        ],
    )
    def test_cli(
        self,
        args: list[str],
        first_line: str,
        expect: str,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "rg")
        monkeypatch.chdir(OCAML)
        code, out, _ = _cg(args, monkeypatch, capsys)
        assert code == 0
        assert out.splitlines()[0].endswith(first_line)
        assert expect in out

    def test_directory_outline_has_no_members(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.chdir(OCAML)
        code, out, _ = _cg(["outline", "."], monkeypatch, capsys)
        assert code == 0
        assert "deep" not in out

    def test_lexer_and_parser_sources_say_why(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, _, err = _cg(["outline", str(OCAML / "lexer.mll")], monkeypatch, capsys)
        assert code == 2
        assert "ocamllex and Menhir" in err
        assert "--lang" not in err

    def test_structural_search_still_refuses(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, _, err = _cg(["ast", "let $X = 1", str(OCAML / "items.ml")], monkeypatch, capsys)
        assert code == 2
        assert "no ocaml grammar" in err


# --- 47. CSS outlines as "no symbols found" ---------------------------------------
STYLES_CSS = FIXTURES / "css" / "styles.css"


class TestIssue47Css:
    def test_outline(self) -> None:
        o = _outline(STYLES_CSS)
        assert o.language == "Css"
        assert [(s.raw_kind, s.name, s.name_line, s.name_column) for s in o.flat()] == [
            ("at-rule", "@layer base", 2, 1),
            ("rule", "html, body", 3, 3),
            ("rule", "a:hover", 6, 3),
            ("at-rule", "@media (min-width: 40rem)", 8, 1),
            ("rule", ".card > .title", 9, 3),
            ("at-rule", "@theme", 11, 1),
            ("variable", "--color-ink", 12, 3),
            ("at-rule", "@utility stack", 14, 1),
            ("at-rule", "@keyframes spin", 17, 1),
            ("rule", "from", 18, 3),
            ("rule", "to", 19, 3),
            ("at-rule", "@supports (display: grid)", 21, 1),
            ("rule", ".grid", 22, 3),
            ("rule", ":root", 24, 1),
            ("variable", "--gap", 24, 9),
            ("at-rule", "@font-face", 25, 1),
            ("at-rule", "@container sidebar (min-width: 30rem)", 26, 1),
            ("rule", ".x", 26, 41),
        ]

    def test_nested_rules_stay_members(self, tmp_path: Path) -> None:
        css = tmp_path / "n.css"
        css.write_text(
            ".card {\n  color: red;\n  & .title {\n    @media (width > 1px) {\n      gap: 0;\n    }\n  }\n}\n"
        )
        (card,) = _outline(css).symbols
        assert [(s.name, s.span) for s in card.walk()] == [
            (".card", Span(1, 8)),
            ("& .title", Span(3, 7)),
            ("@media (width > 1px)", Span(4, 6)),
        ]

    @pytest.mark.parametrize(
        ("target", "header"),
        [
            ("@layer base", ":2-7  @rule @layer base (definition of @layer base, 6 lines)"),
            ("--gap", ":24  var --gap (definition of --gap, 1 lines)"),
            (".grid", ":22  rule .grid (definition of .grid, 1 lines)"),
        ],
    )
    def test_show_by_name(
        self,
        target: str,
        header: str,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        code, out, _ = _cg(["show", f"{STYLES_CSS}@{target}"], monkeypatch, capsys)
        assert code == 0
        assert out.splitlines()[0].endswith(f"styles.css{header}")

    def test_structural_search_still_uses_ast_grep(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        code, out, _ = _cg(["ast", ".grid { $$$ }", str(STYLES_CSS)], monkeypatch, capsys)
        assert code == 0
        assert "22:3  rule .grid" in out


# --- 51. A path that starts with `-` is read as a flag ------------------------------


class TestIssue51DashPaths:
    @pytest.mark.parametrize(
        ("args", "expect"),
        [
            (["find", "hello", "--", "-u.py"], "1:5  fn hello"),
            (["outline", "--", "-u.py"], "fn     hello  [1-2]"),
            (["outline", "--", "--pre=x.py"], "class  K"),
            (["ast", "return $X", "--lang", "python", "--", "-u.py"], "2:5  fn hello"),
            (["outline", "."], "--pre=x.py"),
        ],
    )
    def test_dash_paths_are_paths(
        self,
        args: list[str],
        expect: str,
        tmp_path: Path,
        has_ast_grep: bool,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep and has_rg, "ast-grep and rg")
        (tmp_path / "-u.py").write_text("def hello():\n    return 1\n")
        (tmp_path / "--pre=x.py").write_text("class K:\n    pass\n")
        monkeypatch.chdir(tmp_path)
        code, out, err = _cg(args, monkeypatch, capsys)
        assert (code, err) == (0, "")
        assert expect in out


# --- 52. A form feed shifts every later line by one -------------------------------


class TestIssue52LineNumbering:
    def test_split_lines_counts_only_newlines(self) -> None:
        src = "a\n\x0c\x0b\x1c\u2028b\r\nc\rd\n".encode()
        assert lines.split_lines(src) == ("a", "\x0c\x0b\x1c\u2028b", "c\rd")
        assert lines.split_lines(b"") == ()
        assert lines.split_lines(b"x") == ("x",)

    def test_show_prints_the_definition_after_a_form_feed(
        self,
        tmp_path: Path,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        c = tmp_path / "f.c"
        c.write_bytes(b"int a(void) { return 1; }\n/* \x0c */\nint b(void) {\n  return 2;\n}\n")
        code, out, _ = _cg(["show", f"{c}@b"], monkeypatch, capsys)
        assert code == 0
        assert out.splitlines()[1:] == ["3| int b(void) {", "4|   return 2;", "5| }"]

    @pytest.mark.parametrize(
        ("name", "text"),
        [
            ("f.ml", b"let a = 1\n(* \x0c *)\nlet b = 2\n"),
            ("f.gd", b"var a = 1\n# \x0c\nvar b = 2\n"),
            ("f.css", b"a { color: red; }\n/* \x0c */\nb { color: red; }\n"),
        ],
    )
    def test_tree_sitter_readers_take_signatures_from_the_right_line(
        self, name: str, text: bytes, tmp_path: Path
    ) -> None:
        f = tmp_path / name
        f.write_bytes(text)
        last = _outline(f).symbols[-1]
        assert (last.name_line, last.signature[:1]) == (3, text.split(b"\n")[2][:1].decode())


class TestCachedFile:
    def test_content_names_the_file_and_it_is_written_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
        calls: list[Path] = []

        def write(path: Path) -> None:
            calls.append(path)
            path.write_text("body")

        first = cachefile.cached_file("x", ".txt", cachefile.text_digest("one"), write)
        again = cachefile.cached_file("x", ".txt", cachefile.text_digest("one"), write)
        other = cachefile.cached_file("x", ".txt", cachefile.text_digest("two"), write)
        assert first == again != other
        assert first.read_text() == "body"
        assert len(calls) == 2
        assert sorted(p.name for p in first.parent.iterdir()) == sorted([first.name, other.name])

    def test_a_failing_writer_leaves_nothing_behind(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))

        def write(path: Path) -> None:
            raise OSError("disk full")

        with pytest.raises(OSError, match="disk full"):
            cachefile.cached_file("x", ".txt", cachefile.text_digest("one"), write)
        assert list(cachefile.cache_dir().iterdir()) == []
