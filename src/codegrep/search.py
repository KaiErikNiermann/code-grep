"""Text search that reports *where in the code* each match lives.

`grep -rn` answers "which line matched". The follow-up question is always "what
function is that in", and answering it costs a second read of the file. This
module runs ripgrep once for the matching and `ast-grep outline` once per
matched file, then joins them, so a search result arrives already carrying its
enclosing definition and LSP-ready coordinates.
"""

from __future__ import annotations

import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Final

from codegrep import astgrep, jsonio
from codegrep.models import Hit, Outline
from codegrep.paths import check_paths

TIMEOUT_S: Final = 120

# Extension globs per language, used for `--glob` filtering. Derived from the
# same table ast-grep is driven with so `cg find --lang python` and
# `cg ast --lang python` scope to exactly the same file set.
_LANG_GLOBS: Final[dict[str, tuple[str, ...]]] = {
    "python": ("*.py", "*.pyi"),
    "rust": ("*.rs",),
    "typescript": ("*.ts", "*.mts", "*.cts"),
    "tsx": ("*.tsx",),
    "javascript": ("*.js", "*.mjs", "*.cjs", "*.jsx"),
    "go": ("*.go",),
    "c": ("*.c", "*.h"),
    "cpp": ("*.cpp", "*.cc", "*.cxx", "*.hpp", "*.hh"),
    "java": ("*.java",),
    "ruby": ("*.rb",),
    "ocaml": ("*.ml", "*.mli"),
    "lua": ("*.lua",),
    "elixir": ("*.ex", "*.exs"),
    "kotlin": ("*.kt",),
    "scala": ("*.scala",),
    "swift": ("*.swift",),
    "php": ("*.php",),
    "csharp": ("*.cs",),
}


class RipgrepUnavailableError(RuntimeError):
    """Raised when the `rg` binary is not on PATH."""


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


def _rg_binary() -> str:
    found = shutil.which("rg")
    if found is None:
        raise RipgrepUnavailableError(
            "ripgrep (`rg`) is not on PATH. Install it: `pacman -S ripgrep`."
        )
    return found


def _build_args(pattern: str, paths: tuple[str, ...], opts: SearchOptions) -> list[str]:
    args = ["--json", "--no-heading"]
    if opts.ignore_case:
        args.append("--ignore-case")
    if opts.fixed_string:
        args.append("--fixed-strings")
    if opts.word:
        args.append("--word-regexp")
    if opts.hidden:
        args.append("--hidden")
    if opts.max_count is not None:
        args += ["--max-count", str(opts.max_count)]
    for g in opts.globs:
        args += ["--glob", g]
    if opts.lang:
        for g in _LANG_GLOBS.get(opts.lang, ()):
            args += ["--glob", g]
    args += ["--regexp", pattern, *(paths or (".",))]
    return args


def raw_hits(pattern: str, paths: tuple[str, ...], opts: SearchOptions) -> tuple[Hit, ...]:
    """Matches from ripgrep, before symbol annotation."""
    check_paths(paths)
    proc = subprocess.run(
        [_rg_binary(), *_build_args(pattern, paths, opts)],
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        check=False,
    )
    hits: list[Hit] = []
    for line in proc.stdout.splitlines():
        if not line.startswith("{"):
            continue
        try:
            evt = jsonio.obj(jsonio.loads(line))
        except ValueError:
            continue
        if jsonio.get_str(evt, "type") != "match":
            continue
        data = jsonio.get_obj(evt, "data")
        submatches = jsonio.get_array(data, "submatches")
        # rg reports the match offset in bytes from the line start, 0-indexed.
        first = jsonio.obj(submatches[0]) if submatches else {}
        hits.append(
            Hit(
                file=jsonio.get_str(jsonio.get_obj(data, "path"), "text"),
                line=jsonio.get_int(data, "line_number"),
                column=jsonio.get_int(first, "start") + 1,
                text=jsonio.get_str(jsonio.get_obj(data, "lines"), "text").rstrip("\n"),
            )
        )
    # rg exits 1 for "no matches" and 2 for a real error. Judging that by stdout
    # would miss it: under --json rg prints a well-formed (empty) summary event
    # even when it failed, so an unreadable file or a mid-search I/O error would
    # otherwise be reported as a clean "no matches".
    if proc.returncode == 2 and not hits:
        raise RuntimeError(f"ripgrep failed: {proc.stderr.strip()}")
    return tuple(hits)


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
    outlines: dict[str, Outline | None] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for f, o in zip(files, ex.map(_safe_outline, files), strict=True):
            outlines[f] = o
    return tuple(
        Hit(
            file=h.file,
            line=h.line,
            column=h.column,
            text=h.text,
            enclosing=(o.enclosing(h.line) if (o := outlines.get(h.file)) else None),
        )
        for h in hits
    )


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
