"""Every name of a field declaration that declares several (`int x, y;`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from codegrep import astgrep

pytestmark = pytest.mark.usefixtures("has_ast_grep")


def _members(tmp_path: Path, name: str, text: str) -> list[tuple[int, int, str]]:
    path = tmp_path / name
    path.write_text(text)
    (o,) = astgrep.outline((str(path),))
    return [(m.name_line, m.name_column, m.name) for s in o.symbols for m in s.members]


CASES = {
    "A.java": (
        'class A {\n    int x, y = f(1, 2), z;\n    String s = "a, b", t;\n}\n',
        [(2, 9, "x"), (2, 12, "y"), (2, 25, "z"), (3, 12, "s"), (3, 24, "t")],
    ),
    "I.java": (
        "interface I {\n    int A = 1, B = 2;\n}\n",
        [(2, 9, "A"), (2, 16, "B")],
    ),
    "a.cs": ("class A {\n    int x, y;\n}\n", [(2, 9, "x"), (2, 12, "y")]),
    "s.c": (
        "struct S {\n  int a, /* x, y */ b;\n  char *p, *q, n[4], m[5];\n};\n",
        [(2, 7, "a"), (2, 21, "b"), (3, 9, "p"), (3, 13, "q"), (3, 16, "n"), (3, 22, "m")],
    ),
    "s.cpp": (
        "struct S {\n  std::map<int, int> a, b;\n  Command reverse, forward;\n};\n",
        [(2, 22, "a"), (2, 25, "b"), (3, 11, "reverse"), (3, 20, "forward")],
    ),
    "s.go": (
        'package p\n\ntype S struct {\n\tx, y int\n\tName string `json:"name,omitempty"`\n}\n',
        [(4, 2, "x"), (4, 5, "y"), (5, 2, "Name")],
    ),
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_declared_name_is_listed_at_its_position(
    tmp_path: Path, name: str, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    text, members = CASES[name]
    assert _members(tmp_path, name, text) == members


def test_swift_protocol_properties_are_listed(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    text = "protocol P {\n    func a()\n    var b: Int { get }\n}\n"
    assert _members(tmp_path, "p.swift", text) == [(2, 10, "a"), (3, 9, "b")]


@pytest.mark.parametrize("head", ["\N{BYTE ORDER MARK}", "// Café — ñ\n"])
def test_nested_declarators_after_non_ascii_text(
    tmp_path: Path, head: str, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From a Unity script with a BOM: the nested type is re-read with the text
    # around it blanked, and a character blanked to one space moved the offsets
    # the later names are read at, so `far` came out as `fa` and `z` went.
    path = tmp_path / "C.cs"
    path.write_text(
        f"{head}class C\n{{\n\tpublic struct D\n\t{{\n\t\tpublic float x, y, z;\n\t\tpublic float near, far;\n\t}}\n}}\n"
    )
    (o,) = astgrep.outline((str(path),))
    (d,) = o.symbols[0].members
    assert [m.name for m in d.members] == ["x", "y", "z", "near", "far"]
