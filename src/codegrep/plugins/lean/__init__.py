"""Lean 4 (`.lean`) through a vendored tree-sitter-lean4 grammar.

ast-grep ships no Lean grammar, so cg carries the generated parser of
tree-sitter-lean4 (`grammar/`, see its PROVENANCE.md) and builds it on first
use. ast-grep loads the library as a custom language, for `cg ast`, `run` and
`scan`. Outlines do not go through ast-grep: a Lean file is parsed one command
at a time (see `commands`), which ast-grep cannot do, so `reader` outlines it
with py-tree-sitter from the same library.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar, Final, override

from codegrep.models import Outline
from codegrep.plugins import CustomLanguage, LanguagePlugin, Outliner
from codegrep.plugins.grammar import VendoredGrammar
from codegrep.plugins.lean import reader

LANG: Final = "lean"
EXTENSIONS: Final = frozenset({".lean"})

GRAMMAR: Final = VendoredGrammar(LANG, Path(__file__).with_name("grammar"))


def unavailable_reason() -> str | None:
    """Why `.lean` cannot be parsed, or None when it can."""
    return GRAMMAR.unavailable_reason


def outline(path: str, *, members: bool = True) -> Outline:
    """Outline of one Lean file; `members=False` for a directory's top-level view."""
    return reader.outline(path, GRAMMAR.language, members=members)


class _Lean(LanguagePlugin):
    name: ClassVar[str] = LANG
    extensions: ClassVar[Mapping[str, str]] = MappingProxyType(dict.fromkeys(EXTENSIONS, LANG))

    @override
    def unavailable_reason(self) -> str | None:
        return unavailable_reason()

    @override
    def custom_language(self) -> CustomLanguage:
        # `$A` lexes as Lean's `$` operator and an identifier; `_A` is one identifier.
        return CustomLanguage(LANG, GRAMMAR.library, ("lean",), expando_char="_")

    @override
    def outliner(self) -> Outliner:
        return outline


PLUGIN: Final = _Lean()
