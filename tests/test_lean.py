"""Lean 4 through the `lean` plugin: command splitting, outlines, show, find and ast."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from codegrep import astgrep
from codegrep.cli import app
from codegrep.models import Outline, Symbol
from codegrep.plugins import lean
from codegrep.plugins.lean import staging
from codegrep.plugins.lean.commands import comment_depth_after, ranges, split

SAMPLE = Path(__file__).parent / "fixtures" / "lean" / "Sample.lean"
runner = CliRunner()


@pytest.fixture
def has_lean() -> bool:
    return lean.unavailable_reason() is None


def _need_lean(has_lean: bool) -> None:
    if not has_lean:
        pytest.skip(f"the Lean grammar cannot be built here: {lean.unavailable_reason()}")


def _texts(source: bytes) -> list[bytes]:
    return [source[c.start.byte : c.end.byte] for c in split(source)]


def _first_lines(source: bytes) -> list[bytes]:
    return [t.lstrip().split(b"\n", 1)[0] for t in _texts(source)]


def _tree(symbols: tuple[Symbol, ...], depth: int = 0) -> list[tuple[int, str, str]]:
    out: list[tuple[int, str, str]] = []
    for s in symbols:
        out.append((depth, s.raw_kind, s.name))
        out += _tree(s.members, depth + 1)
    return out


def _outline(path: Path = SAMPLE) -> Outline:
    (o,) = astgrep.outline((str(path),))
    return o


class TestSplit:
    def test_doc_comment_and_attributes_stay_with_their_declaration(self) -> None:
        src = b"def a := 1\n/-- doc -/\n@[simp]\ntheorem t : True := trivial\n"
        assert _texts(src) == [
            b"def a := 1\n",
            b"/-- doc -/\n@[simp]\ntheorem t : True := trivial\n",
        ]

    def test_an_attribute_line_with_a_comment_stays_with_its_declaration(self) -> None:
        # String/Basic.lean: `@[inline] -- for the defeq ...` stayed in the command
        # before it, with the doc comment above it.
        src = b"def a := 1\n/-- doc -/\n@[inline] -- why\ndef b := 2\n"
        assert _texts(src) == [b"def a := 1\n", b"/-- doc -/\n@[inline] -- why\ndef b := 2\n"]

    def test_core_option_and_explanation_commands_start_commands(self) -> None:
        src = (
            b"def a := 1\nregister_builtin_option pp.x : Bool := {\n  defValue := false\n}\n"
            b"register_error_explanation lean.y {\n}\ndocs_to_verso LE.opposite\n"
        )
        assert _first_lines(src) == [
            b"def a := 1",
            b"register_builtin_option pp.x : Bool := {",
            b"register_error_explanation lean.y {",
            b"docs_to_verso LE.opposite",
        ]

    def test_a_doc_comment_before_a_constructor_starts_nothing(self) -> None:
        src = b"inductive T\n/-- one -/\n| a\n/-- two -/\n| b\ndef x := 1\n"
        assert _first_lines(src) == [b"inductive T", b"def x := 1"]

    def test_column_0_arms_and_deriving_continue_a_declaration(self) -> None:
        src = b"def f : Nat \xe2\x86\x92 Nat\n| 0 => 0\n| n => n\nstructure S where\n  x : Nat\nderiving Repr\n"
        assert _first_lines(src) == [b"def f : Nat \xe2\x86\x92 Nat", b"structure S where"]

    def test_deriving_instance_is_a_command(self) -> None:
        assert _first_lines(b"def a := 1\nderiving instance Repr for Foo\n")[1] == (
            b"deriving instance Repr for Foo"
        )

    def test_indented_declarations_start_commands_but_indented_open_does_not(self) -> None:
        src = (
            b"mutual\n  def even : Nat \xe2\x86\x92 Bool\n    | _ => true\n"
            b"  def odd : Nat \xe2\x86\x92 Bool\n    | _ => false\nend\n"
            b"theorem t : True := by\n  open Nat in\n  set_option x 1 in\n  trivial\n"
        )
        assert _first_lines(src) == [
            b"mutual",
            b"def even : Nat \xe2\x86\x92 Bool",
            b"def odd : Nat \xe2\x86\x92 Bool",
            b"end",
            b"theorem t : True := by",
        ]

    def test_a_structure_field_with_a_modifier_starts_nothing(self) -> None:
        src = b"structure S where\n  private x : Nat\n  protected y : Nat\n"
        assert len(split(src)) == 1

    def test_nothing_starts_inside_a_block_comment(self) -> None:
        src = b"/-\ndef notCode := 1\n-/\ndef code := 1\n"
        assert _first_lines(src) == [b"/-", b"def code := 1"]

    def test_an_attribute_holding_a_doc_comment_closes_at_its_bracket(self) -> None:
        src = b"@[to_additive /-- a doc\ncomment -/]\ndef a := 1\ndef b := 2\n"
        assert _first_lines(src) == [b"@[to_additive /-- a doc", b"def b := 2"]

    def test_a_string_continued_past_its_line_keeps_its_brackets(self) -> None:
        src = b'@[deprecated "goes on \\\n  past" (since := "x")]\ndef a := 1\ndef b := 2\n'
        assert _first_lines(src) == [b'@[deprecated "goes on \\', b"def b := 2"]

    @pytest.mark.parametrize(
        ("line", "before", "after"),
        [
            (b"/-- A package -- its location -/", 0, 0),
            (b"/- /- -/", 0, 1),
            (b'def s := "/-" -- /-', 0, 0),
            (b"text -- inside a comment", 1, 1),
            (b"c = '\"' /-", 0, 1),
            (b'x\' := "/-"', 0, 0),
        ],
    )
    def test_comment_depth(self, line: bytes, before: int, after: int) -> None:
        assert comment_depth_after(line, before) == after

    def test_public_meta_and_attributes_are_left_out_of_the_parse(self) -> None:
        src = b"/-- d -/\n@[simp] public meta def a := 1\n"
        (command,) = split(src)
        parsed = b"".join(src[a.byte : b.byte] for a, b in ranges(command))
        assert parsed == b"/-- d -/\n   def a := 1\n"
        assert command.head is not None
        assert command.head.row == 1

    def test_a_command_with_nothing_to_parse_has_no_ranges(self) -> None:
        src = b"@[simp]"
        (command,) = split(src)
        assert ranges(command) == []


class TestOutline:
    def test_symbols_nest_under_their_namespaces(self, has_lean: bool) -> None:
        _need_lean(has_lean)
        o = _outline()
        assert o.language == "Lean"
        assert _tree(o.symbols) == [
            (0, "namespace", "Geometry"),
            (1, "structure", "Point"),
            (2, "field", "x"),
            (2, "field", "y"),
            (2, "field", "z"),
            (1, "inductive", "Shape"),
            (2, "constructor", "circle"),
            (2, "constructor", "square"),
            (1, "class", "HasArea"),
            (2, "field", "area"),
            (1, "instance", "HasArea Shape"),
            (2, "def", "area"),
            (1, "def", "Point.origin"),
            (1, "theorem", "origin_x"),
            (1, "def", "withDocAttribute"),
            (1, "def", "afterContinuedString"),
            (1, "def", "area"),
            (2, "def", "go"),
            (1, "def", "isEven"),
            (1, "def", "isOdd"),
            (1, "def", "helper"),
            (1, "namespace", "Nested"),
            (2, "abbrev", "Size"),
            (0, "inductive", "Decision"),
        ]

    def test_names_sit_at_their_positions(self, has_lean: bool) -> None:
        _need_lean(has_lean)
        lines = SAMPLE.read_text().splitlines()
        for s in _outline().flat():
            at = lines[s.position.line - 1][s.position.character - 1 :]
            assert at.startswith(s.name), (s.name, at)
            assert s.span.start <= s.name_line <= s.span.end

    def test_spans_take_in_attributes_and_namespaces_end_at_their_end(self, has_lean: bool) -> None:
        _need_lean(has_lean)
        by_name = {s.name: s for s in _outline().flat()}
        assert (by_name["origin_x"].span.start, by_name["origin_x"].span.end) == (37, 38)
        assert (by_name["withDocAttribute"].span.start, by_name["withDocAttribute"].span.end) == (
            40,
            42,
        )
        assert (by_name["Geometry"].span.start, by_name["Geometry"].span.end) == (13, 73)
        assert (by_name["Nested"].span.start, by_name["Nested"].span.end) == (69, 71)

    def test_kinds_serve_kind_filters(self, has_lean: bool) -> None:
        _need_lean(has_lean)
        kinds = {s.name: s.kind.value for s in _outline().flat()}
        assert kinds["origin_x"] == "function"
        assert kinds["Point"] == "class"
        assert kinds["Shape"] == "type"
        assert kinds["Geometry"] == "module"
        assert kinds["circle"] == "field"

    def test_a_directory_lists_what_each_namespace_declares(
        self, has_lean: bool, tmp_path: Path
    ) -> None:
        _need_lean(has_lean)
        (tmp_path / "A.lean").write_text(SAMPLE.read_text())
        (o,) = astgrep.outline((str(tmp_path),))
        tree = _tree(o.symbols)
        assert (1, "structure", "Point") in tree
        assert (2, "abbrev", "Size") in tree
        assert (2, "field", "x") not in tree
        assert (2, "def", "go") not in tree

    def test_a_missing_name_from_error_recovery_is_not_listed(
        self, has_lean: bool, tmp_path: Path
    ) -> None:
        _need_lean(has_lean)
        path = tmp_path / "Job.lean"
        path.write_text(
            "structure Job (a : Type) where\n  task : Nat\n  [kind : Foo a]\n  /--\n"
            "  A caption. -/\n  caption : String\n"
        )
        assert all(s.name for s in _outline(path).flat())

    def test_a_let_in_a_field_type_keeps_the_fields_and_invents_none(
        self, has_lean: bool, tmp_path: Path
    ) -> None:
        _need_lean(has_lean)
        # From Lean's PackageFactories.lean: the grammar has `let` only as a
        # statement, so the structure's fields went into an `ERROR` and recovery
        # listed `LE`, `A`, `exact` and `x` instead. `a` of `le_refl a := ...` is
        # a binder of the default, not a field.
        path = tmp_path / "Args.lean"
        path.write_text(
            "structure S (A : Type u) where\n  ord : Ord A := by infer_instance\n"
            "  le : let x := ord; LE A := by exact x\n  x y : Nat\n"
            "  le_refl a := (by simpa using a)\n  z : Nat\n"
        )
        fields = [(s.name, s.name_line, s.span.start) for s in _outline(path).symbols[0].members]
        assert fields == [
            ("ord", 2, 2),
            ("le", 3, 3),
            ("x", 4, 4),
            ("y", 4, 4),
            ("le_refl", 5, 5),
            ("z", 6, 6),
        ]

    def test_a_declaration_that_fails_to_parse_spans_its_command(
        self, has_lean: bool, tmp_path: Path
    ) -> None:
        _need_lean(has_lean)
        # Lean's List/Range.lean: the grammar fails on this theorem, and with
        # trailing spaces after its type, recovery ended the declaration on line 2.
        text = (
            "@[simp, grind =]\ntheorem getElem?_zipIdx :\n"
            "    \u2200 {l : List \u03b1} {i j}, (zipIdx l i)[j]? = l[j]?.map fun a => (a, i + j)  \n"
            "  | [], _, _ => rfl\n  | _ :: _, _, 0 => by simp\n"
            "  | _ :: l, n, m + 1 => by\n    simp only [zipIdx_cons, getElem?_cons_succ]\n"
            "    exact getElem?_zipIdx.trans <| by rw [Nat.add_right_comm]; rfl\n\n"
            "theorem t : True := trivial\n"
        )
        path = tmp_path / "Range.lean"
        path.write_text(text)
        assert [(s.name, s.span.start, s.span.end) for s in _outline(path).flat()] == [
            ("getElem?_zipIdx", 1, 8),
            ("t", 10, 10),
        ]

    def test_words_in_a_string_are_not_a_declaration(self, has_lean: bool, tmp_path: Path) -> None:
        _need_lean(has_lean)
        # Lean's Deriving/BEq.lean: recovery read `inductive data` in the option's
        # description as an inductive type.
        text = (
            "register_builtin_option deriving.beq.threshold : Nat := {\n"
            "  defValue := 10\n"
            '  descr := "If the inductive data type has this many constructors, use a \\\n'
            '    different construction." }\n\n'
            "def f : Nat := 1\n"
        )
        path = tmp_path / "BEq.lean"
        path.write_text(text)
        assert [s.name for s in _outline(path).flat()] == ["f"]

    def test_crlf_before_a_string_gap_keeps_the_next_field(
        self, has_lean: bool, tmp_path: Path
    ) -> None:
        _need_lean(has_lean)
        # Reduced from Lean's PackageFactories.lean: with CRLF line ends the
        # scanner saw `\\` and `\r` where a string gap has `\\` and a newline, and
        # `lt` went into the field before it. A `\r` read as a space before the
        # newline would end the gap the same way.
        text = (
            "structure Args (A : Type u) where\n  ord : Ord A := by infer_instance\n"
            "  dec : DecidableLE A := by\n    first\n    | infer_instance\n"
            '    | fail "No decidable `LE`.\\\n            Set the field `dec`."\n  lt : Nat\n'
        )
        lf, crlf = tmp_path / "Lf.lean", tmp_path / "Crlf.lean"
        lf.write_text(text)
        crlf.write_bytes(text.replace("\n", "\r\n").encode())
        flat = [
            [(s.name, s.name_line, s.span.start, s.span.end) for s in _outline(p).flat()]
            for p in (lf, crlf)
        ]
        assert flat[0] == flat[1]
        assert flat[0][-1] == ("lt", 8, 8, 8)

    def test_a_stray_end_closes_nothing(self, has_lean: bool, tmp_path: Path) -> None:
        _need_lean(has_lean)
        path = tmp_path / "Stray.lean"
        path.write_text("namespace A\nend B\ndef x := 1\nend A\n")
        assert _tree(_outline(path).symbols) == [(0, "namespace", "A"), (1, "def", "x")]


class TestCommands:
    def test_show_by_full_lean_name(self, has_lean: bool) -> None:
        _need_lean(has_lean)
        result = runner.invoke(app, ["show", f"{SAMPLE}@Geometry.area.go"])
        assert result.exit_code == 0, result.output
        assert ":50-52" in result.output.splitlines()[0]

    def test_show_a_line_names_the_enclosing_declaration(self, has_lean: bool) -> None:
        _need_lean(has_lean)
        result = runner.invoke(app, ["show", f"{SAMPLE}:32"])
        assert result.exit_code == 0, result.output
        assert "def area" in result.output.splitlines()[0]

    def test_find_names_the_enclosing_declaration(self, has_lean: bool, has_rg: bool) -> None:
        _need_lean(has_lean)
        if not has_rg:
            pytest.skip("ripgrep not installed")
        result = runner.invoke(app, ["find", "-w", "isOdd", str(SAMPLE)])
        assert result.exit_code == 0, result.output
        assert "def isEven" in result.output
        assert "2 match(es)" in result.output

    def test_find_lang_lean_globs_lean_files(self) -> None:
        assert astgrep.extension_globs()["lean"] == ("*.lean",)

    def test_ast_matches_by_shape_after_a_command_that_does_not_parse(
        self, has_lean: bool, has_ast_grep: bool
    ) -> None:
        _need_lean(has_lean)
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        hits = astgrep.search("def $NAME : Nat := $V", (str(SAMPLE),), lang="lean")
        assert [(h.line, h.text) for h in hits] == [(42, "def withDocAttribute : Nat := 1")]

    def test_ast_hits_keep_their_columns_and_show_the_line_as_written(
        self, has_lean: bool, has_ast_grep: bool
    ) -> None:
        _need_lean(has_lean)
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        hits = astgrep.search("theorem $N : $T := $P", (str(SAMPLE.parent),), lang="lean")
        assert [(h.file, h.line, h.column, h.text) for h in hits] == [
            (str(SAMPLE), 38, 8, "public theorem origin_x : Point.origin.x = 0 := rfl")
        ]


class TestStaging:
    def test_a_failing_command_is_blanked_and_staged_on_its_own(self, has_lean: bool) -> None:
        _need_lean(has_lean)
        src = b"def a := 1\nstructure S where\n  [k : Foo]\ndef b := 2\n"
        main, *rest = staging.parts(src, lean.GRAMMAR.language)
        assert main.first_row == 0
        assert main.text == b"def a := 1\n" + b" " * 17 + b"\n" + b" " * 11 + b"\ndef b := 2\n"
        assert [(p.first_row, p.text) for p in rest] == [(1, b"structure S where\n  [k : Foo]\n")]

    def test_public_and_meta_are_blanked_in_place(self, has_lean: bool) -> None:
        _need_lean(has_lean)
        (main,) = staging.parts(b"public meta def a := 1\n", lean.GRAMMAR.language)
        assert main.text == b" " * 12 + b"def a := 1\n"


# Cut down from Mathlib's CategoryTheory/Pi/Basic.lean: `⥤` and `⊕` put the
# signature in error recovery (TASK-58).
_UNKNOWN_NOTATION = """def sum : (∀ i, C i) ⥤ (∀ j, D j) ⥤ ∀ s : I ⊕ J, Sum.elim C D s where
  obj X :=
    { obj := fun Y s =>
        match s with
        | .inl i => X i
        | .inr j => Y j
      map := fun {_} {_} f s =>
        | .inr j => f j }
        | .inr j => \N{MATHEMATICAL DOUBLE-STRUCK DIGIT ONE} (Y j) }
"""


@pytest.mark.parametrize("ending", [" \n", "\t\n", "\r\n"])
def test_whitespace_at_line_ends_does_not_change_the_outline(
    tmp_path: Path, has_lean: bool, ending: str
) -> None:
    _need_lean(has_lean)
    path = tmp_path / "A.lean"
    path.write_text(_UNKNOWN_NOTATION, encoding="utf-8")
    plain = _tree(_outline(path).symbols)
    lines = _UNKNOWN_NOTATION.splitlines()
    for n in range(len(lines)):
        edited = "".join(line + (ending if i == n else "\n") for i, line in enumerate(lines))
        path.write_bytes(edited.encode())
        assert _tree(_outline(path).symbols) == plain, f"line {n + 1}"
