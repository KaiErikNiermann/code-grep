"""Definition kinds ast-grep's default outline rules leave out."""

from __future__ import annotations

from pathlib import Path

import pytest

from codegrep import astgrep

pytestmark = pytest.mark.usefixtures("has_ast_grep")


@pytest.mark.parametrize(
    ("file", "source", "names"),
    [
        (
            "a.ts",
            "export abstract class A {\n  abstract m(): void;\n  p = 1;\n}\n"
            "declare function d(): void;\ndeclare const k: number;\nfunction* g() {}\n",
            ["A", "m", "p", "d", "k", "g"],
        ),
        ("a.js", "export function* g() {}\n", ["g"]),
        (
            "a.go",
            "package a\ntype (\n\tT struct{}\n\tI interface{}\n\tA = int\n)\n"
            "var (\n\ta, b = 1, 2\n)\nvar x, y int\nfunc f() {\n\tvar in, out int\n}\n",
            ["T", "I", "A", "a", "b", "x", "y", "f"],
        ),
        (
            "a.rs",
            "union U { a: u8 }\nmacro_rules! m { () => {} }\n"
            'extern "C" {\n    fn ffi();\n}\nimpl U {\n    type A = u8;\n    const B: u8 = 0;\n}\n',
            ["U", "m", "ffi", "U", "A", "B"],
        ),
        (
            "a.cs",
            "class C {\n  event EventHandler Ev;\n"
            "  public static C operator +(C a, C b) => a;\n  ~C() {}\n}\n",
            ["C", "Ev", "operator +", "~C"],
        ),
        ("a.kt", "typealias T = Int\nval top = 1\n", ["T", "top"]),
        ("a.swift", "typealias T = Int\nlet top = 1\n", ["T", "top"]),
        ("a.scala", "object O {\n  type T = Int\n}\n", ["O", "T"]),
        ("a.php", "<?php\nconst A = 1;\n", ["A"]),
        ("a.rb", "def obj.sing; end\n", ["sing"]),
    ],
)
def test_outline_lists(tmp_path: Path, file: str, source: str, names: list[str]) -> None:
    path = tmp_path / file
    path.write_text(source)
    (outline,) = astgrep.outline((str(path),))
    assert [s.name for s in outline.flat()] == names


def test_a_directory_outline_adds_only_exported_go_names(tmp_path: Path) -> None:
    (tmp_path / "a.go").write_text("package a\nvar (\n\ta, b = 1, 2\n\tC, D = 3, 4\n)\n")
    (outline,) = astgrep.outline((str(tmp_path),))
    # `a` is listed by ast-grep's own rules, which count it as exported.
    assert [s.name for s in outline.flat()] == ["a", "C", "D"]
