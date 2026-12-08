"""Language plugins: languages cg reads beyond what ast-grep ships with.

A plugin owns some file extensions and tells the core how to read them, in one
or more of these ways:

- `custom_language`: a tree-sitter grammar ast-grep loads through an
  `sgconfig.yml` `customLanguages` entry (compix);
- `language_globs`: extensions ast-grep should read as one of its own languages
  (redscript files as Swift);
- `rewrite`: source text rewritten, line for line, into something that grammar
  parses better before it is outlined (redscript into Swift);
- `outline_rules`: extra `--outline-rules` files;
- `outliner`: an outline function of the plugin's own, for a language whose
  files it reads itself (with py-tree-sitter, say) rather than through
  ast-grep's outline (Lean);
- `search_parts`: the pieces of a file `cg ast` should give ast-grep in place
  of the file, for a language whose files ast-grep misparses when it reads them
  whole (Lean).

The core (`astgrep`, `search`, `render`) asks this module, never a plugin by
name. Built-in plugins are listed in `_BUILTIN`; other packages add theirs
through the `codegrep.plugins` entry-point group, each entry point naming a
`LanguagePlugin` instance. Any plugin can be turned off by name (see
`codegrep.config`), and its extensions then mean nothing to cg, as for any
unknown extension.
"""

from __future__ import annotations

import functools
import importlib
import json
import logging
from collections.abc import Callable, Iterator, Mapping
from importlib.metadata import entry_points
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar, Final, NamedTuple, Protocol

from codegrep import config
from codegrep.cachefile import cached_text
from codegrep.jsonio import JsonObject, JsonValue
from codegrep.models import Outline

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP: Final = "codegrep.plugins"

# Modules holding a module-level `PLUGIN`, imported in this order.
_BUILTIN: Final = ("codegrep.plugins.compix", "codegrep.plugins.lean", "codegrep.plugins.redscript")


class CustomLanguage(NamedTuple):
    """A tree-sitter grammar for ast-grep's `customLanguages` config."""

    name: str
    library: Path
    extensions: tuple[str, ...]
    # The metavariable prefix, when `$` is not valid in the language.
    expando_char: str | None = None


class Outliner(Protocol):
    def __call__(self, path: str, *, members: bool = True) -> Outline: ...


class OwnReader(NamedTuple):
    """A language cg outlines itself, with py-tree-sitter, instead of through ast-grep."""

    lang: str
    extensions: frozenset[str]
    outline: Outliner

    def is_mine(self, path: str, lang: str | None) -> bool:
        """Named with this reader's `--lang`, or, with no `--lang`, one of its extensions."""
        return (
            lang == self.lang if lang is not None else Path(path).suffix.lower() in self.extensions
        )


class SearchPart(NamedTuple):
    """Text ast-grep searches in place of part of a file.

    Its first line is the file's row `first_row` (0-indexed), and every line keeps
    its columns, so a match maps back by adding `first_row` to its row.
    """

    text: bytes
    first_row: int


class SourceRewrite(NamedTuple):
    """How to re-read a file a plugin rewrites."""

    # The `--lang` the rewritten text is parsed as.
    lang: str
    text: str
    # List every top-level name, as `--items structure` does, not only exports.
    all_top_level: bool = False
    # Read each symbol's signature from the real file, not the rewritten text.
    signatures_from_source: bool = False


class LanguagePlugin:
    """One language, or a family read the same way. Override what applies."""

    #: The name it is enabled and disabled by.
    name: ClassVar[str] = ""
    #: File extension (lower case, with the dot) to the language cg reports.
    extensions: ClassVar[Mapping[str, str]] = MappingProxyType({})
    #: ast-grep language to the extra globs it should read as that language.
    language_globs: ClassVar[Mapping[str, tuple[str, ...]]] = MappingProxyType({})

    def unavailable_reason(self) -> str | None:
        """Why the plugin cannot read its files on this machine, or None."""
        return None

    def custom_language(self) -> CustomLanguage | None:
        """The grammar to load into ast-grep; only asked when available."""
        return None

    def outline_rules(self) -> tuple[Path, ...]:
        """Extra outline rule files; only asked when available."""
        return ()

    def outliner(self) -> Outliner | None:
        """The plugin's own outline function for its files; only asked when available."""
        return None

    def search_parts(self, source: bytes) -> tuple[SearchPart, ...] | None:
        """What `cg ast` searches instead of `source`, or None to search the file itself;
        only asked when available."""
        del source
        return None

    def rewrite(self, path: str, ast_grep_language: str, source: str) -> SourceRewrite | None:
        """The text to outline `path` from, when ast-grep's own parse misleads."""
        del path, ast_grep_language, source
        return None


# Reads a file's text, or gives None when it cannot be read.
type SourceReader = Callable[[str], str | None]


class AstGrepConfig(NamedTuple):
    """The `--config` file and any extra flags for every ast-grep call."""

    path: Path
    flags: tuple[str, ...]


def _load(module: str) -> LanguagePlugin:
    plugin = importlib.import_module(module).PLUGIN
    if not isinstance(plugin, LanguagePlugin):
        raise TypeError(f"{module}.PLUGIN is not a LanguagePlugin")
    return plugin


def _external() -> Iterator[LanguagePlugin]:
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        plugin = ep.load()
        if not isinstance(plugin, LanguagePlugin):
            raise TypeError(f"entry point {ep.name} ({ep.value}) is not a LanguagePlugin")
        yield plugin


@functools.cache
def enabled() -> tuple[LanguagePlugin, ...]:
    """Every plugin not disabled, built-ins first; a name seen twice is an error."""
    disabled = config.load().disabled_plugins
    found: dict[str, LanguagePlugin] = {}
    for plugin in (*map(_load, _BUILTIN), *_external()):
        if plugin.name in found:
            raise ValueError(f"two language plugins are named {plugin.name!r}")
        found[plugin.name] = plugin
    if unknown := disabled - found.keys():
        log.warning("disabled plugins that do not exist: %s", ", ".join(sorted(unknown)))
    return tuple(p for name, p in found.items() if name not in disabled)


def _available() -> Iterator[LanguagePlugin]:
    return (p for p in enabled() if p.unavailable_reason() is None)


def extensions() -> dict[str, str]:
    """File extension to language, for every enabled plugin."""
    return {ext: lang for p in enabled() for ext, lang in p.extensions.items()}


def owner(lang: str) -> LanguagePlugin | None:
    """The enabled plugin that reports `lang`, if one does."""
    return next((p for p in enabled() if lang in p.extensions.values()), None)


def unavailable_reason(lang: str | None) -> str | None:
    """Why `lang` cannot be read, when a plugin owns it and cannot read it here."""
    plugin = owner(lang) if lang is not None else None
    return plugin.unavailable_reason() if plugin is not None else None


def outline_rules() -> tuple[Path, ...]:
    # A rule naming a language ast-grep has not loaded makes it reject the file,
    # so only available plugins' rules are passed.
    return tuple(rule for p in _available() for rule in p.outline_rules())


def own_readers() -> tuple[OwnReader, ...]:
    """A reader per language of each available plugin that outlines its files itself."""
    return tuple(
        OwnReader(lang, frozenset(e for e, el in p.extensions.items() if el == lang), outline)
        for p in _available()
        if (outline := p.outliner()) is not None
        for lang in dict.fromkeys(p.extensions.values())
    )


type PartSplitter = Callable[[bytes], tuple[SearchPart, ...] | None]


def search_splitter(lang: str) -> PartSplitter | None:
    """The function that splits a `lang` file for `cg ast`, when its plugin has one."""
    plugin = owner(lang)
    if plugin is None or plugin.unavailable_reason() is not None:
        return None
    if type(plugin).search_parts is LanguagePlugin.search_parts:
        return None
    return plugin.search_parts


def rewrite(path: str, ast_grep_language: str, source_of: SourceReader) -> SourceRewrite | None:
    """The first enabled plugin's rewrite of `path`, reading the source only if one may apply."""
    for plugin in enabled():
        if Path(path).suffix.lower() not in plugin.extensions:
            continue
        source = source_of(path)
        if source is not None and (found := plugin.rewrite(path, ast_grep_language, source)):
            return found
    return None


@functools.cache
def ast_grep_config(core_globs: tuple[tuple[str, tuple[str, ...]], ...] = ()) -> AstGrepConfig:
    """The config passed to every ast-grep call: the core's `(language, globs)`, then the
    plugins'. ast-grep infers a language only from the extensions it was built with, even
    for a file named with --lang, and extends that set only through languageGlobs."""
    globs: dict[str, list[JsonValue]] = {lang: list[JsonValue](g) for lang, g in core_globs}
    for plugin in enabled():
        for lang, extra in plugin.language_globs.items():
            globs.setdefault(lang, []).extend(extra)
    custom: JsonObject = {
        c.name: _custom_entry(c)
        for c in (p.custom_language() for p in _available())
        if c is not None
    }
    document: JsonObject = {"ruleDirs": [], "languageGlobs": dict[str, JsonValue](globs)}
    if custom:
        document["customLanguages"] = custom
    # JSON is YAML, so this needs no YAML writer.
    path = cached_text("sgconfig", ".yml", json.dumps(document, indent=2) + "\n")
    # ast-grep refuses native libraries unless asked.
    return AstGrepConfig(path, ("--custom-languages", "allow") if custom else ())


def _custom_entry(language: CustomLanguage) -> JsonObject:
    entry: JsonObject = {
        "libraryPath": str(language.library),
        "extensions": list[JsonValue](language.extensions),
    }
    if language.expando_char:
        entry["expandoChar"] = language.expando_char
    return entry
