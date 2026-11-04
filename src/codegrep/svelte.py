"""Read Svelte components (`.svelte`) with tree-sitter-svelte.

ast-grep has no Svelte grammar. A component's definitions are in its `<script>`
blocks (the instance script and the `module` one), which are TypeScript or
JavaScript, and in its markup's `{#snippet name(...)}` blocks. This module finds
both: the byte ranges of the script bodies, for ast-grep to outline as the
script's own language with the rest of the file blanked (so every line it
reports is still the real file's), and the snippets, as symbols. Markup and
`<style>` define nothing else, so the outline is complete for what it lists.
"""

from __future__ import annotations

import functools
from collections.abc import Iterator
from pathlib import Path
from typing import Final, Literal, NamedTuple

import tree_sitter_svelte
from tree_sitter import Language, Node, Parser

from codegrep.models import Span, Symbol, SymbolKind

EXTENSIONS: Final = frozenset({".svelte"})
LANG: Final = "svelte"
LANGUAGE_NAME: Final = "Svelte"

ScriptLang = Literal["typescript", "javascript"]
# `--lang` values that name a component's script rather than the whole file: a
# `.svelte` given one of these is still read as a component, not as one big script.
_SCRIPT_LANGS: Final = frozenset({"typescript", "javascript"})
_TS_LANG_ATTRS: Final = frozenset({"ts", "typescript"})


class Component(NamedTuple):
    script_lang: ScriptLang
    # Byte ranges of the `<script>` bodies, between the start and end tags.
    scripts: tuple[tuple[int, int], ...]
    snippets: tuple[Symbol, ...]


@functools.cache
def _parser() -> Parser:
    return Parser(Language(tree_sitter_svelte.language()))


def is_svelte(path: str, lang: str | None = None) -> bool:
    """Whether `path` is read here: `--lang svelte`, or a `.svelte` with no `--lang` or a script one."""
    if lang == LANG:
        return True
    return Path(path).suffix.lower() in EXTENSIONS and (lang is None or lang in _SCRIPT_LANGS)


def parse(path: str) -> Component:
    source = Path(path).read_bytes()
    root = _parser().parse(source).root_node
    scripts = [n for n in root.named_children if n.type == "script_element"]
    lines = source.split(b"\n")
    return Component(
        script_lang="typescript" if any(_is_ts(s) for s in scripts) else "javascript",
        scripts=tuple(r for s in scripts if (r := _body(s)) is not None),
        snippets=tuple(_snippets(root, path, lines)),
    )


def _text(node: Node) -> str:
    return (node.text or b"").decode(errors="replace")


def _is_ts(script: Node) -> bool:
    start = script.named_children[0] if script.named_children else None
    attrs = (
        a.named_children for a in (start.named_children if start else ()) if a.type == "attribute"
    )
    for name, *value in (a for a in attrs if a):
        if _text(name) == "lang" and value:
            return _text(value[0]).strip("\"'").lower() in _TS_LANG_ATTRS
    return False


def _body(script: Node) -> tuple[int, int] | None:
    raw = next((c for c in script.named_children if c.type == "raw_text"), None)
    return (raw.start_byte, raw.end_byte) if raw is not None else None


def _snippets(node: Node, path: str, lines: list[bytes]) -> Iterator[Symbol]:
    """Every `{#snippet}` under `node`; one nested in another is that one's member.

    A snippet is often passed to a child component, so it sits inside an element,
    not only at the top of the markup.
    """
    for child in node.named_children:
        if child.type == "snippet_statement":
            yield _snippet(child, path, lines)
        else:
            yield from _snippets(child, path, lines)


def _snippet(node: Node, path: str, lines: list[bytes]) -> Symbol:
    start = node.named_children[0]
    name = next((c for c in start.named_children if c.type == "snippet_name"), start)
    row, col = name.start_point
    # tree-sitter's column counts bytes; the outline's counts characters.
    column = len(lines[row][:col].decode(errors="replace")) + 1
    return Symbol(
        name=_text(name),
        kind=SymbolKind.FUNCTION,
        raw_kind="snippet",
        span=Span(start=node.start_point[0] + 1, end=node.end_point[0] + 1),
        signature=_text(start).split("\n", 1)[0].strip(),
        file=path,
        name_line=row + 1,
        name_column=column,
        members=tuple(_snippets(node, path, lines)),
    )
