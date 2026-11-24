"""Conventions that make a whole class of known issue fail here instead of in use.

Most of the 52 issues in known-issues.md were one of two kinds:

- a language `cg` maps but reads as an empty, successful outline (issues 6, 28,
  30, 46, 47 and others): every mapped language must outline a minimal snippet;
- a tool output that reads as "no diagnostics" (issues 3, 13, 15, 31, 50): every
  parser must find its sample by name and by auto-detection, with CRLF line ends
  and with colour codes.

A language or parser added without a case here fails `test_every_*_has_a_case`.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from codegrep import astgrep, compix
from codegrep.diagnostics import PARSERS, parse_all

# --- languages -----------------------------------------------------------------

# (extension, a minimal snippet, the name its outline must list), per language.
SNIPPETS: dict[str, tuple[str, str, str]] = {
    "python": (".py", "def greet():\n    pass\n", "greet"),
    "rust": (".rs", "fn greet() {}\n", "greet"),
    "typescript": (".ts", "function greet(): void {}\n", "greet"),
    "tsx": (".tsx", "function greet() { return <div/>; }\n", "greet"),
    "javascript": (".js", "function greet() {}\n", "greet"),
    "go": (".go", "package main\n\nfunc greet() {}\n", "greet"),
    "c": (".c", "void greet(void) {}\n", "greet"),
    "cpp": (".cpp", "void greet() {}\n", "greet"),
    "haskell": (".hs", "greet :: Int\ngreet = 1\n", "greet"),
    "java": (".java", "class Greeter {\n  void greet() {}\n}\n", "greet"),
    "ruby": (".rb", "def greet\nend\n", "greet"),
    "ocaml": (".ml", "let greet () = ()\n", "greet"),
    "lua": (".lua", "function greet()\nend\n", "greet"),
    "elixir": (".ex", "defmodule Greeter do\n  def greet, do: :ok\nend\n", "greet"),
    "kotlin": (".kt", "fun greet() {}\n", "greet"),
    "scala": (".scala", "object Greeter {\n  def greet(): Unit = ()\n}\n", "greet"),
    "swift": (".swift", "func greet() {}\n", "greet"),
    "php": (".php", "<?php\nfunction greet() {}\n", "greet"),
    "csharp": (".cs", "class Greeter {\n  void Greet() {}\n}\n", "Greet"),
    "css": (".css", ".greet { color: red; }\n", ".greet"),
    "bash": (".sh", "greet() {\n  :\n}\n", "greet"),
    "compix": (".cx", "fn greet() {}\n", "greet"),
    "gdscript": (".gd", "func greet():\n\tpass\n", "greet"),
    "svelte": (".svelte", '<script lang="ts">\nfunction greet() {}\n</script>\n', "greet"),
}

# Data and markup: mapped so `--lang` and `cg find --lang` know them, outlined to
# nothing by design.
NO_OUTLINE: frozenset[str] = frozenset({"html", "json", "yaml"})

# Mapped, but ast-grep's outline has no rules for them: TASK-1 on the board.
NO_OUTLINE_YET: frozenset[str] = frozenset({"elixir", "haskell", "lua", "scala"})

MAPPED: frozenset[str] = frozenset(astgrep.extension_globs())


def test_every_mapped_language_has_a_case() -> None:
    assert set(SNIPPETS) | NO_OUTLINE == MAPPED


@pytest.mark.parametrize(
    "lang",
    [
        pytest.param(
            lang,
            marks=pytest.mark.xfail(
                lang in NO_OUTLINE_YET, reason="TASK-1: no outline rules", strict=True
            ),
        )
        for lang in sorted(SNIPPETS)
    ],
)
def test_every_mapped_language_outlines_a_function(
    lang: str, tmp_path: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    if lang == compix.LANG and (why := compix.unavailable_reason()) is not None:
        pytest.skip(why)
    ext, code, name = SNIPPETS[lang]
    path = tmp_path / f"greet{ext}"
    path.write_text(code)
    assert astgrep.language_for(path) == lang
    outline = astgrep.outline_of(str(path))
    assert outline is not None
    assert name in [s.name for s in outline.flat()]


# --- diagnostics ---------------------------------------------------------------

# A line or two of each tool's output, and the (file, line) it must yield.
SAMPLES: dict[str, tuple[str, tuple[str, int | None]]] = {
    "cargo": ("error[E0308]: mismatched types\n  --> src/main.rs:5:9\n", ("src/main.rs", 5)),
    "tsc": ("src/app.ts(12,5): error TS2322: Type 'string' is not assignable.\n", ("src/app.ts", 12)),
    "pyright": ('  /x/a.py:12:5 - error: Cannot access attribute "foo"\n', ("/x/a.py", 12)),
    "ruff": ("src/a.py:3:1: F401 `os` imported but unused\n", ("src/a.py", 3)),
    "cc": ("main.c:10:3: error: expected ';' before '}' token\n", ("main.c", 10)),
    "ocaml": ('File "src/a.ml", line 120, characters 4-9:\nError: Unbound value foo\n', ("src/a.ml", 120)),
    "pytest": ("FAILED tests/test_x.py::test_y - AssertionError: assert 1 == 2\n", ("tests/test_x.py", None)),
    "eslint": ("src/a.ts\n  12:5  error  Unexpected any  no-explicit-any\n", ("src/a.ts", 12)),
    "xenon": ('ERROR:xenon:block "src/x.py:7 f" has a rank of C\n', ("src/x.py", 7)),
}  # fmt: skip


def test_every_parser_has_a_case() -> None:
    assert set(SAMPLES) == set(PARSERS)


def _crlf(text: str) -> str:
    return text.replace("\n", "\r\n")


def _coloured(text: str) -> str:
    return "".join(f"\x1b[1;31m{line}\x1b[0m\n" for line in text.splitlines())


@pytest.mark.parametrize("tool", sorted(SAMPLES))
@pytest.mark.parametrize("variant", [str, _crlf, _coloured], ids=["lf", "crlf", "colour"])
def test_every_parser_finds_its_sample(tool: str, variant: Callable[[str], str]) -> None:
    text, (file, line) = SAMPLES[tool]
    log = variant(text)
    named = parse_all(log, tool=tool)
    detected = [d for d in parse_all(log) if d.tool == tool]
    for found in (named, detected):
        assert [(d.file, d.line) for d in found][:1] == [(file, line)]
