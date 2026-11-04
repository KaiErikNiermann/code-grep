"""Read a *syntactic node*, not a guessed line window.

Session-log evidence: 74% of all `sed` calls were `sed -n 'A,Bp' file` (median
41 lines), and 27% of those overlapped a range already read from the same file
-- the signature of guessing a window, cutting a definition in half, and reading
it again wider. Resolving the enclosing node first makes the read exact and the
re-read unnecessary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from codegrep import astgrep
from codegrep.models import Outline, Span, Symbol

# FILE:LINE, FILE@SYMBOL, or bare FILE. The line form matches `grep -n` output
# and rg's `file:line:col`, so a hit can be pasted straight back in.
_TARGET_RE: Final = re.compile(r"^(?P<file>.+?)(?::(?P<line>\d+)(?::\d+)?|@(?P<sym>[\w.:*]+))?$")
_LINE_TARGET_RE: Final = re.compile(r"^.+:\d+(?::\d+)?$")

# A whole-file fallback beyond this many lines is refused rather than dumped;
# the outline is offered instead. Prevents the "read the file to find the thing"
# reflex from spending thousands of tokens.
WHOLE_FILE_LIMIT: Final = 400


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


def _qualified(flat: tuple[Symbol, ...], name: str) -> Symbol | None:
    """Resolve a bare `name` to the one `Scope::name` that ends with it.

    C++ outlines an out-of-line method under its qualified name, so `@visitName`
    would otherwise miss `ScopingVisitor::visitName`. Several distinct candidates
    (overloads aside) are ambiguous and resolve to nothing.
    """
    cands = [s for s in flat if s.name.endswith(f"::{name}")]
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
            if (name := _without_template_args(s.name)) == qual or name.endswith(f"::{qual}")
        ),
        None,
    )


_TEMPLATE_ARGS: Final = re.compile(r"<[^<>]*>")


def _without_template_args(name: str) -> str:
    """`B<T>::swap` as `B::swap`: a class template's members are defined with its arguments."""
    while (stripped := _TEMPLATE_ARGS.sub("", name)) != name:
        name = stripped
    return name


def _find_symbol(outline: Outline, name: str) -> Symbol | None:
    """Resolve a symbol by exact name, `Class.method`, `Scope::name`, or a `*` suffix.

    Exact match wins over a dotted path, which wins over a qualified-name
    suffix, which wins over a prefix match, so `@run` prefers a top-level `run`
    to `Runner.run_all`.
    """
    flat = outline.flat()
    if (hit := _exact(flat, name)) is not None:
        return _out_of_line(flat, hit) or hit
    if "." in name and (hit := _dotted(outline, name)) is not None:
        return _out_of_line(flat, hit) or hit
    if (hit := _qualified(flat, name)) is not None:
        return hit
    if name.endswith("*"):
        return _prefix(flat, name)
    return None


def _span_for_symbol(
    outline: Outline | None, target: Target, name: str
) -> tuple[Span, Symbol, str]:
    if outline is None:
        raise TargetError(
            f"cannot resolve @{name}: no parseable structure in {target.file}. "
            "If ast-grep does not know its extension, pass --lang to name the language."
        )
    sym = _find_symbol(outline, name)
    if sym is None:
        if scoped := sorted({s.name for s in outline.flat() if s.name.endswith(f"::{name}")}):
            raise TargetError(f"symbol {name!r} is ambiguous in {target.file}: {', '.join(scoped)}")
        known = ", ".join(sorted({s.name for s in outline.flat() if s.name})[:12])
        raise TargetError(f"symbol {name!r} not found in {target.file}. Known: {known}")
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
    target: Target, *, context: int = 0, window: int = 40, lang: str | None = None
) -> Excerpt:
    """Turn a target into an exact span of source.

    Precedence: an explicit symbol name, then the definition enclosing an
    explicit line, then a plain window around that line (for module-level code
    that no definition covers), then the whole file when it is short enough.
    `lang` names the language for a file whose extension ast-grep does not know.
    """
    path = Path(target.file)
    if not path.is_file():
        raise TargetError(f"no such file: {target.file}")
    src = tuple(path.read_text(errors="replace").splitlines())
    n = len(src)
    outline = _safe_outline(path, lang)

    sym: Symbol | None
    if target.symbol is not None:
        span, sym, reason = _span_for_symbol(outline, target, target.symbol)
    elif target.line is not None:
        span, sym, reason = _span_for_line(outline, target.line, total=n, window=window)
    else:
        span, sym, reason = _span_for_whole_file(target, n)

    lo = max(1, span.start - context)
    hi = min(n, span.end + context)
    return Excerpt(
        file=str(path),
        span=Span(lo, hi),
        lines=src[lo - 1 : hi],
        symbol=sym,
        reason=reason,
    )
