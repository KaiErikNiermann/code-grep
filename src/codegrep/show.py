"""Read a *syntactic node*, not a guessed line window.

Session-log evidence: 74% of all `sed` calls were `sed -n 'A,Bp' file` (median
41 lines), and 27% of those overlapped a range already read from the same file
-- the signature of guessing a window, cutting a definition in half, and reading
it again wider. Resolving the enclosing node first makes the read exact and the
re-read unnecessary.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from codegrep import astgrep, cdecl, local_defs
from codegrep.lines import read_lines
from codegrep.models import Outline, Span, Symbol, SymbolKind
from codegrep.paths import check_paths

# FILE:LINE, FILE@SYMBOL, or bare FILE. The line form matches `grep -n` output
# and rg's `file:line:col`, so a hit can be pasted straight back in.
_TARGET_RE: Final = re.compile(r"^(?P<file>.+?)(?::(?P<line>\d+)(?::\d+)?|@(?P<sym>[\w.:*]+))?$")
_LINE_TARGET_RE: Final = re.compile(r"^.+:\d+(?::\d+)?$")

# A whole-file fallback beyond this many lines is refused rather than dumped;
# the outline is offered instead. Prevents the "read the file to find the thing"
# reflex from spending thousands of tokens.
WHOLE_FILE_LIMIT: Final = 400

# `@overload`, `@typing.overload`, `@typing_extensions.overload` on any of the
# decorator lines above a `def`.
_OVERLOAD_RE: Final = re.compile(r"^@(?:[\w.]+\.)?overload\b", re.MULTILINE)
_EXTERN_RE: Final = re.compile(r"\bextern\b")

# An innermost pair of brackets; removed until none is left, only the top level stays.
_BRACKETED: Final = re.compile(r"\([^()]*\)|\[[^\[\]]*\]|\{[^{}]*\}")
# A function value given without braces: JS `= x => x;`, Rust `= |x| x;`.
_ASSIGNED_FUNCTION: Final = re.compile(r"=(?!>).*=>|=\s*(?:move\s+)?\|", re.DOTALL)


class TargetError(ValueError):
    """Raised for an unparseable or unresolvable target."""


@dataclass(frozen=True, slots=True)
class Target:
    file: str
    line: int | None = None
    symbol: str | None = None


@dataclass(frozen=True, slots=True)
class Excerpt:
    """A resolved read: the span, its text, and what made it that span."""

    file: str
    span: Span
    lines: tuple[str, ...]
    symbol: Symbol | None
    reason: str

    @property
    def truncated(self) -> bool:
        return False


def parse_target(raw: str) -> Target:
    """`FILE`, `FILE:LINE[:COL]` or `FILE@SYMBOL`.

    A symbol can be any name an outline lists (`X::~X`, `operator<<`,
    `Wrap<T>`, `$`), and a path can hold `@` itself (`node_modules/@scope/x.ts`),
    so each `@` is tried from the right and the first whose left side is a file
    that exists wins; with none, only a plain `[\\w.:*]` symbol is accepted.
    """
    raw = raw.strip()
    if _LINE_TARGET_RE.match(raw) is None:
        for at in (i for i in range(len(raw) - 1, 0, -1) if raw[i] == "@"):
            if raw[at + 1 :] and Path(raw[:at]).is_file():
                return Target(file=raw[:at], symbol=raw[at + 1 :])
    m = _TARGET_RE.match(raw)
    if not m:
        raise TargetError(
            f"could not parse target {raw!r} (expected FILE, FILE:LINE or FILE@SYMBOL)"
        )
    line = m.group("line")
    return Target(file=m.group("file"), line=int(line) if line else None, symbol=m.group("sym"))


def _exact(flat: tuple[Symbol, ...], name: str) -> Symbol | None:
    return next((s for s in flat if s.name == name), None)


def _by_path(symbols: tuple[Symbol, ...], name: str, prefix: str = "") -> Symbol | None:
    """Resolve a full dotted path through the nesting: `Outer.Inner.method`, or Lean's
    `Geometry.Point.origin` for `Point.origin` declared in `namespace Geometry`."""
    for s in symbols:
        path = f"{prefix}.{s.name}" if prefix else s.name
        if path == name:
            return s
        if name.startswith(f"{path}.") and (found := _by_path(s.members, name, path)):
            return found
    return None


def _dotted(outline: Outline, name: str) -> Symbol | None:
    """Resolve `Parent.child` by confirming `child` really is a member of `Parent`."""
    head, _, tail = name.rpartition(".")
    parents = [p for p in outline.flat() if p.name == head]
    for parent in parents:
        for member in parent.walk()[1:]:
            if member.name == tail:
                return member
    return None


def _prefix(flat: tuple[Symbol, ...], name: str) -> Symbol | None:
    """Resolve a trailing-`*` pattern, preferring the shortest matching name."""
    stem = name[:-1]
    cands = [s for s in flat if s.name.startswith(stem)]
    return min(cands, key=lambda s: len(s.name)) if cands else None


# The scope separators of the names outlines list: C++ `A::f`, Lua `M.f` and `M:f`.
_SCOPE_SEP: Final = re.compile(r"::|[.:]")


def _scoped(full: str, name: str) -> bool:
    """Whether `full` is `name` under a scope: `A::name`, `M.name` or `M:name`."""
    return full != name and _SCOPE_SEP.split(full)[-1] == name


def _qualified(flat: tuple[Symbol, ...], name: str) -> Symbol | None:
    """Resolve a bare `name` to the one scoped name that ends with it.

    C++ outlines an out-of-line method under its qualified name, and Lua a
    function under the table it is stored in, so `@visitName` would otherwise
    miss `ScopingVisitor::visitName` and `@run` miss `M.run`. Several distinct
    candidates (overloads aside) are ambiguous and resolve to nothing.
    """
    cands = [s for s in flat if _scoped(s.name, name)]
    return cands[0] if len({s.name for s in cands}) == 1 else None


def _out_of_line(flat: tuple[Symbol, ...], member: Symbol) -> Symbol | None:
    """The `Parent::member` definition of a C++ member declared inside `Parent`.

    C++ forbids defining a member twice, so when the out-of-line `Parent::member`
    exists the in-class item is only its prototype and the body lives there.
    """
    parents = (p.name for p in flat if any(m is member for m in p.members))
    return next(
        (
            s
            for qual in (f"{parent}::{member.name}" for parent in parents)
            for s in flat
            if (name := cdecl.without_template_args(s.name)) == qual or name.endswith(f"::{qual}")
        ),
        None,
    )


def _is_bare_declaration(sym: Symbol, src: tuple[str, ...]) -> bool:
    """Whether `sym` only declares a name whose body, if any, is elsewhere.

    Covers a C-family prototype or forward `struct`/`class` (no `{`, ends in
    `;`), an `extern` variable without an initialiser, and a Python
    `@overload` stub, which is decorated on the lines above its `def`.
    """
    text = "\n".join(src[sym.span.start - 1 : sym.span.end]).strip()
    if sym.kind in (SymbolKind.FUNCTION, SymbolKind.METHOD) and _OVERLOAD_RE.search(
        _decorators_above(sym, src)
    ):
        return True
    if sym.kind is SymbolKind.VARIABLE:
        return _EXTERN_RE.search(text) is not None and "=" not in text
    if sym.kind in (SymbolKind.FUNCTION, SymbolKind.METHOD, SymbolKind.CLASS, SymbolKind.TYPE):
        return "{" not in text and text.endswith(";") and not _has_brace_less_body(sym, text)
    return False


def _has_brace_less_body(sym: Symbol, text: str) -> bool:
    """Whether `text` is an arrow or closure body, or C#'s `int F() => 1;`."""
    found = 1
    while found:
        text, found = _BRACKETED.subn("", text)
    if sym.file.endswith(".cs") and "=>" in text:
        return True
    return _ASSIGNED_FUNCTION.search(text) is not None


def _decorators_above(sym: Symbol, src: tuple[str, ...]) -> str:
    """The decorator lines directly above `sym`'s first line, joined by newlines."""
    lines: list[str] = []
    i = sym.span.start - 2
    while i >= 0 and (line := src[i].strip()).startswith("@"):
        lines.append(line)
        i -= 1
    return "\n".join(lines)


def _parent_of(outline: Outline, sym: Symbol) -> Symbol | None:
    """The symbol that lists `sym` among its members; `None` at top level."""
    return next((p for p in outline.flat() if any(m is sym for m in p.members)), None)


def _body_elsewhere(outline: Outline, decl: Symbol, src: tuple[str, ...]) -> Symbol | None:
    """The item defining `decl`: a same-named one in its scope, else `Scope::name`.

    The qualified form is only tried for a top-level `decl` (a prototype in a
    namespace the outline does not list); a class member's out-of-line
    definition is `_out_of_line`'s, which checks that the scope is its class.
    """
    parent = _parent_of(outline, decl)
    scope = parent.members if parent is not None else outline.symbols
    candidates = [s for s in scope if s.name == decl.name and s is not decl]
    if parent is None and (qualified := _qualified(outline.flat(), decl.name)) is not None:
        candidates.append(qualified)
    return next((s for s in candidates if not _is_bare_declaration(s, src)), None)


def _definition(outline: Outline, hit: Symbol, src: tuple[str, ...]) -> Symbol:
    """The item holding `hit`'s body, when `hit` only declares it.

    A C prototype, `extern` variable, forward `struct` or `@overload` stub is
    followed in the same scope by the item that defines it; a C++ member may be
    defined out of line as `Parent::name` instead. With no body in the file,
    `hit` itself is the answer.
    """
    if (body := _out_of_line(outline.flat(), hit)) is not None:
        return body
    if not _is_bare_declaration(hit, src):
        return hit
    return _body_elsewhere(outline, hit, src) or hit


def _find_symbol(outline: Outline, name: str, src: tuple[str, ...]) -> Symbol | None:
    """Resolve a symbol by exact name, `Class.method`, `Scope::name`, or a `*` suffix.

    A full dotted path from the top level wins, then an exact match, then a
    `Parent.child` path, then a qualified-name suffix, then a prefix match, so
    `@run` prefers a top-level `run` to `Runner.run_all`, and `@Common.msg` is the
    `msg` in module `Common`, not an OCaml `type Common.msg += ...` in another
    module. Whichever matches, a declaration whose body is elsewhere in the file
    resolves to that body.
    """
    flat = outline.flat()
    hit = _by_path(outline.symbols, name) if "." in name else None
    hit = hit or _exact(flat, name)
    if hit is None and "." in name:
        hit = _dotted(outline, name)
    if hit is None:
        hit = _qualified(flat, name)
    if hit is None and name.endswith("*"):
        hit = _prefix(flat, name)
    return _definition(outline, hit, src) if hit is not None else None


def _find_local(outline: Outline, name: str, src: tuple[str, ...]) -> Symbol | None:
    """Resolve `name` among the definitions the outline leaves out (see `local_defs`).

    A bare name that two different scopes declare is ambiguous: locals repeat
    their names far more than top-level definitions do, so none is guessed.
    """
    full = local_defs.with_local_definitions(outline)
    paths = sorted({path for path, s in _paths(full.symbols) if s.name == name})
    if len(paths) > 1:
        raise TargetError(f"symbol {name!r} is ambiguous in {outline.file}: {', '.join(paths)}")
    return _find_symbol(full, name, src)


def _paths(symbols: tuple[Symbol, ...], prefix: str = "") -> Iterator[tuple[str, Symbol]]:
    """Each symbol with its dotted path from the top level."""
    for s in symbols:
        path = f"{prefix}.{s.name}" if prefix else s.name
        yield path, s
        yield from _paths(s.members, path)


def _not_found(outline: Outline, file: str, name: str) -> TargetError:
    """Why `@name` resolved to nothing: ambiguous, a language with no outline, or absent."""
    if scoped := sorted({s.name for s in outline.flat() if _scoped(s.name, name)}):
        return TargetError(f"symbol {name!r} is ambiguous in {file}: {', '.join(scoped)}")
    if lang := astgrep.no_outline_language(file):
        return TargetError(
            f"cannot resolve @{name}: cg has no outline for {lang} files. "
            f"Use `cg show {file}:LINE` or `cg find`."
        )
    known = ", ".join(sorted({s.name for s in outline.flat() if s.name})[:12])
    listed = f"Known: {known}" if known else "Its outline lists no definitions."
    return TargetError(f"symbol {name!r} not found in {file}. {listed}")


def _span_for_symbol(
    outline: Outline | None, target: Target, name: str, src: tuple[str, ...]
) -> tuple[Span, Symbol, str]:
    if outline is None:
        raise TargetError(
            f"cannot resolve @{name}: no parseable structure in {target.file}. "
            "If ast-grep does not know its extension, pass --lang to name the language."
        )
    sym = _find_symbol(outline, name, src) or _find_local(outline, name, src)
    if sym is None:
        raise _not_found(outline, target.file, name)
    if _is_bare_declaration(sym, src):
        return sym.span, sym, f"declaration of {sym.name}, no body"
    return sym.span, sym, f"definition of {sym.name}"


def _span_for_line(
    outline: Outline | None, line: int, *, total: int, window: int
) -> tuple[Span, Symbol | None, str]:
    if not 1 <= line <= total:
        raise TargetError(f"line {line} out of range (file has {total} lines)")
    sym = outline.enclosing(line) if outline else None
    if sym is not None:
        return sym.span, sym, f"enclosing {sym.raw_kind} {sym.name}"
    half = window // 2
    why = "no enclosing definition" if outline else "language not recognised, pass --lang"
    return (
        Span(max(1, line - half), min(total, line + half)),
        None,
        f"{why}; +/-{half} line window",
    )


def _span_for_whole_file(target: Target, total: int) -> tuple[Span, None, str]:
    if total > WHOLE_FILE_LIMIT:
        raise TargetError(
            f"{target.file} is {total} lines; refusing a whole-file dump. "
            f"Use `cg outline {target.file}` first, then `cg show {target.file}@symbol`."
        )
    return Span(1, total), None, "whole file"


def _safe_outline(path: Path, lang: str | None) -> Outline | None:
    # A language named explicitly is the user's claim, so a bad one is an error
    # to report, not a reason to fall back to a guessed window.
    if lang is not None:
        return next(iter(astgrep.outline((str(path),), lang=lang)), None)
    try:
        return astgrep.outline_of(str(path))
    except (RuntimeError, OSError):
        return None


def resolve(
    target: Target, *, context: int | None = None, window: int = 40, lang: str | None = None
) -> Excerpt:
    """Turn a target into an exact span of source.

    Precedence: an explicit symbol name, then the definition enclosing an
    explicit line, then a plain window around that line (for module-level code
    that no definition covers), then the whole file when it is short enough.
    `lang` names the language for a file whose extension ast-grep does not know.

    `context` pads a named definition or a whole file. With an explicit line it
    asks for that many lines either side of the line instead of the definition,
    which can be far longer than what was asked for.
    """
    path = Path(target.file)
    if not path.is_file():
        raise TargetError(f"no such file: {target.file}")
    check_paths((target.file,))
    src = read_lines(path)
    n = len(src)
    outline = _safe_outline(path, lang)

    sym: Symbol | None
    if target.symbol is not None:
        span, sym, reason = _span_for_symbol(outline, target, target.symbol, src)
    elif target.line is not None:
        span, sym, reason = _span_for_line(outline, target.line, total=n, window=window)
    else:
        span, sym, reason = _span_for_whole_file(target, n)

    pad = context or 0
    if target.symbol is None and target.line is not None and context is not None:
        span = Span(target.line, target.line)
        where = f" in {sym.name}" if sym is not None else ""
        reason = f"+/-{context} lines around line {target.line}{where}"
    lo = max(1, span.start - pad)
    hi = min(n, span.end + pad)
    return Excerpt(
        file=str(path),
        span=Span(lo, hi),
        lines=src[lo - 1 : hi],
        symbol=sym,
        reason=reason,
    )
