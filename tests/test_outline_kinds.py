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


@pytest.mark.parametrize(
    ("file", "source", "names"),
    [
        (
            "a.lua",
            "X = 1\nlocal a, b = 1, 2\nlocal c, d\nX = 2\nM.y = 1\nlocal _, e = f()\n"
            "function g() h = 1 end\nif a then i = 1 end\n",
            ["X", "a", "b", "c", "d", "e", "g"],
        ),
        (
            "a.kt",
            "val x = object : T() {\n    fun f() {}\n}\nval (p, q) = pair\n",
            ["x", "f", "p", "q"],
        ),
        (
            "a.swift",
            "let x: Int = {\n    func f() {}\n    return 1\n}()\nlet y = 1, z = 2\n",
            ["x", "f", "y", "z"],
        ),
        ("a.ts", "const a = 1;\nfunction b() {}\nexport { a, b as c };\n", ["a", "b"]),
        ("b.ts", 'import { a } from "./a";\nexport { a };\n', ["exports"]),
        ("c.ts", 'export * from "./d";\n', ['"./d"']),
    ],
)
def test_outline_lists_every_top_level_name(
    tmp_path: Path, file: str, source: str, names: list[str]
) -> None:
    path = tmp_path / file
    for ending in ("\n", "\r\n"):
        path.write_bytes(source.replace("\n", ending).encode())
        (outline,) = astgrep.outline((str(path),))
        assert [s.name for s in outline.flat()] == names, repr(ending)


@pytest.mark.parametrize(
    ("file", "source", "names"),
    [
        ("a.lua", "X = 1\nlocal a = 2\n", ["X"]),
        ("a.kt", "private val a = 1\nval b = 2\n", ["b"]),
        ("a.ts", "const a = 1;\nexport { a };\n", ["exports"]),
    ],
)
def test_a_directory_outline_lists_exported_names(
    tmp_path: Path, file: str, source: str, names: list[str]
) -> None:
    (tmp_path / file).write_text(source)
    (outline,) = astgrep.outline((str(tmp_path),))
    assert [s.name for s in outline.flat()] == names


def test_a_go_name_spans_its_own_line_and_a_lua_local_may_repeat(tmp_path: Path) -> None:
    go = tmp_path / "a.go"
    go.write_text("package a\nvar (\n\ta,\n\tb,\n\tc int\n)\n")
    lua = tmp_path / "a.lua"
    lua.write_text("local x = 1\nlocal x = 2\nY = 1\nY = 2\n")
    by_file = {o.file: o.flat() for o in astgrep.outline((str(go), str(lua)))}
    assert [(s.span.start, s.span.end) for s in by_file[str(go)][1:]] == [(4, 4), (5, 5)]
    assert [(s.name, s.name_line) for s in by_file[str(lua)]] == [("x", 1), ("x", 2), ("Y", 3)]
