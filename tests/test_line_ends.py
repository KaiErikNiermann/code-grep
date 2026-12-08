"""A file outlines the same whatever its line ends, and no span runs past its end."""

from __future__ import annotations

from pathlib import Path

import pytest

from codegrep import astgrep, search
from codegrep.lines import read_lines

pytestmark = pytest.mark.usefixtures("has_ast_grep")


def _outline(path: Path) -> list[tuple[str, str, int, int, int, int]]:
    (o,) = astgrep.outline((str(path),))
    return [
        (s.name, s.raw_kind, s.name_line, s.name_column, s.span.start, s.span.end) for s in o.flat()
    ]


def _both(
    tmp_path: Path, name: str, text: str
) -> tuple[list[tuple[str, str, int, int, int, int]], ...]:
    lf, crlf = tmp_path / "lf", tmp_path / "crlf"
    lf.mkdir()
    crlf.mkdir()
    (lf / name).write_bytes(text.encode())
    (crlf / name).write_bytes(text.replace("\n", "\r\n").encode())
    return _outline(lf / name), _outline(crlf / name)


# Each lost or changed symbols when its lines ended in CRLF.
CASES = {
    # tree-sitter-haskell ends a string at a CRLF string gap: everything after went.
    "gap.hs": 'f = "a \\\n  \\b"\n\ng :: Int\ng = 1\n',
    # From GTK and audaspace: a region macro on a line ending in `\r` was not
    # replaced, so the declarations after it parsed as something else.
    "bindings.h": "G_BEGIN_DECLS\n  GtkBindingSet    *binding_set;\n",
    # The keyword after a declaration's start was read at the CRLF offsets: `const`
    # came out as `variable`.
    "consts.ts": "const a = 1;\nlet b = 2;\nexport const c = () => 3;\n",
    "triangle.cpp": "AUD_NAMESPACE_BEGIN\nfloat Triangle::getFrequency() const\n",
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_crlf_outlines_as_lf(tmp_path: Path, name: str, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    lf, crlf = _both(tmp_path, name, CASES[name])
    assert lf
    assert crlf == lf


def test_haskell_crlf_string_gap_keeps_later_bindings(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    _, crlf = _both(tmp_path, "gap.hs", CASES["gap.hs"])
    assert [(n, line) for n, _, line, *_ in crlf] == [("f", 1), ("g", 4)]


def test_scala_indented_body_ends_on_its_last_line(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    path = tmp_path / "s.scala"
    path.write_text("object Indented:\n  def body(): Int = 1\n  val x = 2\n")
    (o,) = astgrep.outline((str(path),))
    assert [(s.name, s.span.start, s.span.end) for s in o.symbols] == [("Indented", 1, 3)]


def test_shell_function_run_to_the_end_ends_in_the_file(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # tree-sitter-bash reads `((cmd) || (cmd))` as arithmetic and runs `f` to the
    # end of the file, column 0 of line 8 in a 7-line file: its span ended at 8.
    path = tmp_path / "h.sh"
    path.write_text(
        'f () {\n    ((dune build "$@" > .#o 2>&1) || (echo e)) &\n}\n\ng () {\n    x\n}\n'
    )
    (o,) = astgrep.outline((str(path),))
    assert [(s.name, s.span.start, s.span.end) for s in o.symbols] == [("f", 1, 7), ("g", 5, 7)]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("b.c", "int foo(void) { return 1; }\n"),
        ("b.py", "def foo():\n    pass\n"),
        ("b.ml", "let foo = 1\n"),
    ],
)
def test_bom_is_no_column(tmp_path: Path, name: str, text: str, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # Editors and language servers drop a BOM; ast-grep and tree-sitter count it,
    # so the outline put `foo` one column past where `cg find` (ripgrep) did.
    path = tmp_path / name
    path.write_bytes(b"\xef\xbb\xbf" + text.encode())
    (o,) = astgrep.outline((str(path),))
    assert [(s.name, s.name_line, s.name_column) for s in o.symbols] == [
        ("foo", 1, text.index("foo") + 1)
    ]
    (hit,) = search.find("foo", (str(path),), search.SearchOptions(), annotated=False)
    assert hit.column == text.index("foo") + 1
    assert read_lines(path)[0] == text.split("\n")[0]


def test_bom_is_no_column_in_ast_hits(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    path = tmp_path / "b.c"
    path.write_bytes(b"\xef\xbb\xbfint foo(void) { return 1; }\n")
    (hit,) = astgrep.search("foo", (str(path),), lang="c")
    assert (hit.line, hit.column, hit.text) == (1, 5, "int foo(void) { return 1; }")
