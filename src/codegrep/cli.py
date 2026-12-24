r"""`cg` -- structure-aware code reading.

Subcommands map one-to-one onto the four shapes that dominate the session logs:

  outline  replaces the hand-rolled `grep -n '^def \|^class '` family
  show     replaces `sed -n 'A,Bp' file` (74% of all sed calls) with a node-bounded read
  find     replaces `grep -rn --include=*.py` and adds the enclosing definition
  ast      exposes ast-grep patterns behind a stable, discoverable flag set
  errors   replaces `... 2>&1 | grep '^error'` with real per-toolchain parsers
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.logging import RichHandler

from codegrep import astgrep, render, search
from codegrep.astgrep import AstGrepUnavailableError, UnsupportedLanguageError
from codegrep.diagnostics import PARSERS, parse_all
from codegrep.models import Diagnostic, Hit, Outline, Severity, Span, SymbolKind
from codegrep.paths import PathNotFoundError
from codegrep.ripgrep import RipgrepUnavailableError
from codegrep.search import SearchOptions
from codegrep.show import WHOLE_FILE_LIMIT, TargetError, parse_target, resolve

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Structure-aware code reading: outline, node-bounded reads, symbol-annotated search.",
    rich_markup_mode="rich",
    # A missing path or an unsupported language is a user error, not a crash.
    # Typer's pretty traceback would bury the actionable message in a frame dump.
    pretty_exceptions_enable=False,
)

# soft_wrap keeps long source lines on one line when stdout is a pipe. rich
# otherwise hard-wraps at 80 columns, which corrupts `file:line:col` locations
# and costs tokens in an agent transcript for no benefit.
console = Console(soft_wrap=True)
err_console = Console(stderr=True, soft_wrap=True)

# Options several commands share, declared once so their flags and help cannot drift.
JsonOption = Annotated[bool, typer.Option("--json", help="Emit JSON.")]
QuietOption = Annotated[
    bool, typer.Option("--quiet", "-q", help="Locations only, no matched text.")
]
log = logging.getLogger("codegrep")

# Lines either side of a diagnostic inside a definition too long to print whole.
_LONG_DEFINITION_CONTEXT = 20


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.WARNING,
        format="%(message)s",
        datefmt="[%X]",
        handlers=[RichHandler(console=err_console, rich_tracebacks=True, show_path=False)],
    )


def _version_callback(value: bool) -> None:
    if value:
        from importlib.metadata import PackageNotFoundError, version

        try:
            number = version("code-grep")
        except PackageNotFoundError:
            number = "unknown"
        # The version number alone cannot tell a stale non-editable install from
        # the working tree (both say 0.1.0), so name the code that is running.
        console.print(f"{number} ({Path(__file__).resolve().parent})", soft_wrap=True)
        raise typer.Exit


@app.callback()
def main(
    _version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_version_callback, is_eager=True, help="Show version and exit."
        ),
    ] = False,
    verbose: Annotated[
        bool, typer.Option("--verbose", "-v", help="Debug logging to stderr.")
    ] = False,
) -> None:
    _setup_logging(verbose)


def _refuse_unoutlined(paths: list[str]) -> None:
    """Fail when every path is a file in a language `cg` has no outline for (yaml, json, html)."""
    langs = [astgrep.no_outline_language(p) if Path(p).is_file() else None for p in paths]
    if paths and all(langs):
        raise astgrep.UnsupportedLanguageError(
            f"cg has no outline for {', '.join(sorted({str(x) for x in langs}))} files. "
            "Read one with `cg show FILE` or `cg show FILE:LINE`, or search it with `cg find`."
        )


def _explain_no_members(
    paths: list[str], kinds: list[SymbolKind], outlines: tuple[Outline, ...]
) -> None:
    """Say why a directory outline found no method or field: it lists no members."""
    nested = sorted({SymbolKind.METHOD, SymbolKind.FIELD} & set(kinds))
    if nested and not any(o.symbols for o in outlines) and any(Path(p).is_dir() for p in paths):
        err_console.print(
            f"[yellow]hint:[/yellow] a directory outline lists top-level items only, so "
            f"--kind {', '.join(nested)} may find nothing there; name the files instead."
        )


@app.command("outline")
def outline_cmd(
    paths: Annotated[list[str], typer.Argument(help="Files or directories to outline.")],
    lang: Annotated[
        str | None,
        typer.Option(
            "--lang",
            "-l",
            callback=astgrep.canonical_language,
            help="Force a language instead of inferring it.",
        ),
    ] = None,
    kind: Annotated[
        list[SymbolKind] | None,
        typer.Option(
            "--kind", "-k", help="Keep only these symbol kinds, at any depth (repeatable)."
        ),
    ] = None,
    as_json: JsonOption = False,
) -> None:
    """Table of contents for a file (with members) or a directory (top level only).

    Start here instead of reading a file top to bottom -- then `cg show FILE@name`
    the one definition you actually need.
    """
    outlines = astgrep.outline(tuple(paths), lang=lang)
    if lang is None and not any(o.symbols for o in outlines):
        _refuse_unoutlined(paths)
    if kind:
        outlines = tuple(o.only(frozenset(kind)) for o in outlines)
        _explain_no_members(paths, kind, outlines)
    if as_json:
        render.dump_json(list(outlines), console)
        return
    render.render_outline(outlines, console)


@app.command("show")
def show_cmd(
    target: Annotated[str, typer.Argument(help="FILE, FILE:LINE, or FILE@SYMBOL.")],
    context: Annotated[
        int | None,
        typer.Option(
            "--context",
            "-C",
            min=0,
            help="With FILE:LINE, print only N lines either side of the line; "
            "with FILE@SYMBOL, N lines around the definition.",
        ),
    ] = None,
    window: Annotated[
        int,
        typer.Option(
            "--window",
            "-w",
            min=0,
            help="Fallback window when no definition encloses the line.",
        ),
    ] = 40,
    numbers: Annotated[
        bool, typer.Option("--numbers/--no-numbers", help="Show line numbers.")
    ] = True,
    lang: Annotated[
        str | None,
        typer.Option(
            "--lang",
            "-l",
            callback=astgrep.canonical_language,
            help="Force a language instead of inferring it.",
        ),
    ] = None,
    as_json: JsonOption = False,
) -> None:
    """Print the definition enclosing a location, not a guessed line window.

    `cg show api.py:88` prints the whole function containing line 88 -- exactly,
    from its first line to its last. `cg show api.py@Handler.serve` goes straight
    to a named definition without needing a line number at all.
    """
    exc = resolve(parse_target(target), context=context, window=window, lang=lang)
    if as_json:
        render.dump_json(exc, console)
        return
    render.render_excerpt(exc, console, numbers=numbers)


@app.command("find")
def find_cmd(
    pattern: Annotated[
        str,
        typer.Argument(
            help=r"Rust-regex pattern, ERE-flavoured: `a|b` for alternation, not `a\|b`. "
            "Use --fixed for a literal."
        ),
    ],
    paths: Annotated[list[str] | None, typer.Argument(help="Paths to search (default: .).")] = None,
    lang: Annotated[
        str | None,
        typer.Option(
            "--lang",
            "-l",
            "--type",
            "-t",
            callback=astgrep.canonical_language,
            help="Restrict to one language's files.",
        ),
    ] = None,
    glob: Annotated[
        list[str] | None, typer.Option("--glob", "-g", help="Extra ripgrep glob (repeatable).")
    ] = None,
    after_context: Annotated[
        int | None,
        typer.Option("--after-context", "-A", min=0, help="Show N lines after each match."),
    ] = None,
    before_context: Annotated[
        int | None,
        typer.Option("--before-context", "-B", min=0, help="Show N lines before each match."),
    ] = None,
    context: Annotated[
        int, typer.Option("--context", "-C", min=0, help="Show N lines around each match.")
    ] = 0,
    ignore_case: Annotated[
        bool, typer.Option("--ignore-case", "-i", help="Case-insensitive.")
    ] = False,
    fixed: Annotated[
        bool, typer.Option("--fixed", "--fixed-strings", "-F", help="Literal string, not a regex.")
    ] = False,
    word: Annotated[
        bool,
        typer.Option("--word", "--word-regexp", "-W", "-w", help="Match whole words only."),
    ] = False,
    max_count: Annotated[
        int | None, typer.Option("--max-count", "-m", min=1, help="Cap matches per file.")
    ] = None,
    hidden: Annotated[bool, typer.Option("--hidden", help="Search hidden files too.")] = False,
    bare: Annotated[bool, typer.Option("--bare", help="Skip symbol annotation (faster).")] = False,
    quiet: QuietOption = False,
    as_json: JsonOption = False,
    # `grep -rn` is the habit this replaces; `find` always recurses and always
    # prints line numbers, so both flags are accepted and change nothing.
    line_number: Annotated[
        bool, typer.Option("--line-number", "-n", hidden=True, help="Always on.")
    ] = False,
    recursive: Annotated[
        bool, typer.Option("--recursive", "-r", "-R", hidden=True, help="Always on.")
    ] = False,
) -> None:
    r"""Text search whose results say which definition each match is inside.

    The annotation is the point: `grep -n` gives a line number that then costs a
    second read to place. Here every hit already names its enclosing function,
    and its `line:col` is a valid LSP position.

    The engine is ripgrep, so patterns are Rust regex (ERE-flavoured), not
    grep's BRE: alternation is `a|b`, and `a\|b` matches a literal pipe.
    """
    del line_number, recursive
    opts = SearchOptions(
        ignore_case=ignore_case,
        fixed_string=fixed,
        word=word,
        lang=lang,
        globs=tuple(glob or ()),
        max_count=max_count,
        hidden=hidden,
        # As in grep, an explicit -A/-B wins over -C for its own side.
        before_context=context if before_context is None else before_context,
        after_context=context if after_context is None else after_context,
    )
    hits = search.find(pattern, tuple(paths or ()), opts, annotated=not bare)
    # An empty result is the one outcome a grep habit can silently produce, so
    # it is also the only one worth spending a line of stderr on. Stderr keeps
    # it out of the way of `--json` and of a piped result.
    if not hits and not fixed and (hint := search.regex_flavour_hint(pattern)) is not None:
        err_console.print(f"[yellow]hint:[/yellow] {hint}")
    _emit_hits(hits, quiet=quiet, as_json=as_json)


@app.command("ast")
def ast_cmd(
    pattern: Annotated[str, typer.Argument(help="ast-grep pattern, e.g. 'conn.execute($$$)'.")],
    paths: Annotated[list[str] | None, typer.Argument(help="Paths to search (default: .).")] = None,
    lang: Annotated[
        str | None,
        typer.Option(
            "--lang",
            "-l",
            callback=astgrep.canonical_language,
            help="Language (inferred from paths if omitted).",
        ),
    ] = None,
    quiet: QuietOption = False,
    as_json: JsonOption = False,
) -> None:
    """Structural search by code shape, via ast-grep.

    Use when the target is a *shape* rather than a name -- every call to a
    function regardless of formatting, every `except` that swallows, every
    `unwrap()`. `$VAR` captures one node, `$$$` captures many.
    """
    targets = tuple(paths or (".",))
    resolved = lang or _infer_lang(targets)
    if resolved is None:
        raise typer.BadParameter("could not infer language; pass --lang (e.g. --lang python)")
    hits = search.annotate(astgrep.search(pattern, targets, lang=resolved))
    _emit_hits(hits, quiet=quiet, as_json=as_json)


def _warn_ignored(option: str) -> None:
    err_console.print(f"[yellow]warning:[/yellow] {option} has no effect with --json")


def _emit_hits(hits: tuple[Hit, ...], *, quiet: bool, as_json: bool) -> None:
    """Print search hits; exit 1 when there are none, as grep does."""
    if as_json:
        if quiet:
            _warn_ignored("--quiet")
        render.dump_json(list(hits), console)
    else:
        render.render_hits(hits, console, show_text=not quiet)
    if not hits:
        raise typer.Exit(1)


def _infer_lang(paths: tuple[str, ...]) -> str | None:
    """Infer one language from explicit file paths, else from the tree's plurality."""
    from collections import Counter

    seen: Counter[str] = Counter()
    for p in paths:
        path = Path(p)
        if path.is_file():
            if (lg := astgrep.language_for(path)) is not None:
                seen[lg] += 1
        elif path.is_dir():
            for child in path.rglob("*"):
                if child.is_file() and (lg := astgrep.language_for(child)) is not None:
                    seen[lg] += 1
    return seen.most_common(1)[0][0] if seen else None


@app.command("errors")
def errors_cmd(
    file: Annotated[
        Path | None,
        typer.Argument(
            help="Log file to parse (default: stdin).", exists=True, dir_okay=False, readable=True
        ),
    ] = None,
    tool: Annotated[
        str | None,
        typer.Option("--tool", "-t", help=f"Force one parser: {', '.join(sorted(PARSERS))}."),
    ] = None,
    warnings: Annotated[
        bool, typer.Option("--warnings/--no-warnings", help="Include warnings.")
    ] = True,
    context: Annotated[
        bool,
        typer.Option("--context", help="Also print the enclosing definition of each location."),
    ] = False,
    as_json: JsonOption = False,
) -> None:
    """Normalise build/test/lint output into `severity file:line:col code message`.

    Replaces the `2>&1 | grep '^error'` reflex, which drops rustc's location
    (it sits on the following `-->` line) and cannot handle two toolchains in
    one log. Reads stdin by default: `cargo build 2>&1 | cg errors`.

    Exits 1 when it reports at least one error, 0 when it reports only warnings
    and notes or nothing, and 2 on a usage error, like a linter, so
    `cargo build 2>&1 | cg errors && deploy` deploys only a clean build.
    """
    text = file.read_text(errors="replace") if file is not None else sys.stdin.read()
    diags = parse_all(text, tool=tool)
    if not warnings:
        diags = tuple(d for d in diags if d.severity is not Severity.WARNING)
    if as_json:
        if context:
            _warn_ignored("--context")
        render.dump_json(list(diags), console)
    else:
        render.render_diagnostics(diags, console)
        if context:
            console.print()
            _render_diagnostic_context(diags)
    if any(d.severity is Severity.ERROR for d in diags):
        raise typer.Exit(1)


def _render_diagnostic_context(diags: tuple[Diagnostic, ...]) -> None:
    """Print the definition surrounding each located diagnostic, each excerpt once.

    A definition too long to dump whole (see `WHOLE_FILE_LIMIT`) is cut to the
    lines around the diagnostic. Best-effort: a diagnostic pointing at a
    generated or since-deleted file is skipped rather than aborting the report.
    """
    shown: set[tuple[str, Span]] = set()
    for d in diags:
        if not (d.file and d.line) or not Path(d.file).is_file():
            continue
        try:
            target = parse_target(f"{d.file}:{d.line}")
            excerpt = resolve(target)
            if excerpt.span.length > WHOLE_FILE_LIMIT:
                excerpt = resolve(target, context=_LONG_DEFINITION_CONTEXT)
        except (TargetError, OSError):
            continue
        if (key := (excerpt.file, excerpt.span)) not in shown:
            shown.add(key)
            render.render_excerpt(excerpt, console)


def run() -> None:
    """Console-script entry point with top-level error handling."""
    try:
        app()
    except (
        TargetError,
        AstGrepUnavailableError,
        UnsupportedLanguageError,
        PathNotFoundError,
        RipgrepUnavailableError,
        ValueError,
    ) as exc:
        err_console.print(f"[bold red]error:[/bold red] {exc}")
        raise SystemExit(2) from exc
    except RuntimeError as exc:
        # A subprocess failing in an unanticipated way is still a user-facing
        # error, not something to answer with a Python traceback.
        err_console.print(f"[bold red]error:[/bold red] {exc}")
        raise SystemExit(2) from exc
    except BrokenPipeError:
        raise SystemExit(0) from None


if __name__ == "__main__":
    run()
