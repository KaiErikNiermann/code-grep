"""Members of types nested in types, filled in by `codegrep.nesting` (TASK-22)."""

from __future__ import annotations

from pathlib import Path

import pytest

from codegrep import astgrep, nesting
from codegrep.models import Symbol
from codegrep.show import parse_target, resolve

pytestmark = pytest.mark.usefixtures("has_ast_grep")


def _tree(symbols: tuple[Symbol, ...], depth: int = 0) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for s in symbols:
        out.append((depth, s.name))
        out += _tree(s.members, depth + 1)
    return out


def _outline(tmp_path: Path, name: str, text: str) -> list[tuple[int, str]]:
    path = tmp_path / name
    path.write_text(text)
    (o,) = astgrep.outline((str(path),))
    return _tree(o.symbols)


_INNER = [(0, "Outer"), (1, "run"), (1, "Inner"), (2, "go")]

CASES = {
    "nested.py": (
        "class Outer:\n    def run(self):\n        pass\n\n    class Inner:\n"
        "        def go(self):\n            pass\n",
        _INNER,
    ),
    "N.java": (
        "class Outer {\n    void run() {}\n    static class Inner {\n        void go() {}\n    }\n}\n",
        _INNER,
    ),
    "n.cs": ("class Outer {\n    void run() {}\n    class Inner {\n        void go() {}\n    }\n}\n", _INNER),
    "n.swift": (
        "class Outer {\n    func run() {}\n    class Inner {\n        func go() {}\n    }\n}\n",
        _INNER,
    ),
    "n.kt": ("class Outer {\n    fun run() {}\n    class Inner {\n        fun go() {}\n    }\n}\n", _INNER),
    "n.cpp": (
        "struct Outer {\n    void run();\n    struct Inner {\n        void go();\n    };\n};\n",
        _INNER,
    ),
    # harfbuzz's glyf.hh: after `public:` the inner struct was listed with no members.
    "access.cpp": (
        "class Outer {\n    void run();\n  public:\n    struct Inner {\n        void go();\n    };\n"
        "  signals:\n    void changed();\n};\n",
        [*_INNER, (1, "changed")],
    ),
    "n.rb": (
        "module M\n  class Outer\n    def run; end\n    class Inner\n      def go; end\n    end\n"
        "  end\nend\n",
        [(0, "M"), *((d + 1, n) for d, n in _INNER)],
    ),
    "n.ts": (
        "namespace NS {\n  export class C {\n    m() {}\n  }\n  export function f() {}\n}\n",
        [(0, "NS"), (1, "C"), (2, "m"), (1, "f")],
    ),
}  # fmt: skip


class TestOutline:
    @pytest.mark.parametrize("name", sorted(CASES))
    def test_a_nested_type_lists_its_own_members(
        self, tmp_path: Path, name: str, has_ast_grep: bool
    ) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        text, tree = CASES[name]
        assert _outline(tmp_path, name, text) == tree

    def test_three_levels_deep(self, tmp_path: Path, has_ast_grep: bool) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        text = "class A {\n  class B {\n    class C {\n      void d() {}\n    }\n  }\n}\n"
        assert _outline(tmp_path, "A.java", text) == [(0, "A"), (1, "B"), (2, "C"), (3, "d")]

    def test_show_takes_the_full_path_to_a_nested_method(
        self, tmp_path: Path, has_ast_grep: bool
    ) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        path = tmp_path / "nested.py"
        path.write_text(CASES["nested.py"][0])
        exc = resolve(parse_target(f"{path}@Outer.Inner.go"))
        assert exc.span.start == 6

    def test_a_directory_outline_is_not_expanded(self, tmp_path: Path, has_ast_grep: bool) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        (tmp_path / "nested.py").write_text(CASES["nested.py"][0])
        (o,) = astgrep.outline((str(tmp_path),))
        assert all(not s.members for s in o.symbols)


class TestBodies:
    def _body(self, text: str, style: nesting.Style) -> str | None:
        found = nesting.body_of(text, text.index("A") + 1, len(text), style)
        return None if found is None else text[found[0] : found[1]]

    def test_brace_body(self) -> None:
        assert self._body("class A extends B<C> { int x; }", "braces") == " int x; "

    def test_a_brace_in_a_header_type_is_not_the_body(self) -> None:
        assert self._body("class A<T extends {a: 1}> { m() {} }", "braces") is None

    def test_an_unbalanced_brace_in_a_string_gives_up(self) -> None:
        assert self._body('class A { s = "{"; }', "braces") is None

    def test_a_forward_declaration_has_no_body(self) -> None:
        assert self._body("struct A; int f() { }", "braces") is None

    def test_python_body_after_a_multi_line_header(self) -> None:
        assert self._body("class A(\n    B,\n):  # note\n    x = 1\n", "indent") == "    x = 1\n"

    def test_a_python_one_line_body_is_left_alone(self) -> None:
        assert self._body("class A: pass\n", "indent") is None

    def test_ruby_body(self) -> None:
        assert self._body("class A\n  def b; end\nend", "end") == "  def b; end\n"


@pytest.mark.parametrize(
    ("body", "hinted"),
    [
        ("\n    @Keep public static final class B {}\n", True),
        ("\n    data class B(val x: Int)\n", True),
        ("\n    export namespace B {}\n", True),
        ("\n    x = Foo.class;\n", False),
        ("\n    void m() { // the class name\n", False),
    ],
)
def test_nested_hint(body: str, hinted: bool) -> None:
    assert nesting.declares_a_type(body) is hinted


def test_an_enum_nested_in_an_annotation_type_keeps_its_members(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From GeckoView's GeckoSessionTestRule.java: the enum's fields were lost
    # when the annotation type around it was put in place of what it covers.
    text = (
        "class Rule {\n  public @interface Setting {\n    enum Key {\n      A, B;\n"
        "      private final int mKey;\n      Key() { mKey = 1; }\n    }\n"
        "    @interface List {\n      Setting[] value();\n    }\n  }\n}\n"
    )
    tree = _outline(tmp_path, "Rule.java", text)
    assert (3, "mKey") in tree
    assert (2, "Key") in tree
