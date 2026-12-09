"""C++ function-pointer members, which the default rules take for methods or constructors."""

from __future__ import annotations

from pathlib import Path

import pytest

from codegrep import astgrep

pytestmark = pytest.mark.usefixtures("has_ast_grep")


def _members(tmp_path: Path, text: str) -> list[tuple[str, str]]:
    path = tmp_path / "a.cpp"
    path.write_text(text)
    (o,) = astgrep.outline((str(path),))
    (struct,) = (s for s in o.symbols if s.raw_kind == "struct")
    return [(m.raw_kind, m.name) for m in struct.members]


def test_a_pointer_to_member_after_a_typed_field_is_a_field(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # Seen in Firefox's nsGlobalWindowCommands.cpp: read as a constructor named
    # `(NS_STDCALL nsISelectionController::*scroll)`, then as a method.
    text = (
        "static constexpr struct BrowseCommand {\n  Command reverse, forward;\n"
        "  nsresult (NS_STDCALL nsISelectionController::*scroll)(bool);\n} cmds[] = {};\n"
    )
    assert _members(tmp_path, text) == [
        ("field", "reverse"),
        ("field", "forward"),
        ("field", "scroll"),
    ]


def test_a_struct_declared_in_a_variable_gets_the_member_fixes(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    text = "int x;\nstruct node {\n  int (*cb)(int);\n  void *make();\n} head, *tail;\n"
    assert _members(tmp_path, text) == [("field", "cb"), ("method", "make")]


def test_a_const_function_pointer_is_a_field(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # leveldb's env_windows.cc: `void (*const function)(void*);` was a method
    # named `(*const function)`.
    text = (
        "struct BackgroundWorkItem {\n  void (*const function)(void*);\n"
        "  void (* const volatile h)(int);\n  void* const arg;\n};\n"
    )
    assert _members(tmp_path, text) == [
        ("field", "function"),
        ("field", "h"),
        ("field", "arg"),
    ]


def test_a_function_pointer_with_a_qualifier_macro_is_a_field(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # protobuf's arena_cleanup.h: a method named `(*PROTOBUF_NONNULL destructor)`.
    text = (
        "struct CleanupNode {\n  void (*PROTOBUF_NONNULL destructor)(void* PROTOBUF_NONNULL);\n};\n"
    )
    assert _members(tmp_path, text) == [("field", "destructor")]
