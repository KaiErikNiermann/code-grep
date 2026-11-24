"""compix (`.cx`) through ast-grep's custom-language loader.

ast-grep ships no compix grammar, so cg carries the generated parser of
tree-sitter-compix (`grammars/compix/`), compiles it into a shared library the
first time it is needed and tells ast-grep to load that library through an
`sgconfig.yml` `customLanguages` entry. After that `outline`, `run` and `scan`
treat `.cx` like any other language, with the outline rules in
`outline_rules_compix.yml`.

ast-grep refuses native libraries unless asked (`--custom-languages allow`), so
that flag is passed only when the library built from this package's own sources
is available. Without a C compiler everything else keeps working and compix
reports why it cannot be read.
"""

from __future__ import annotations

import functools
import hashlib
import shutil
import subprocess
from pathlib import Path
from typing import Final, NamedTuple

from codegrep.cachefile import cached_file, cached_text

LANG: Final = "compix"
EXTENSIONS: Final = frozenset({".cx"})

_GRAMMAR: Final = Path(__file__).with_name("grammars") / "compix"
_BASE_CONFIG: Final = Path(__file__).with_name("sgconfig.yml")
OUTLINE_RULES: Final = Path(__file__).with_name("outline_rules_compix.yml")
_SOURCES: Final = ("parser.c", "scanner.c")
_COMPILERS: Final = ("cc", "gcc", "clang")
_BUILD_TIMEOUT_S: Final = 300


class CompixUnavailableError(RuntimeError):
    """The compix grammar could not be built, so `.cx` files cannot be parsed."""


class AstGrepConfig(NamedTuple):
    """The `--config` file and any extra flags for every ast-grep call."""

    path: Path
    flags: tuple[str, ...]


def is_compix(path: str, lang: str | None = None) -> bool:
    """Whether `path` is compix: named `--lang compix`, or a `.cx` file with no `--lang`."""
    if lang is not None:
        return lang == LANG
    return Path(path).suffix.lower() in EXTENSIONS


def _source_digest() -> str:
    digest = hashlib.sha256()
    for path in sorted(_GRAMMAR.rglob("*")):
        if path.is_file() and path.suffix in {".c", ".h"}:
            digest.update(path.relative_to(_GRAMMAR).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def _compile(output: Path) -> None:
    compiler = next((c for c in map(shutil.which, _COMPILERS) if c), None)
    if compiler is None:
        raise CompixUnavailableError(
            "compix needs a C compiler (cc, gcc or clang) to build its grammar for ast-grep; "
            "none is on PATH"
        )
    command = [
        compiler, "-shared", "-fPIC", "-O2", "-std=c11", f"-I{_GRAMMAR}",
        *(str(_GRAMMAR / name) for name in _SOURCES), "-o", str(output),
    ]  # fmt: skip
    proc = subprocess.run(  # noqa: S603 -- argv list, no shell; the compiler comes from shutil.which
        command, capture_output=True, text=True, timeout=_BUILD_TIMEOUT_S, check=False
    )
    if proc.returncode != 0:
        raise CompixUnavailableError(f"building the compix grammar failed: {proc.stderr.strip()}")


@functools.cache
def _library() -> Path:
    """The compiled grammar, built into the cache on first use."""
    return cached_file("compix", ".so", _source_digest(), _compile)


@functools.cache
def unavailable_reason() -> str | None:
    """Why `.cx` cannot be parsed, or None when it can."""
    try:
        _library()
    except (CompixUnavailableError, OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    return None


def config() -> AstGrepConfig:
    """The ast-grep config: the base one, plus compix when its library is available."""
    if unavailable_reason() is not None:
        return AstGrepConfig(_BASE_CONFIG, ())
    # `expandoChar: _` because `$A` is not valid compix; `_A` is an identifier.
    text = (
        f"{_BASE_CONFIG.read_text()}"
        "customLanguages:\n"
        f"  {LANG}:\n"
        f"    libraryPath: {_library()}\n"
        "    extensions: [cx]\n"
        "    expandoChar: _\n"
    )
    return AstGrepConfig(cached_text("sgconfig", ".yml", text), ("--custom-languages", "allow"))


def outline_rules() -> tuple[Path, ...]:
    """Outline rules for compix; naming an unloaded language makes ast-grep reject the file."""
    return () if unavailable_reason() is not None else (OUTLINE_RULES,)
