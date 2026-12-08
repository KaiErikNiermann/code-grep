"""Search, symbol annotation, and the ast-grep bridge."""

from __future__ import annotations

from pathlib import Path

import pytest

from codegrep import astgrep, search
from codegrep.models import SymbolKind
from codegrep.paths import PathNotFoundError
from codegrep.search import SearchOptions


def _need(flag: bool, name: str) -> None:
    if not flag:
        pytest.skip(f"{name} not installed")


class TestOutlineParsing:
    def test_converts_zero_indexed_json_to_one_indexed_lines(
        self, py_file: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        o = astgrep.outline_of(str(py_file))
        assert o is not None
        (greeter,) = [s for s in o.symbols if s.name == "Greeter"]
        src = py_file.read_text().splitlines()
        # The reported start line must actually be the `class Greeter` line.
        assert src[greeter.span.start - 1].startswith("class Greeter")

    def test_name_column_points_at_the_identifier(self, py_file: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = astgrep.outline_of(str(py_file))
        assert o is not None
        (fn,) = [s for s in o.flat() if s.name == "free_function"]
        line = py_file.read_text().splitlines()[fn.span.start - 1]
        # This is what makes the emitted position usable as an LSP coordinate.
        assert line[fn.name_column - 1 :].startswith("free_function")

    def test_name_position_skips_substrings_and_finds_a_later_line(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        # GNU style: `b` is absent from the first line except inside `PyObject`.
        c_file = tmp_path / "m.c"
        c_file.write_text("PyObject *\nb(PyObject *self) {\n    return NULL;\n}\n")
        o = astgrep.outline_of(str(c_file))
        assert o is not None
        (fn,) = [s for s in o.flat() if s.name == "b"]
        assert (fn.span.start, fn.position.line, fn.position.character) == (1, 2, 1)

    def test_name_position_skips_a_comment(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        # Blender's MOD_skin.cc: the field's name was placed in the comment above
        # its declarator, and a later pass then dropped it as a name in a comment.
        c_file = tmp_path / "s.c"
        c_file.write_text(
            "struct S {\n  struct {\n    /* no merge if frame is null */\n"
            "    int corner;\n  } merge[4];\n};\n"
        )
        o = astgrep.outline_of(str(c_file))
        assert o is not None
        (field,) = [s for s in o.flat() if s.name == "merge"]
        assert (field.name_line, field.name_column) == (5, 5)

    def test_name_position_skips_a_trailing_comment(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        # TSX from Backlog.md: `label?: string; // optional label` is named at `label`.
        ts_file = tmp_path / "p.tsx"
        ts_file.write_text("interface P {\n  label?: string; // optional label\n}\n")
        o = astgrep.outline_of(str(ts_file))
        assert o is not None
        (field,) = [s for s in o.flat() if s.name == "label"]
        assert (field.name_line, field.name_column) == (2, 3)

    def test_normalises_language_specific_kinds(self, rs_file: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = astgrep.outline_of(str(rs_file))
        assert o is not None
        kinds = {s.name: s.kind for s in o.flat()}
        assert kinds["Point"] is SymbolKind.CLASS  # Rust `struct` -> CLASS
        assert kinds["Shape"] is SymbolKind.TYPE  # Rust `enum`  -> TYPE
        assert kinds["area"] is SymbolKind.FUNCTION

    def test_members_are_nested_for_a_single_file(self, py_file: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        o = astgrep.outline_of(str(py_file))
        assert o is not None
        (greeter,) = [s for s in o.symbols if s.name == "Greeter"]
        assert {m.name for m in greeter.members} >= {"greet", "shout"}


# GNU-style C with a pointer return type and the bare CPython GIL macros: the
# shape of nearly every function in a C extension module.
C_SAMPLE = """\
int first(void) { return 1; }

PyObject *
gil_released(PyObject *self) {
    int x;
    Py_BEGIN_ALLOW_THREADS
    x = work();
    Py_END_ALLOW_THREADS
    if (x) {
        return NULL;
    }
    return NULL;
}

struct s **two_stars(void) { return 0; }

int last(void) { return 3; }
"""


class TestCOutline:
    def test_pointer_returning_and_macro_wrapped_functions_are_listed(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "ext.c"
        f.write_text(C_SAMPLE)
        o = astgrep.outline_of(str(f))
        assert o is not None
        spans = {s.name: (s.span.start, s.span.end) for s in o.symbols}
        # No `if` misread as a K&R function after `Py_END_ALLOW_THREADS`, and the
        # spans are those of the real file, not of the macro-free copy.
        assert spans == {
            "first": (1, 1),
            "gil_released": (3, 13),
            "two_stars": (15, 15),
            "last": (17, 17),
        }

    def test_directory_outline_gets_the_same_functions(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        (tmp_path / "ext.c").write_text(C_SAMPLE)
        (o,) = astgrep.outline((str(tmp_path),))
        assert [s.name for s in o.symbols] == ["first", "gil_released", "two_stars", "last"]

    def test_cpp_reference_and_pointer_returns(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "x.cpp"
        f.write_text("int &ref(int &x) { return x; }\nint *K::ptr() { return 0; }\n")
        o = astgrep.outline_of(str(f))
        assert o is not None
        assert [s.name for s in o.symbols] == ["ref", "K::ptr"]

    def test_macro_expansion_keeps_every_column(self, tmp_path: Path) -> None:
        f = tmp_path / "m.c"
        src = "a;\r\n  Py_BEGIN_ALLOW_THREADS\n  Py_END_ALLOW_THREADS x;\n"
        f.write_bytes(src.encode())
        # Read as the outline reads it: no newline translation, so `\r\n` survives.
        source = astgrep._source(str(f))  # pyright: ignore[reportPrivateUsage]
        assert source is not None
        out = astgrep._without_statement_macros(source)  # pyright: ignore[reportPrivateUsage]
        assert [len(line) for line in out.split("\n")] == [len(line) for line in src.split("\n")]
        assert out.split("\n")[1].strip() == "{"

    def test_file_without_macros_is_not_rewritten(self, py_file: Path) -> None:
        rewritten = astgrep._rewritten_source(str(py_file), "C", explicit_lang=False)  # pyright: ignore[reportPrivateUsage]
        assert rewritten is None


class TestFind:
    def test_annotates_hits_with_the_enclosing_definition(
        self, tree: Path, has_rg: bool, has_ast_grep: bool
    ) -> None:
        _need(has_rg, "rg")
        _need(has_ast_grep, "ast-grep")
        hits = search.find("joined", (str(tree),), SearchOptions())
        assert hits
        assert all(h.enclosing is not None and h.enclosing.name == "greet" for h in hits)

    def test_decorator_line_resolves_to_the_definition_it_decorates(
        self, tmp_path: Path, has_rg: bool, has_ast_grep: bool
    ) -> None:
        _need(has_rg, "rg")
        _need(has_ast_grep, "ast-grep")
        (tmp_path / "m.py").write_text(
            "import functools\n\n\nclass K:\n    @functools.cache\n    def meth(self):\n"
            "        return 1\n\n\n@functools.cache\ndef top():\n    return 2\n"
        )
        hits = search.find(r"@functools\.cache", (str(tmp_path),), SearchOptions())
        assert [(h.line, h.enclosing.name if h.enclosing else None) for h in hits] == [
            (5, "meth"),
            (10, "top"),
        ]

    def test_definition_under_an_attributed_block_is_its_own_enclosing(
        self, tmp_path: Path, has_rg: bool, has_ast_grep: bool
    ) -> None:
        _need(has_rg, "rg")
        _need(has_ast_grep, "ast-grep")
        # From WebKit's WebPage+Transferable.swift: the walk up from line 4 counted
        # the extension's `{` as an open attribute bracket, reached `@available`,
        # and gave the hit to the struct defined after it, `Region`.
        (tmp_path / "w.swift").write_text(
            "@available(tvOS, unavailable)\nextension WebPage: Transferable {\n"
            "    /// A configuration.\n    public struct Config: Sendable {\n"
            "        public struct Region: Sendable {\n            let x: Int\n        }\n"
            "    }\n}\n"
        )
        hits = search.find("Config", (str(tmp_path),), SearchOptions(fixed_string=True))
        assert [(h.line, h.enclosing.name if h.enclosing else None) for h in hits] == [
            (4, "Config")
        ]

    def test_second_annotation_of_a_class_is_the_class(
        self, tmp_path: Path, has_rg: bool, has_ast_grep: bool
    ) -> None:
        _need(has_rg, "rg")
        _need(has_ast_grep, "ast-grep")
        # From auth0-java: a Java class's span starts at its first annotation, and a
        # hit on the second went forward to the class's first field. The class's
        # name was also placed at `C` in `C.Builder.class`, a line early.
        path = tmp_path / "C.java"
        path.write_text(
            "package p;\n\n@A(x = 1)\n@B(builder = C.Builder.class)\n"
            "public final class C implements I {\n    private final int a;\n}\n"
        )
        hits = search.find("@", (str(path),), SearchOptions(fixed_string=True))
        assert [(h.line, h.enclosing.name if h.enclosing else None) for h in hits] == [
            (3, "C"),
            (4, "C"),
        ]
        (o,) = astgrep.outline((str(path),))
        assert (o.symbols[0].name_line, o.symbols[0].name_column) == (5, 20)

    def test_class_name_is_not_the_interface_it_implements(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        # From Firefox's Codec.java: the name was placed at `AsyncCodec.Callbacks`.
        path = tmp_path / "Codec.java"
        path.write_text(
            "class Codec {\n  private final class Callbacks implements AsyncCodec.Callbacks {\n  }\n}\n"
        )
        (o,) = astgrep.outline((str(path),))
        (inner,) = o.symbols[0].members
        assert (inner.name, inner.name_line, inner.name_column) == ("Callbacks", 2, 23)

    def test_lang_filter_excludes_other_file_types(self, tree: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        # `free_function` appears in prose in notes.md as well as in the Python.
        everywhere = search.find("free_function", (str(tree),), SearchOptions(), annotated=False)
        assert any(h.file.endswith(".md") for h in everywhere)
        python_only = search.find(
            "free_function", (str(tree),), SearchOptions(lang="python"), annotated=False
        )
        assert python_only
        assert not any(h.file.endswith(".md") for h in python_only)

    def test_column_is_the_match_offset_not_the_line_start(self, tree: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        (hit,) = search.find(
            "CONST", (str(tree / "pkg" / "a.py"),), SearchOptions(), annotated=False
        )
        assert hit.column == 1
        indented = search.find(
            "joined", (str(tree / "pkg" / "a.py"),), SearchOptions(), annotated=False
        )
        assert all(h.column > 1 for h in indented)

    def test_column_counts_characters_as_outline_does(
        self, tmp_path: Path, has_rg: bool, has_ast_grep: bool
    ) -> None:
        _need(has_rg, "rg")
        _need(has_ast_grep, "ast-grep")
        # ripgrep's offset counts bytes, so each `é` put the hit one column past
        # where `cg outline` (and an editor) has the name.
        path = tmp_path / "u.js"
        path.write_text('const s = "éé"; const z1 = 1;\n', encoding="utf-8")
        (hit,) = search.find("z1", (str(path),), SearchOptions(), annotated=False)
        (o,) = astgrep.outline((str(path),))
        assert hit.column == next(s.name_column for s in o.symbols if s.name == "z1") == 23

    def test_line_that_is_not_utf8_keeps_its_text_and_column(
        self, tmp_path: Path, has_rg: bool
    ) -> None:
        _need(has_rg, "rg")
        # ripgrep sends such a line base64-encoded, with no `text`: it printed empty.
        path = tmp_path / "latin.py"
        path.write_bytes(b'x = "\xe9\xe9"; z1 = 1\n')
        (hit,) = search.find("z1", (str(path),), SearchOptions(), annotated=False)
        assert (hit.column, hit.text) == (11, 'x = "��"; z1 = 1')

    def test_fixed_string_does_not_interpret_regex_metacharacters(
        self, tmp_path: Path, has_rg: bool
    ) -> None:
        _need(has_rg, "rg")
        f = tmp_path / "a.py"
        f.write_text("axb = 1\nc = 'a.b'\n")
        assert len(search.find("a.b", (str(f),), SearchOptions(), annotated=False)) == 2
        assert (
            len(search.find("a.b", (str(f),), SearchOptions(fixed_string=True), annotated=False))
            == 1
        )

    def test_no_match_returns_empty_not_an_error(self, tree: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        assert search.find("zzz_nothing_here", (str(tree),), SearchOptions()) == ()

    def test_unparseable_files_come_back_unannotated(
        self, tree: Path, has_rg: bool, has_ast_grep: bool
    ) -> None:
        _need(has_rg, "rg")
        _need(has_ast_grep, "ast-grep")
        hits = search.find("mentioned", (str(tree),), SearchOptions())
        assert hits and all(h.enclosing is None for h in hits)


class TestContext:
    def _file(self, tmp_path: Path) -> Path:
        f = tmp_path / "ctx.py"
        f.write_text("".join(f"line{n}\n" for n in range(1, 11)))
        return f

    def test_attaches_lines_on_each_side(self, tmp_path: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        f = self._file(tmp_path)
        opts = SearchOptions(before_context=2, after_context=1)
        (hit,) = search.find("line5", (str(f),), opts, annotated=False)
        assert [(c.line, c.text) for c in hit.before] == [(3, "line3"), (4, "line4")]
        assert [(c.line, c.text) for c in hit.after] == [(6, "line6")]

    def test_a_neighbouring_match_is_a_hit_not_context(self, tmp_path: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        f = self._file(tmp_path)
        opts = SearchOptions(before_context=2, after_context=2)
        first, second = search.find("line[46]$", (str(f),), opts, annotated=False)
        assert [c.line for c in first.after] == [5]
        assert [c.line for c in second.before] == [5]

    def test_context_survives_annotation(
        self, tmp_path: Path, has_rg: bool, has_ast_grep: bool
    ) -> None:
        _need(has_rg, "rg")
        _need(has_ast_grep, "ast-grep")
        f = self._file(tmp_path)
        (hit,) = search.find("line5", (str(f),), SearchOptions(after_context=1))
        assert [c.line for c in hit.after] == [6]

    def test_no_context_by_default(self, tmp_path: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        f = self._file(tmp_path)
        (hit,) = search.find("line5", (str(f),), SearchOptions(), annotated=False)
        assert hit.before == hit.after == ()


class TestRegexFlavour:
    r"""A grep habit (`a\|b`) is a well-formed Rust-regex pattern that matches
    nothing, so the only place to catch it is an empty result."""

    @pytest.mark.parametrize(
        ("pattern", "expected"),
        [
            (r"Substrate\|makeListQuery", (r"\|",)),
            (r"foo\(bar\)", (r"\(", r"\)")),
            (r"a\+b\?", (r"\+", r"\?")),
            (r"a\|b\|c", (r"\|",)),  # deduplicated
            ("Substrate|makeListQuery", ()),  # correct ERE alternation
            (r"a\.b", ()),  # `\.` means the same in both flavours
            (r"a\\|b", ()),  # escaped backslash, then real alternation
        ],
    )
    def test_detects_only_bre_only_escapes(self, pattern: str, expected: tuple[str, ...]) -> None:
        assert search.bre_escapes(pattern) == expected

    def test_hint_names_the_flavour_and_the_fix(self) -> None:
        hint = search.regex_flavour_hint(r"Substrate\|makeListQuery")
        assert hint is not None
        assert "alternation is `a|b`" in hint

    def test_no_hint_for_a_pattern_with_nothing_suspicious(self) -> None:
        assert search.regex_flavour_hint("Substrate|makeListQuery") is None


class TestAstPattern:
    def test_structural_pattern_ignores_textual_lookalikes(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "a.py"
        f.write_text(
            "conn.execute('select 1')\n"
            "# conn.execute('in a comment')\n"
            "note = 'conn.execute in a string'\n"
        )
        hits = astgrep.search("conn.execute($$$)", (str(f),), lang="python")
        # Text search would return 3; the AST knows only one is a real call.
        assert len(hits) == 1
        assert hits[0].line == 1

    def test_multiline_match_text_is_collapsed_to_one_line(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        f = tmp_path / "a.py"
        f.write_text("foo(\n    1,\n    2,\n)\n")
        (hit,) = astgrep.search("foo($$$)", (str(f),), lang="python")
        assert "\n" not in hit.text
        assert hit.text.endswith("...")


class TestLanguageDetection:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("a.py", "python"),
            ("a.rs", "rust"),
            ("a.tsx", "tsx"),
            # OCaml is outlined with tree-sitter-ocaml, not ast-grep.
            ("a.mli", "ocaml"),
            ("a.hs", "haskell"),
            ("a.zzz", None),
        ],
    )
    def test_extension_mapping(self, name: str, expected: str | None) -> None:
        assert astgrep.language_for(Path(name)) == expected


class TestFailLoud:
    """A typo'd path and an unsupported language must not look like 'no results'."""

    def test_missing_path_raises_rather_than_returning_empty(self) -> None:
        # ast-grep prints to stderr but exits 0 here, so without an explicit
        # check this silently reads as a clean empty result.
        with pytest.raises(PathNotFoundError, match="no such path"):
            astgrep.outline(("definitely/not/here",))

    def test_find_rejects_a_missing_path_rather_than_reporting_no_matches(self) -> None:
        # rg exits 2 here but still prints a well-formed empty JSON summary, so
        # the returncode alone cannot separate "searched, found nothing" from
        # "never searched".
        with pytest.raises(PathNotFoundError, match="no such path"):
            search.find("anything", ("definitely/not/here/",), SearchOptions())

    def test_unsupported_language_names_the_limitation(self, tmp_path: Path) -> None:
        # OCaml outlines, but structural search still needs ast-grep.
        (tmp_path / "a.ml").write_text("let x = 1\n")
        with pytest.raises(astgrep.UnsupportedLanguageError, match="no ocaml grammar"):
            astgrep.search("let $X = 1", (str(tmp_path),), lang="ocaml")

    def test_outline_of_degrades_to_none_instead_of_raising(self) -> None:
        # `cg find` annotation must never fail a search over an unparseable file.
        assert astgrep.outline_of("definitely/not/here.py") is None

    def test_ocaml_text_search_still_filters_by_extension(
        self, tmp_path: Path, has_rg: bool
    ) -> None:
        _need(has_rg, "rg")
        (tmp_path / "a.ml").write_text("let pp_x = 1\n")
        (tmp_path / "b.py").write_text("pp_x = 1\n")
        hits = search.find("pp_x", (str(tmp_path),), SearchOptions(lang="ocaml"), annotated=False)
        assert [Path(h.file).name for h in hits] == ["a.ml"]

    def test_empty_path_argument_is_rejected(self) -> None:
        # `cg outline $f` with an unset f: Path("") resolves to ".", so without
        # an explicit guard this silently outlines the entire tree.
        with pytest.raises(PathNotFoundError, match="empty path"):
            astgrep.outline(("",))
