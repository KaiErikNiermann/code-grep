"""Read redscript as Swift.

Cyberpunk 2077's scripts (`.script`, decompiled) and redscript mods (`.reds`) are
Swift-like, but ast-grep has no grammar for them, and tree-sitter-swift misreads
enough of the syntax to lose most definitions: it splits `function` into `func`
plus a method named `tion`, ends a class body at a `default m_x = v;` line, and
drops every body-less `native` declaration, which is half of the game's scripts.

`as_swift` rewrites the declarations into the nearest Swift and empties function
bodies, so nothing inside one (casts, CName literals, `switch` fallthrough) can
end the class around it. It never adds or removes a line, so every line ast-grep
reports still points into the real file, where names are then located.
"""

import re
from collections.abc import Iterator, Mapping
from types import MappingProxyType
from typing import ClassVar, Final, override

from codegrep.plugins import LanguagePlugin, SourceRewrite

# Extensions read as redscript.
EXTENSIONS: Final = frozenset({".script", ".reds"})

# Modifiers Swift also has; every other word before a declaration keyword
# (`import`, `native`, `const`, `cb`, `exec`, ...) is dropped.
_SWIFT_MODIFIERS: Final = frozenset({"public", "private", "static", "final", "override"})

# Each pattern runs over every line of a file, so none may backtrack more than
# linearly on a long one: quantifiers that could trade characters are possessive,
# and a function's tail after its last `)` is taken whole and split in Python.
_WS: Final = r"[^\S\n]"
_MODS: Final = rf"(?P<indent>{_WS}*+)(?P<mods>(?:\w+{_WS}+)*?)"

# `<modifiers> function|event|func Name(<params>) [: Ret | -> Ret] ;|{` on one line,
# and the same for a `cast` or `operator+`, which is named after its keyword.
_FUNCTION: Final = re.compile(
    rf"^{_MODS}(?:(?:function|event|func)(?P<name>{_WS}++\w++{_WS}*+)"
    rf"|(?P<op>cast|operator)[^\s(]*+{_WS}*+)\((?P<params>[^\n]*)\)(?P<tail>[^\n()]*+)$",
    re.MULTILINE,
)
# `<modifiers> class|struct|enum Name [extends Base]`.
_TYPE: Final = re.compile(
    rf"^{_MODS}(?P<kw>class|struct|enum)(?P<name>{_WS}+\w+)(?P<extends>{_WS}+extends\b)?",
    re.MULTILINE,
)
# `<modifiers> var|let name :|=`, and a field's `default name = value;` and
# `hint name = "doc";`.
_FIELD: Final = re.compile(
    rf"^{_MODS}(?:var|let|default|hint)(?P<rest>{_WS}+\w+{_WS}*[:=][^\n]*)", re.MULTILINE
)
# A fixed-size array type, `T[ 8 ]`, which Swift spells `[T]`.
_FIXED_ARRAY: Final = re.compile(rf":{_WS}*(\w+){_WS}*\[{_WS}*\d+{_WS}*\]")
# redscript's `weak<T>` reference type; `weak` is a Swift keyword.
_WEAK_TYPE: Final = re.compile(rf"\bweak(?={_WS}*<)")
# Parameter qualifiers Swift has no equivalent for.
_PARAM_QUALIFIER: Final = re.compile(rf"\b(?:opt|out|const){_WS}+")
# Lines with nothing Swift can use: `[ attr = "x" ]` property attributes, and a
# mod's `module`/`import` lines.
_DROPPED_LINE: Final = re.compile(
    rf"^{_WS}*(?:(?:\[(?:\"[^\"\n]*\"|[^\]\"\n])*\]{_WS}*)+"
    rf"|(?:module|import){_WS}+[\w.]+(?:\.\*|\.\{{[^}}\n]*\}})?{_WS}*;?{_WS}*)$",
    re.MULTILINE,
)
# An enum body. Swift wants `case` before each member.
_ENUM_BODY: Final = re.compile(r"(\benum\s++\w++[^{;]*+\{)([^{}]*+)\}")
_ENUM_MEMBER: Final = re.compile(rf"^({_WS}*)(\w+)[^\n]*$", re.MULTILINE)
# What a brace scan must step over: strings, CName literals and comments.
_BRACE_TOKEN: Final = re.compile(
    r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|//[^\n]*|/\*.*?\*/|[{}]", re.DOTALL
)
# A rewritten function header, with its `{` on the same line or the next.
_BODY_START: Final = re.compile(
    rf"^{_WS}*+(?:\w+{_WS}+)*?func\b[^\n{{;]*+(?:\{{|\n{_WS}*+\{{)", re.MULTILINE
)


def _swift_mods(mods: str) -> str:
    return "".join(f"{w} " for w in mods.split() if w in _SWIFT_MODIFIERS)


def _function(m: re.Match[str]) -> str:
    params = _PARAM_QUALIFIER.sub("", m["params"])
    tail = m["tail"]
    # The header ends at its `;` (a body-less declaration) or `{`, else at the line's end.
    cut = min((i for i in (tail.find(";"), tail.find("{")) if i >= 0), default=len(tail))
    ret = tail[:cut].strip()
    ret = f" -> {ret.lstrip(':-> ')}" if ret.startswith((":", "->")) else ""
    body = {";": "{}", "{": "{"}.get(tail[cut : cut + 1], "")
    name = m["name"] or f" {m['op']}"
    head = f"{m['indent']}{_swift_mods(m['mods'])}func{name}({params}){ret}"
    return f"{head} {body}{tail[cut + 1 :]}"


def _type(m: re.Match[str]) -> str:
    base = " :" if m["extends"] else ""
    return f"{m['indent']}{_swift_mods(m['mods'])}{m['kw']}{m['name']}{base}"


def _field(m: re.Match[str]) -> str:
    return f"{m['indent']}{_swift_mods(m['mods'])}var{_FIXED_ARRAY.sub(r': [\1]', m['rest'])}"


def _close_of(source: str, open_brace: int) -> int | None:
    """Index of the `}` matching the `{` at `open_brace`, or None if it is unbalanced."""
    depth = 0
    for tok in _BRACE_TOKEN.finditer(source, open_brace):
        if tok[0] == "{":
            depth += 1
        elif tok[0] == "}":
            depth -= 1
            if depth == 0:
                return tok.start()
    return None


def _bodies(source: str) -> Iterator[tuple[int, int]]:
    """`(start, end)` of each function body's contents, outermost only."""
    pos = 0
    while m := _BODY_START.search(source, pos):
        if (close := _close_of(source, m.end() - 1)) is None:
            return
        yield m.end(), close
        pos = close


def _without_bodies(source: str) -> str:
    """`source` with every function body emptied except for its newlines."""
    parts: list[str] = []
    pos = 0
    for start, end in _bodies(source):
        parts += [source[pos:start], "\n" * source.count("\n", start, end)]
        pos = end
    return "".join([*parts, source[pos:]])


def as_swift(source: str) -> str:
    """`source` rewritten as Swift, line for line."""
    source = _DROPPED_LINE.sub("", source)
    source = _FUNCTION.sub(_function, source)
    source = _TYPE.sub(_type, source)
    source = _FIELD.sub(_field, source)
    source = _WEAK_TYPE.sub("Weak", source)
    source = _ENUM_BODY.sub(lambda m: m[1] + _ENUM_MEMBER.sub(r"\1case \2", m[2]) + "}", source)
    return _without_bodies(source)


class _Redscript(LanguagePlugin):
    name: ClassVar[str] = "redscript"
    # ast-grep reports these as Swift, the grammar that reads them.
    extensions: ClassVar[Mapping[str, str]] = MappingProxyType(dict.fromkeys(EXTENSIONS, "swift"))
    language_globs: ClassVar[Mapping[str, tuple[str, ...]]] = MappingProxyType(
        {"swift": tuple(f"*{ext}" for ext in sorted(EXTENSIONS))}
    )

    @override
    def rewrite(self, path: str, ast_grep_language: str, source: str) -> SourceRewrite | None:
        del path
        if ast_grep_language != "Swift":
            return None
        # redscript has no `public` on a type and no modules: every top-level
        # name is global, but Swift's `exports` keeps only what is marked public.
        return SourceRewrite(
            "swift", as_swift(source), all_top_level=True, signatures_from_source=True
        )


PLUGIN: Final = _Redscript()
