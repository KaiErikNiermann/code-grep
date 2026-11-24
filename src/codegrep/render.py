"""Output formatting.

The consumer is usually an agent reading a transcript, so the default format is
optimised for tokens, not decoration: results are grouped by file so a path is
printed once, and every location is emitted as `line:col` -- which is exactly
the `line`/`character` pair the LSP tool takes, so a follow-up
`findReferences`/`hover` needs no second search to locate a position.

`rich` handles the TTY/pipe distinction (colour when interactive, plain when
redirected), so no manual isatty branching is needed here.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.syntax import Syntax
from rich.text import Text

from codegrep.models import Diagnostic, Hit, Outline, Severity, Symbol
from codegrep.show import Excerpt

# Compact kind labels. A search result gains most of its value from *which*
# definition it sits in; the exact language keyword costs tokens without adding
# information, so `function`/`method` collapse to `fn`.
_ABBREV: dict[str, str] = {
    "function": "fn",
    "method": "fn",
    "class": "class",
    "struct": "struct",
    "interface": "iface",
    "enum": "enum",
    "module": "mod",
    "constant": "const",
    "variable": "var",
    "field": "field",
    "enumMember": "field",
    "object": "impl",
    "exception": "exn",
    "at-rule": "@rule",
}


def shorten_path(file: str) -> str:
    """Render a path relative to the cwd when it lies underneath it.

    Diagnostics from pyright and cargo are absolute; inside a project that
    prefix is identical on every line and pure token overhead.
    """
    try:
        return str(Path(file).resolve().relative_to(Path.cwd()))
    except (ValueError, OSError):
        return file


def _kind(sym: Symbol) -> str:
    return _ABBREV.get(sym.raw_kind, sym.raw_kind)


def _json_default(obj: object) -> Any:
    if hasattr(obj, "__dataclass_fields__"):
        return asdict(obj)  # pyright: ignore[reportArgumentType]
    return str(obj)


def dump_json(payload: object, console: Console) -> None:
    console.print_json(json.dumps(payload, default=_json_default))


def render_hits(hits: tuple[Hit, ...], console: Console, *, show_text: bool = True) -> None:
    if not hits:
        console.print("[dim]no matches[/dim]")
        return
    by_file: dict[str, list[Hit]] = {}
    for h in hits:
        by_file.setdefault(h.file, []).append(h)
    for file, group in by_file.items():
        console.print(f"[bold cyan]{shorten_path(file)}[/bold cyan]")
        _render_file_hits(group, console, show_text=show_text)
    console.print(f"[dim]{len(hits)} match(es) in {len(by_file)} file(s)[/dim]")


def _render_file_hits(group: list[Hit], console: Console, *, show_text: bool) -> None:
    width = max(len(f"{h.line}:{h.column}") for h in group)
    if not (show_text and any(h.before or h.after for h in group)):
        for h in group:
            console.print(_hit_line(h, width, text=h.text.strip() if show_text else None))
        return
    last_printed = 0
    for h in group:
        last_printed = _render_context_block(h, console, width, last_printed)


def _hit_line(h: Hit, width: int, *, text: str | None) -> Text:
    enc = f"{_kind(h.enclosing)} {h.enclosing.name}" if h.enclosing else "-"
    line = Text("  ")
    line.append(f"{h.line}:{h.column}".ljust(width), style="green")
    line.append("  ")
    line.append(f"{enc:<28.28}", style="yellow")
    if text is not None:
        line.append("  ")
        line.append(text[:160])
    return line


def _render_context_block(h: Hit, console: Console, width: int, last_printed: int) -> int:
    """Print one hit with its context, grep-style, skipping lines already shown.

    Overlapping windows of neighbouring hits are merged rather than repeated;
    a `--` marks a gap between blocks, as in `grep -C`. Indentation is kept,
    since context is only useful if the shape of the code survives. Returns the
    last line number printed.
    """
    first = h.before[0].line if h.before else h.line
    if last_printed and first > last_printed + 1:
        console.print("  [dim]--[/dim]")
    pad = " " * (width + 2 + 28 + 2)
    for c in h.before:
        if c.line > last_printed:
            console.print(Text(f"  {str(c.line).ljust(width)}{pad[width:]}{c.text[:160]}", "dim"))
    console.print(_hit_line(h, width, text=h.text.rstrip()))
    for c in h.after:
        console.print(Text(f"  {str(c.line).ljust(width)}{pad[width:]}{c.text[:160]}", "dim"))
    return h.after[-1].line if h.after else h.line


def render_outline(outlines: tuple[Outline, ...], console: Console) -> None:
    total = 0
    for o in outlines:
        if not o.symbols:
            continue
        console.print(f"[bold cyan]{shorten_path(o.file)}[/bold cyan] [dim]{o.language}[/dim]")
        _render_symbols(o.symbols, console, depth=1)
        total += len(o.flat())
    if total == 0:
        console.print("[dim]no symbols found[/dim]")
    else:
        console.print(f"[dim]{total} symbol(s)[/dim]")


def _render_symbols(symbols: tuple[Symbol, ...], console: Console, *, depth: int) -> None:
    for s in symbols:
        pad = "  " * depth
        loc = f"{s.name_line}:{s.name_column}"
        line = Text(pad)
        # The trailing space is outside the padding, so a long location or kind
        # (`12345:123`, a Svelte `snippet`) still stands apart from what follows.
        line.append(f"{loc:<8} ", style="green")
        line.append(f"{_kind(s):<6} ", style="magenta")
        line.append(s.name, style="bold")
        if s.span.length > 1:
            line.append(f"  [{s.span}]", style="dim")
        if s.is_import:
            line.append("  import", style="dim")
        console.print(line)
        if s.members:
            _render_symbols(s.members, console, depth=depth + 1)


def render_excerpt(
    exc: Excerpt, console: Console, *, numbers: bool = True, syntax: bool = True
) -> None:
    header = f"{shorten_path(exc.file)}:{exc.span}"
    if exc.symbol is not None:
        header += f"  {_kind(exc.symbol)} {exc.symbol.name}"
    console.print(
        f"[bold cyan]{header}[/bold cyan] [dim]({exc.reason}, {exc.span.length} lines)[/dim]"
    )
    body = "\n".join(exc.lines)
    if syntax and console.is_terminal:
        console.print(
            Syntax(
                body,
                _lexer_for(exc.file),
                line_numbers=numbers,
                start_line=exc.span.start,
                theme="ansi_dark",
            )
        )
        return
    if numbers:
        width = len(str(exc.span.end))
        for i, text in enumerate(exc.lines, start=exc.span.start):
            console.print(Text(f"{str(i).rjust(width)}| {text}"))
    else:
        for text in exc.lines:
            console.print(Text(text))


def _lexer_for(file: str) -> str:
    return {
        ".py": "python",
        ".rs": "rust",
        ".ts": "typescript",
        ".tsx": "tsx",
        ".js": "javascript",
        ".go": "go",
        ".ml": "ocaml",
        ".mli": "ocaml",
        ".c": "c",
        ".h": "c",
        ".cpp": "cpp",
        ".java": "java",
        ".rb": "ruby",
        ".sh": "bash",
        ".css": "css",
        ".html": "html",
    }.get(Path(file).suffix.lower(), "text")


_SEV_STYLE: dict[Severity, str] = {
    Severity.ERROR: "bold red",
    Severity.WARNING: "yellow",
    Severity.NOTE: "dim",
}


def _diagnostic_location(d: Diagnostic) -> str:
    if d.file and d.line:
        return f"{shorten_path(d.file)}:{d.line}:{d.column or 1}"
    return shorten_path(d.file) if d.file else "-"


def elide_left(text: str, width: int) -> str:
    """Trim from the *start*, keeping the tail.

    A location's value is in its tail (`.../file.py:12:5`); truncating from the
    right -- the default for a format spec -- throws away the line and column,
    which is exactly the part a follow-up command needs.
    """
    if len(text) <= width:
        return text.ljust(width)
    return "..." + text[-(width - 3) :]


def _diagnostic_line(d: Diagnostic, *, code_width: int) -> Text:
    line = Text()
    line.append(f"{d.severity.value:<8}", style=_SEV_STYLE[d.severity])
    line.append(elide_left(_diagnostic_location(d), 46) + "  ", style="green")
    if code_width:
        line.append(f"{(d.code or '')[:code_width]:<{code_width}}  ", style="magenta")
    line.append(d.message[:200])
    return line


def render_diagnostics(diags: tuple[Diagnostic, ...], console: Console) -> None:
    if not diags:
        console.print("[dim]no diagnostics[/dim]")
        return
    # One shared code column keeps the message column aligned even when only
    # some diagnostics carry a rule name.
    code_width = min(26, max((len(d.code) for d in diags if d.code), default=0))
    for d in diags:
        console.print(_diagnostic_line(d, code_width=code_width))
    counts = Counter(d.severity for d in diags)
    tools = ", ".join(sorted({d.tool for d in diags}))
    console.print(
        f"[dim]{counts[Severity.ERROR]} error(s), "
        f"{counts[Severity.WARNING]} warning(s) from {tools}[/dim]"
    )
