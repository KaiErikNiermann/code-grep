"""`cg show FILE@name` for definitions an outline leaves out (TASK-56)."""

from __future__ import annotations

from pathlib import Path

import pytest

from codegrep.show import Excerpt, TargetError, parse_target, resolve

pytestmark = pytest.mark.usefixtures("has_ast_grep")


def _show(tmp_path: Path, file: str, source: str, name: str) -> Excerpt:
    path = tmp_path / file
    path.write_text(source)
    return resolve(parse_target(f"{path}@{name}"))


_TS = """export function place(a: number) {
  function shifted(e: number) {
    const arrow = (x: number) => x;
    return arrow(e);
  }
  const table = { route() {}, key: function () {} };
  if (a) {
    function guarded() {}
  }
  return shifted(a);
}
"""


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("shifted", 2),
        ("arrow", 3),
        ("route", 6),
        ("key", 6),
        ("guarded", 8),
        ("place.shifted", 2),
        ("place.shifted.arrow", 3),
        ("shifted.arrow", 3),
    ],
)
def test_typescript_local_definitions(tmp_path: Path, name: str, line: int) -> None:
    excerpt = _show(tmp_path, "a.ts", _TS, name)
    assert excerpt.span.start == line
    assert excerpt.reason == f"definition of {name.rpartition('.')[2]}"


@pytest.mark.parametrize(
    ("file", "source", "line"),
    [
        ("a.py", "def outer():\n    def inner():\n        pass\n", 2),
        ("a.rs", "fn outer() {\n    fn inner() {}\n}\n", 2),
        ("b.rs", "fn outer() {\n    let inner = move |x| x;\n}\n", 2),
        ("a.go", "package a\nfunc Outer() {\n\tinner := func() {}\n\tinner()\n}\n", 3),
        ("a.c", "int outer(void) {\n  int inner(void) { return 1; }\n}\n", 2),
        ("a.cpp", "void outer() {\n  auto inner = []() {};\n}\n", 2),
        ("a.java", "class A { void outer() {\n  class inner {}\n} }\n", 2),
        ("a.cs", "class A { void Outer() {\n  void inner() {}\n} }\n", 2),
        ("a.kt", "fun outer() {\n  fun inner() {}\n}\n", 2),
        ("a.swift", "func outer() {\n  func inner() {}\n}\n", 2),
        ("a.scala", "object A {\n  def outer(): Unit = {\n    def inner(): Unit = {}\n  }\n}\n", 3),
        ("a.php", "<?php\nfunction outer() {\n  function inner() {}\n}\n", 3),
        ("a.rb", "def outer\n  def inner\n  end\nend\n", 2),
        ("a.lua", "local function outer()\n  local function inner() end\nend\n", 2),
        ("a.hs", "outer x = inner x\n  where\n    inner y = y\n", 3),
        ("a.ml", "let outer x =\n  let inner y = y in\n  inner x\n", 2),
        ("a.svelte", "<script>\nfunction outer() {\n  function inner() {}\n}\n</script>\n", 3),
    ],
)
def test_local_definition_per_language(tmp_path: Path, file: str, source: str, line: int) -> None:
    excerpt = _show(tmp_path, file, source, "inner")
    assert excerpt.span.start == line
    assert excerpt.reason == "definition of inner"


def test_two_locals_of_one_name_are_ambiguous_until_qualified(tmp_path: Path) -> None:
    source = "def a():\n    def go():\n        pass\ndef b():\n    def go():\n        pass\n"
    with pytest.raises(TargetError, match=r"ambiguous.*a\.go, b\.go"):
        _show(tmp_path, "a.py", source, "go")
    assert _show(tmp_path, "a.py", source, "b.go").span.start == 5


def test_a_listed_definition_wins_over_a_local_one(tmp_path: Path) -> None:
    source = "def a():\n    def go():\n        pass\ndef go():\n    pass\n"
    assert _show(tmp_path, "a.py", source, "go").span.start == 4


def test_a_name_declared_nowhere_is_still_not_found(tmp_path: Path) -> None:
    with pytest.raises(TargetError, match="not found"):
        _show(tmp_path, "a.ts", _TS, "nowhere")


@pytest.mark.parametrize(
    ("file", "source"),
    [
        ("a.ts", "export const f = (x: number) => x;\n"),
        ("a.js", "const f = async x => x;\n"),
        ("a.rs", "fn o() {\n    let f = |x| x;\n}\n"),
        ("a.cs", "class A { int f() => 1; }\n"),
    ],
)
def test_a_body_without_braces_is_a_definition(tmp_path: Path, file: str, source: str) -> None:
    assert _show(tmp_path, file, source, "f").reason == "definition of f"


@pytest.mark.parametrize(
    "source",
    ["declare function f(cb: () => void): void;\n", "export declare function f(): void;\n"],
)
def test_an_ambient_function_has_no_body(tmp_path: Path, source: str) -> None:
    assert _show(tmp_path, "a.d.ts", source, "f").reason == "declaration of f, no body"
