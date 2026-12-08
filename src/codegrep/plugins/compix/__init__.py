"""compix (`.cx`) through ast-grep's custom-language loader.

ast-grep ships no compix grammar, so cg carries the generated parser of
tree-sitter-compix (`grammar/`), which `codegrep.plugins.grammar` compiles into
a shared library the first time it is needed, and has ast-grep load that
library as a custom language (see `codegrep.plugins.ast_grep_config`). After
that `outline`, `run` and `scan` treat `.cx` like any other language, with the
outline rules in `outline_rules.yml`.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar, Final, override

from codegrep.plugins import CustomLanguage, LanguagePlugin
from codegrep.plugins.grammar import VendoredGrammar

LANG: Final = "compix"
EXTENSIONS: Final = frozenset({".cx"})

GRAMMAR: Final = VendoredGrammar(LANG, Path(__file__).with_name("grammar"))
OUTLINE_RULES: Final = Path(__file__).with_name("outline_rules.yml")


def unavailable_reason() -> str | None:
    """Why `.cx` cannot be parsed, or None when it can."""
    return GRAMMAR.unavailable_reason


class _Compix(LanguagePlugin):
    name: ClassVar[str] = LANG
    extensions: ClassVar[Mapping[str, str]] = MappingProxyType(dict.fromkeys(EXTENSIONS, LANG))

    @override
    def unavailable_reason(self) -> str | None:
        return unavailable_reason()

    @override
    def custom_language(self) -> CustomLanguage:
        # `expandoChar: _` because `$A` is not valid compix; `_A` is an identifier.
        return CustomLanguage(LANG, GRAMMAR.library, ("cx",), expando_char="_")

    @override
    def outline_rules(self) -> tuple[Path, ...]:
        return (OUTLINE_RULES,)


PLUGIN: Final = _Compix()
