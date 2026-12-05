"""Regression tests for bugs filed on the Backlog.md board (TASK-N), after known-issues.md closed."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from codegrep import astgrep
from codegrep.cli import run
from codegrep.show import TargetError, parse_target, resolve

LANGS = Path(__file__).parent / "fixtures" / "outline_langs"


def _need(flag: bool, name: str) -> None:
    if not flag:
        pytest.skip(f"{name} not installed")


def _outline(name: str) -> list[tuple[str, str, int, int]]:
    outline = astgrep.outline_of(str(LANGS / name))
    assert outline is not None
    return [(s.raw_kind, s.name, s.span.start, s.span.end) for s in outline.flat()]


# --- TASK-1. Lua, Elixir, Scala and Haskell outlined to "no symbols found" ----------


class TestTask1OutlineLanguages:
    def test_lua_functions_by_every_naming_form(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        assert _outline("sample.lua") == [
            ("variable", "M", 1, 1),
            ("function", "greet", 2, 2),
            ("function", "helper", 3, 3),
            ("function", "M.run", 4, 4),
            ("function", "M:method", 5, 5),
            ("function", "M.handler", 6, 6),
            ("function", "cb", 7, 7),
        ]

    def test_elixir_modules_and_their_defs(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        got = _outline("sample.ex")
        assert [(k, n) for k, n, _, _ in got] == [
            ("module", "Greeter"),
            ("method", "greet"),
            ("method", "helper"),
            ("method", "m"),
            ("module", "Inner"),
            ("module", "Shape"),
            ("method", "area"),
            ("module", "Shape"),
            ("method", "area"),  # `def area(c) when is_map(c)`: named past the guard
            ("function", "loose"),
        ]
        assert ("method", "helper", 5, 7) in got

    def test_scala_definitions_and_members(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        got = {(k, n) for k, n, _, _ in _outline("sample.scala")}
        assert {
            ("class", "Greeter"),
            ("field", "prefix"),
            ("method", "greet"),
            ("interface", "Shape"),
            ("enum", "Color"),
            ("type", "Alias"),
            ("function", "topLevel"),
            ("variable", "answer"),
            ("class", "Indented"),  # Scala 3 indentation syntax
            ("method", "body"),
        } <= got

    def test_haskell_signature_and_equations_are_one_item(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        got = _outline("sample.hs")
        assert ("function", "greet", 18, 19) in got
        assert ("function", "helper", 21, 23) in got
        assert ("function", "<+>", 25, 26) in got
        assert ("method", "area", 15, 16) in got  # both equations of the instance method
        assert ("type", "Alias", 9, 9) in got
        assert ("object", "Area Shape", 14, 16) in got
        assert [n for _, n, _, _ in got].count("greet") == 1

    def test_show_reads_a_haskell_binding_whole(self, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        exc = resolve(parse_target(f"{LANGS / 'sample.hs'}@greet"))
        assert exc.lines == ("greet :: String -> String", 'greet name = "hi " ++ name')

    @pytest.mark.parametrize(("bare", "full"), [("run", "M.run"), ("method", "M:method")])
    def test_show_finds_a_lua_function_by_its_bare_name(
        self, bare: str, full: str, has_ast_grep: bool
    ) -> None:
        # The bare-name fallback knew only C++ `Scope::name`.
        _need(has_ast_grep, "ast-grep")
        exc = resolve(parse_target(f"{LANGS / 'sample.lua'}@{bare}"))
        assert exc.symbol is not None
        assert exc.symbol.name == full

    def test_an_ambiguous_bare_lua_name_is_reported(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "amb.lua"
        f.write_text("local A, B = {}, {}\nfunction A.run() end\nfunction B.run() end\n")
        with pytest.raises(TargetError, match=r"ambiguous .*A\.run, B\.run"):
            resolve(parse_target(f"{f}@run"))


class TestTask1UnoutlinedLanguagesSaySo:
    def test_outline_of_a_yaml_file_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["cg", "outline", str(LANGS / "sample.yaml")])
        with pytest.raises(SystemExit) as exc:
            run()
        assert exc.value.code == 2
        assert "cg has no outline for yaml files" in capsys.readouterr().err

    def test_a_yaml_file_beside_an_outlined_one_is_skipped(
        self,
        has_ast_grep: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        files = [str(LANGS / "sample.yaml"), str(LANGS / "sample.lua")]
        monkeypatch.setattr(sys, "argv", ["cg", "outline", *files])
        with pytest.raises(SystemExit) as exc:
            run()
        assert exc.value.code == 0
        assert "7 symbol(s)" in capsys.readouterr().out

    def test_show_by_name_in_a_yaml_file_says_why(self) -> None:
        with pytest.raises(TargetError, match="cg has no outline for yaml files"):
            resolve(parse_target(f"{LANGS / 'sample.yaml'}@b"))

    def test_a_name_missing_from_an_empty_outline_says_it_is_empty(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "empty.py"
        f.write_text("# nothing\n")
        with pytest.raises(TargetError, match="Its outline lists no definitions"):
            resolve(parse_target(f"{f}@zz"))


# --- TASK-2. An unreadable file read as "no matches" ------------------------------


@pytest.fixture
def locked_file(tmp_path: Path) -> Iterator[Path]:
    f = tmp_path / "a.py"
    f.write_text("def f():\n    pass\n")
    f.chmod(0)
    yield f
    f.chmod(0o644)


class TestTask2UnreadablePaths:
    @pytest.mark.parametrize(
        "args",
        [
            ["ast", "pass", "--lang", "python", "{f}"],
            ["outline", "{f}"],
            ["show", "{f}:1"],
            ["find", "pass", "{f}"],
        ],
    )
    def test_a_named_unreadable_file_exits_two_and_says_so(
        self,
        args: list[str],
        locked_file: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        # `cg ast` said "no matches", `cg outline` blamed the language, `cg show`
        # raised a PermissionError traceback.
        monkeypatch.setattr(sys, "argv", ["cg", *(a.format(f=locked_file) for a in args)])
        with pytest.raises(SystemExit) as exc:
            run()
        assert exc.value.code == 2
        assert "cannot read" in capsys.readouterr().err

    def test_ast_over_a_directory_names_the_files_it_could_not_read(
        self, locked_file: Path, has_ast_grep: bool, has_rg: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        _need(has_ast_grep and has_rg, "ast-grep and rg")
        (locked_file.parent / "b.py").write_text("def g():\n    pass\n")
        with caplog.at_level(logging.WARNING, logger="codegrep"):
            hits = astgrep.search("pass", (str(locked_file.parent),), lang="python")
        assert [Path(h.file).name for h in hits] == ["b.py"]
        assert any("a.py" in r.getMessage() for r in caplog.records)

    @pytest.mark.parametrize(
        ("name", "code"),
        [
            ("x.gd", "func f():\n\tpass\n"),
            ("x.css", ".a { color: red; }\n"),
            ("x.svelte", "<script>\nfunction g() {}\n</script>\n"),
            ("x.py", "def f():\n    pass\n"),
        ],
    )
    def test_outline_of_a_directory_skips_an_unreadable_file_with_a_warning(
        self,
        name: str,
        code: str,
        tmp_path: Path,
        has_ast_grep: bool,
        has_rg: bool,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # The GDScript, CSS and Svelte readers raised PermissionError; ast-grep's own
        # outline printed an ERROR line to stderr that cg dropped, and exited 0.
        _need(has_ast_grep and has_rg, "ast-grep and rg")
        locked = tmp_path / name
        locked.write_text(code)
        locked.chmod(0)
        try:
            with caplog.at_level(logging.WARNING, logger="codegrep"):
                outlines = astgrep.outline((str(tmp_path),))
        finally:
            locked.chmod(0o644)
        assert not any(o.symbols for o in outlines)
        assert any(name in r.getMessage() for r in caplog.records)


# --- TASK-3. ast-grep's "pattern contains an ERROR node" warning was dropped -------


class TestTask3PatternWarning:
    def test_a_pattern_that_does_not_parse_is_reported(
        self, tmp_path: Path, has_ast_grep: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "a.py"
        f.write_text("f(1)\n")
        with caplog.at_level(logging.WARNING, logger="codegrep"):
            assert astgrep.search("f(", (str(f),), lang="python") == ()
        assert any("does not parse as python" in r.getMessage() for r in caplog.records)

    def test_a_pattern_that_parses_is_not(
        self, tmp_path: Path, has_ast_grep: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "a.py"
        f.write_text("f(1)\n")
        with caplog.at_level(logging.WARNING, logger="codegrep"):
            assert len(astgrep.search("f($A)", (str(f),), lang="python")) == 1
        assert not caplog.records


# --- TASK-4. A misparsed C++ member was outlined with an empty name ---------------


def test_task4_a_member_recovered_around_an_ifdef_has_a_name(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    # Cut down from CLI11's TypeTools.hpp: an `#ifdef` inside `decltype(...)`.
    _need(has_ast_grep, "ast-grep")
    f = tmp_path / "t.hpp"
    f.write_text(
        "template <typename T, typename C> class is_direct_constructible {\n"
        "    template <typename TT, typename CC>\n"
        "    static auto test(int, std::true_type) -> decltype(\n"
        "#ifdef __CUDACC__\n#ifdef DIAG\n#pragma nv_diag_suppress 2361\n#else\n"
        "#pragma diag_suppress 2361\n#endif\n#endif\n"
        "        TT{std::declval<CC>()}\n"
        "#ifdef __CUDACC__\n#ifdef DIAG\n#pragma nv_diag_default 2361\n#else\n"
        "#pragma diag_default 2361\n#endif\n#endif\n"
        "        ,\n        std::is_move_assignable<TT>());\n"
        "};\n"
    )
    outline = astgrep.outline_of(str(f))
    assert outline is not None
    assert all(s.name for s in outline.flat())


# --- TASK-5. A module named by a string literal sat at column 1 -------------------


def test_task5_a_string_literal_name_is_positioned_inside_its_quotes(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    _need(has_ast_grep, "ast-grep")
    f = tmp_path / "m.ts"
    f.write_text('declare module "@apollo/client" {\n  export const x: number;\n}\n')
    outline = astgrep.outline_of(str(f))
    assert outline is not None
    (mod,) = outline.symbols
    assert (mod.name, mod.name_line, mod.name_column) == ("@apollo/client", 1, 17)


# --- TASK-6. Templated C++ member declarations were constructors, or missing ------


def test_task6_templated_member_declarations_are_methods(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    _need(has_ast_grep, "ast-grep")
    f = tmp_path / "t.hpp"
    f.write_text(
        "class A {\n"
        "  template <typename T> void f(T);\n"
        "  template <typename T> T* p();\n"
        "  template <typename T> T& r();\n"
        "  template <typename T> A(T);\n"
        "  template <typename T> static auto test(int) -> int;\n"
        "};\n"
        "template <typename T> struct W {\n"
        "  W();\n"
        "  template <typename U> void m(U);\n"
        "};\n"
    )
    outline = astgrep.outline_of(str(f))
    assert outline is not None
    got = {(s.name, s.raw_kind) for c in outline.symbols for s in c.members}
    assert got == {
        ("f", "method"),
        ("p", "method"),
        ("r", "method"),
        ("A", "constructor"),
        ("test", "method"),
        ("W", "constructor"),
        ("m", "method"),
    }


# --- TASK-7. `T (min)()` was a field, or named with its parentheses ---------------


def test_task7_a_parenthesised_function_name_is_a_function(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    _need(has_ast_grep, "ast-grep")
    f = tmp_path / "t.hpp"
    f.write_text(
        "struct L {\n"
        "  static int (min)() { return 0; }\n"
        "  static int (max)();\n"
        "  int (*cb)(int);\n"
        "};\n"
        "template <typename T> struct M {\n"
        "  static T (lo)();\n"
        "  template <class U> static auto (check)(U) -> int;\n"
        "};\n"
        "int (top)(void) { return 0; }\n"
    )
    outline = astgrep.outline_of(str(f))
    assert outline is not None
    got = {(s.name, s.raw_kind) for s in outline.flat()}
    assert {("min", "method"), ("max", "method"), ("lo", "method"), ("check", "method")} <= got
    assert ("cb", "field") in got
    assert ("top", "function") in got
    assert not any(name.startswith("(") for name, _ in got)


# --- TASK-17. An `#if` group inside a function body swallowed the functions after it --

IFDEF_IN_BODY = Path(__file__).parent / "fixtures" / "c_family" / "ifdef_in_body.c"


def test_task17_functions_after_in_body_conditionals_are_outlined(has_ast_grep: bool) -> None:
    # `interrupt` has two `#ifdef` branches that each open `if (...) {`; read
    # with both branches kept it has one brace too many and was not listed.
    _need(has_ast_grep, "ast-grep")
    outline = astgrep.outline_of(str(IFDEF_IN_BODY))
    assert outline is not None
    assert [(s.name, s.span.start, s.span.end) for s in outline.symbols] == [
        ("pick", 1, 33),
        ("interrupt", 35, 46),
        ("after", 48, 55),
    ]
    excerpt = resolve(parse_target(f"{IFDEF_IN_BODY}@interrupt"))
    assert (excerpt.span.start, excerpt.span.end) == (35, 46)


def test_task17_rewrite_keeps_the_first_branch_and_every_column() -> None:
    src = IFDEF_IN_BODY.read_text()
    out = astgrep._without_inner_conditionals(src)  # pyright: ignore[reportPrivateUsage]
    assert [len(line) for line in out.splitlines()] == [len(line) for line in src.splitlines()]
    assert "  if (sigaction (flag) < 0) {" in out
    assert "siginterrupt" not in out
    assert '"  b - the b one\\n"' in out
    assert "disabled" not in out
    assert "#" not in out.split("after (void)")[0]
    # `#if 0` is left as it is.
    assert "#if 0\n  never ();\n#endif" in out


def test_task17_file_scope_conditionals_are_left_alone() -> None:
    src = (
        "#ifdef A\n#  define X \\\n    1\n#else\nint y;\n#endif\n"
        "struct s {\n#ifdef B\n  int b;\n#endif\n  int c;\n#ifdef C\n  int d;\n#endif\n};\n"
    )
    out = astgrep._without_inner_conditionals(src)  # pyright: ignore[reportPrivateUsage]
    # The file-scope group, whose `#define` continues on an indented line, is
    # left; so is `#ifdef C`, whose `#endif` is followed by `};` at column 1.
    # `#ifdef B` is inside braces with indented code after each directive.
    assert out.startswith("#ifdef A\n#  define X \\\n    1\n#else\nint y;\n#endif\n")
    assert "#ifdef B" not in out
    assert "#ifdef C\n  int d;\n#endif\n};" in out
