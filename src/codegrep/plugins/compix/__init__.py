"""compix (`.cx`) through ast-grep's custom-language loader.

ast-grep ships no compix grammar, so cg carries the generated parser of
tree-sitter-compix (`grammars/compix/`), compiles it into a shared library the
first time it is needed and has ast-grep load that library as a custom
language (see `codegrep.plugins.ast_grep_config`). After that `outline`, `run`
and `scan` treat `.cx` like any other language, with the outline rules in
`outline_rules.yml`.

Without a C compiler everything else keeps working and compix reports why it
cannot be read.
"""

from __future__ import annotations

import functools
import hashlib
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar, Final, override

from codegrep.cachefile import cached_file
from codegrep.plugins import CustomLanguage, LanguagePlugin

LANG: Final = "compix"
EXTENSIONS: Final = frozenset({".cx"})

_GRAMMAR: Final = Path(__file__).with_name("grammar")
OUTLINE_RULES: Final = Path(__file__).with_name("outline_rules.yml")
_SOURCES: Final = ("parser.c", "scanner.c")
_COMPILERS: Final = ("cc", "gcc", "clang")
_BUILD_TIMEOUT_S: Final = 300


class CompixUnavailableError(RuntimeError):
    """The compix grammar could not be built, so `.cx` files cannot be parsed."""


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


class _Compix(LanguagePlugin):
    name: ClassVar[str] = LANG
    extensions: ClassVar[Mapping[str, str]] = MappingProxyType(dict.fromkeys(EXTENSIONS, LANG))

    @override
    def unavailable_reason(self) -> str | None:
        return unavailable_reason()

    @override
    def custom_language(self) -> CustomLanguage:
        # `expandoChar: _` because `$A` is not valid compix; `_A` is an identifier.
        return CustomLanguage(LANG, _library(), ("cx",), expando_char="_")

    @override
    def outline_rules(self) -> tuple[Path, ...]:
        return (OUTLINE_RULES,)


PLUGIN: Final = _Compix()
