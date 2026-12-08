"""Text search that reports *where in the code* each match lives.

`grep -rn` answers "which line matched". The follow-up question is always "what
function is that in", and answering it costs a second read of the file. This
module runs ripgrep once for the matching and `ast-grep outline` once per
matched file, then joins them, so a search result arrives already carrying its
enclosing definition and LSP-ready coordinates.
"""

from __future__ import annotations

import base64
import binascii
import re
import subprocess
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from itertools import chain
from typing import Final, Literal

from codegrep import astgrep, jsonio, order, ripgrep
from codegrep.lines import cached_lines, characters
from codegrep.models import ContextLine, Hit, Outline, Symbol
from codegrep.paths import check_paths
from codegrep.tool_exit import check_exit

TIMEOUT_S: Final = 120


# `find` is advertised as the replacement for `grep -rn`, so a caller arrives
# carrying grep habits -- and grep's default is BRE, where `\|` is alternation.
# ripgrep is Rust regex (ERE-flavoured): there `\|` is a *literal* pipe, so
# `a\|b` is a perfectly well-formed pattern that simply matches nothing. Nothing
# in the search itself can flag that, which is why it is checked only once the
# result is known to be empty.
_BRE_FIX: Final[dict[str, str]] = {
    "|": "alternation is `a|b`",
    "(": "grouping is `(a)`",
    ")": "grouping is `(a)`",
    "{": "repetition is `a{2,3}`",
    "}": "repetition is `a{2,3}`",
    "+": "one-or-more is `a+`",
    "?": "optional is `a?`",
}

# A line opening with one of these decorates the definition below it.
_DECORATOR_PREFIXES: Final = ("@", "#[")

# Scans left to right and non-overlapping, so the `\\` in `\\|` consumes its own
# backslash and the following `|` is correctly read as unescaped.
_ESCAPE_RE: Final = re.compile(r"\\(.)")


def bre_escapes(pattern: str) -> tuple[str, ...]:
    """The BRE-only escapes in `pattern`, deduplicated, in order of appearance."""
    found = dict.fromkeys(
        ch for m in _ESCAPE_RE.finditer(pattern) if (ch := m.group(1)) in _BRE_FIX
    )
    return tuple(f"\\{ch}" for ch in found)


def regex_flavour_hint(pattern: str) -> str | None:
    """Why an empty result may be a grep-BRE pattern rather than a real absence.

    Returns None unless the pattern carries an escape that only means something
    in BRE, so the hint never fires on a search that was simply specific.
    """
    escapes = bre_escapes(pattern)
    if not escapes:
        return None
    fixes = "; ".join(dict.fromkeys(_BRE_FIX[e[1]] for e in escapes))
    return (
        f"pattern contains {', '.join(escapes)}, which ripgrep reads as a literal: "
        f"`cg find` is Rust regex (ERE-flavoured), not grep's BRE -- {fixes}. "
        "Use --fixed if the literal was what you meant."
    )


@dataclass(frozen=True, slots=True)
class SearchOptions:
    """Everything that varies between one `cg find` call and the next."""

    ignore_case: bool = False
    fixed_string: bool = False
    word: bool = False
    lang: str | None = None
    globs: tuple[str, ...] = ()
    max_count: int | None = None
    hidden: bool = False
    before_context: int = 0
    after_context: int = 0


def _lang_globs(lang: str | None) -> tuple[str, ...]:
    """The globs that scope a search to `lang`; an unknown name is an error, not "every file"."""
    if lang is None:
        return ()
    # Derived from the table ast-grep is driven with, so `cg find --lang python`
    # and `cg ast --lang python` scope to the same file set. A second hand-written
    # copy here had drifted: it lacked bash, css, haskell, html, json and yaml, and
    # a language with no globs filtered nothing, so `cg find --lang css` searched
    # every file. Read on first use: plugins and their settings load with it.
    known = astgrep.extension_globs()
    if (globs := known.get(lang)) is None:
        raise ValueError(f"unknown --lang {lang!r}; known: {', '.join(sorted(known))}")
    return globs


def _build_args(pattern: str, paths: tuple[str, ...], opts: SearchOptions) -> list[str]:
    switches = {
        "--ignore-case": opts.ignore_case,
        "--fixed-strings": opts.fixed_string,
        "--word-regexp": opts.word,
        "--hidden": opts.hidden,
    }
    valued = {
        "--max-count": opts.max_count,
        "--before-context": opts.before_context or None,
        "--after-context": opts.after_context or None,
    }
    globs = (*opts.globs, *_lang_globs(opts.lang))
    return [
        "--json",
        "--no-heading",
        *(flag for flag, on in switches.items() if on),
        *chain.from_iterable((flag, str(v)) for flag, v in valued.items() if v is not None),
        *chain.from_iterable(("--glob", g) for g in globs),
        "--regexp",
        pattern,
        # A path that starts with `-` is a path, not one of rg's flags.
        "--",
        *(paths or (".",)),
    ]


def _line_bytes(data: jsonio.JsonObject) -> bytes:
    """The bytes of a ripgrep event's line: `text`, or `bytes` (base64) when the
    line is not valid UTF-8, where `text` is missing and the line printed empty."""
    lines = jsonio.get_obj(data, "lines")
    if "text" in lines:
        return jsonio.get_str(lines, "text").encode("utf-8", "surrogatepass")
    try:
        return base64.b64decode(jsonio.get_str(lines, "bytes"))
    except binascii.Error:
        return b""


def raw_hits(pattern: str, paths: tuple[str, ...], opts: SearchOptions) -> tuple[Hit, ...]:
    """Matches from ripgrep, before symbol annotation."""
    check_paths(paths)
    proc = subprocess.run(  # noqa: S603 -- argv list, no shell; the binary comes from shutil.which
        [ripgrep.binary(), *_build_args(pattern, paths, opts)],
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        check=False,
    )
    hits: list[Hit] = []
    context: dict[str, dict[int, str]] = {}
    for kind, data in _events(proc.stdout):
        file = jsonio.get_str(jsonio.get_obj(data, "path"), "text")
        line_no = jsonio.get_int(data, "line_number")
        raw = _line_bytes(data)
        text = raw.decode("utf-8", errors="replace").rstrip("\n")
        if kind == "context":
            context.setdefault(file, {})[line_no] = text
            continue
        submatches = jsonio.get_array(data, "submatches")
        # rg reports the match offset in bytes from the line start, 0-indexed.
        first = jsonio.obj(submatches[0]) if submatches else {}
        column = characters(raw[: jsonio.get_int(first, "start")]) + 1
        hits.append(Hit(file=file, line=line_no, column=column, text=text))
    # Judged by the hits, not by stdout: under --json rg prints a well-formed
    # (empty) summary event even when it failed.
    check_exit(proc, "ripgrep", partial=bool(hits))
    ordered = order.hits(hits, paths)
    if not context:
        return ordered
    return tuple(_with_context(h, context.get(h.file, {}), opts) for h in ordered)


def _events(stdout: str) -> Iterator[tuple[Literal["match", "context"], jsonio.JsonObject]]:
    """The `match` and `context` events of ripgrep's `--json` stream."""
    for line in stdout.splitlines():
        if not line.startswith("{"):
            continue
        try:
            evt = jsonio.obj(jsonio.loads(line))
        except ValueError:
            continue
        match jsonio.get_str(evt, "type"):
            case "match":
                yield "match", jsonio.get_obj(evt, "data")
            case "context":
                yield "context", jsonio.get_obj(evt, "data")
            case _:
                pass


def _with_context(hit: Hit, lines: dict[int, str], opts: SearchOptions) -> Hit:
    """Attach the context lines ripgrep reported inside this hit's window.

    ripgrep never reports a matching line as context, so a neighbouring match
    inside the window is absent here and shows up as its own hit instead.
    """

    def window(lo: int, hi: int) -> tuple[ContextLine, ...]:
        return tuple(ContextLine(line=n, text=lines[n]) for n in range(lo, hi) if n in lines)

    return replace(
        hit,
        before=window(hit.line - opts.before_context, hit.line),
        after=window(hit.line + 1, hit.line + 1 + opts.after_context),
    )


def annotate(hits: tuple[Hit, ...], *, workers: int = 8) -> tuple[Hit, ...]:
    """Attach the enclosing definition to each hit.

    One `ast-grep outline` per *distinct* file, run concurrently -- the work is
    subprocess I/O, so threads are the right pool. Files ast-grep cannot parse
    (prose, config, an unsupported grammar) simply come back unannotated rather
    than failing the search.
    """
    files = sorted({h.file for h in hits})
    if not files:
        return hits
    with ThreadPoolExecutor(max_workers=workers) as ex:
        outlines = dict(zip(files, ex.map(_safe_outline, files), strict=True))
    return tuple(
        replace(h, enclosing=_enclosing(h, o) if (o := outlines.get(h.file)) else None)
        for h in hits
    )


def _enclosing(hit: Hit, outline: Outline) -> Symbol | None:
    """The definition a hit belongs to; for a decorator line, the one it decorates.

    Some grammars (TypeScript and Java classes) already start a definition's span
    at its decorators, and a field can carry its decorator on its own line; both
    are the enclosing symbol already, so the forward search is only for a
    decorator that sits above the span it belongs to. One between the span's
    start and its name, the second of a Java class's annotations, is its own.
    """
    inner = outline.enclosing(hit.line)
    if hit.text.lstrip().startswith(_DECORATOR_PREFIXES):
        start: int | None = hit.line
    else:
        starts = frozenset(s.span.start for s in outline.flat())
        start = _decorator_start(cached_lines(hit.file), hit.line, starts)
    if start is None or (inner is not None and inner.span.start <= start <= inner.name_line):
        return inner
    return outline.following(hit.line, within=inner) or inner


# How far up a continuation line looks for the `@`/`#[` that opened it.
_DECORATOR_LOOKBACK: Final = 40


def _decorator_start(lines: tuple[str, ...], line: int, starts: frozenset[int]) -> int | None:
    """The line a multi-line decorator opened on, if `line` is a continuation of one.

    Bracket depth is counted naively (brackets in strings count too), which is
    enough for the argument lists decorators and attributes actually carry; a
    brace is not counted, since the one that opens a body (a Swift `extension`
    under its `@available` lines) is no decorator's. The walk stops at a line
    where a definition starts, so the open `(` of a multi-line `def f(` signature
    is not taken for a decorator's, and `line` itself starting one is never a
    continuation.
    """
    if line in starts:
        return None
    depth = 0
    for n in range(line - 1, max(line - _DECORATOR_LOOKBACK, 1) - 1, -1):
        text = lines[n - 1].strip() if n <= len(lines) else ""
        if not text:
            return None
        depth += sum(text.count(c) for c in "([") - sum(text.count(c) for c in ")]")
        if text.startswith(_DECORATOR_PREFIXES):
            return n if depth > 0 else None
        if n in starts:
            return None
    return None


def _safe_outline(file: str) -> Outline | None:
    try:
        return astgrep.outline_of(file)
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return None


def find(
    pattern: str, paths: tuple[str, ...], opts: SearchOptions, *, annotated: bool = True
) -> tuple[Hit, ...]:
    hits = raw_hits(pattern, paths, opts)
    return annotate(hits) if annotated else hits
