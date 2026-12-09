"""Check cg's queries against invariants, and outlines against edits that change nothing.

Usage: poetry run python -m scripts.query_fuzz ROOT [PER_EXT] [SEED]

On a sample of real files (`outline_sweep.sample`), for each file:
  - structure: every span lies in the file and holds its name line, and every
    member's name line lies in its parent's span;
  - `cg show FILE@Outer.inner` resolves each of up to 25 symbol paths to that symbol;
  - `cg show FILE:N` on 15 lines returns a span holding line N;
  - `cg find NAME FILE` (fixed string) reports each of 8 names at the outline's
    line and column when it is the first match on its line, and annotates each
    hit with a symbol whose span holds it;
  - `cg ast NAME FILE` does not fail, other than for a language it has no grammar for;
  - each of `VARIANTS` outlines like the file itself, its lines shifted as the edit says.
Writes every problem to .scratch/query-fuzz/out-SEED.json and prints counts per
(extension, check) with up to five examples each. Its first runs over a sample of
local checkouts found nine bugs: CRLF, BOM, trailing-whitespace and macro cases.
"""

from __future__ import annotations

import functools
import json
import random
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import NamedTuple

from scripts.outline_sweep import Problem, sample

from codegrep import astgrep, search, show
from codegrep.cdecl import without_template_args
from codegrep.lines import split_lines
from codegrep.models import Hit, Outline, Symbol

OUT = Path(__file__).resolve().parents[1] / ".scratch" / "query-fuzz"
# A comment line in each language, for a variant that adds one at the top.
_HASH = (".py", ".rb", ".sh", ".ex", ".gd")
_DASHES = (".lua", ".hs", ".lean")
COMMENT: dict[str, bytes] = (
    dict.fromkeys(_HASH, b"# x")
    | dict.fromkeys(_DASHES, b"-- x")
    | {".ml": b"(* x *)", ".mli": b"(* x *)", ".svelte": b"<!-- x -->", ".css": b"/* x */"}
)

Signature = tuple[str, str, int, int, int, int]


_SOURCE_SUFFIXES = (".c", ".cpp", ".cc", ".cxx", ".c++")


def _trailing_space(raw: bytes, _ext: str) -> bytes:
    """Two spaces after every line with code, except one ending in `\\`, whose
    continuation a space would end."""
    return b"\n".join(
        line + b"  " if line.strip() and not line.rstrip(b"\r").endswith(b"\\") else line
        for line in raw.split(b"\n")
    )


class Variant(NamedTuple):
    """An edit that must leave the outline as it was, but for `shift` lines."""

    edit: Callable[[bytes, str], bytes]
    shift: int = 0
    # Line 1's columns move after a BOM, and a span may end one line earlier
    # without the final newline; those are left out of the comparison.
    skip_first_line: bool = False
    compare_ends: bool = True


def _shifted(raw: bytes, _ext: str) -> bytes:
    return b"\n\n\n" + raw


def _commented(raw: bytes, ext: str) -> bytes:
    return COMMENT.get(ext, b"// x") + b"\n" + raw


def _crlf(raw: bytes, _ext: str) -> bytes:
    return raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def _no_final_newline(raw: bytes, _ext: str) -> bytes:
    return raw.rstrip(b"\n")


def _bom(raw: bytes, _ext: str) -> bytes:
    return b"\xef\xbb\xbf" + raw


VARIANTS: dict[str, Variant] = {
    "shift": Variant(_shifted, shift=3),
    "comment-shift": Variant(_commented, shift=1),
    "crlf": Variant(_crlf),
    "no-final-newline": Variant(_no_final_newline, compare_ends=False),
    "trailing-space": Variant(_trailing_space),
    "bom": Variant(_bom),
}


def signature(outline: Outline, shift: int = 0) -> list[Signature]:
    """Each symbol's name, kind, name position and span, members included."""
    return [
        (
            s.name,
            s.raw_kind,
            s.name_line + shift,
            s.name_column,
            s.span.start + shift,
            s.span.end + shift,
        )
        for s in outline.flat()
    ]


def _comparable(sigs: list[Signature], variant: Variant) -> list[Signature]:
    kept = [s for s in sigs if not (variant.skip_first_line and s[2] == 1)]
    return kept if variant.compare_ends else [(*s[:5], 0) for s in kept]


def _write_variant(path: Path, raw: bytes, name: str, variant: Variant, work: Path) -> Path:
    """`variant` of `path` written under `work`, beside an empty copy of each C or
    C++ source next to a `.h` file, whose language is read from that source."""
    copy = work / name / path.name
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(variant.edit(raw, path.suffix))
    for sibling in (path.with_suffix(s) for s in _SOURCE_SUFFIXES if path.suffix == ".h"):
        if sibling.is_file():
            copy.with_suffix(sibling.suffix).touch()
    return copy


def variant_problems(path: Path, outline: Outline, work: Path) -> list[Problem]:
    """The variants whose outline differs from `outline`'s, each copy written under `work`."""
    raw = path.read_bytes()
    problems: list[Problem] = []
    for name, variant in VARIANTS.items():
        copy = _write_variant(path, raw, name, variant, work)
        try:
            got = signature(astgrep.outline((str(copy),))[0])
        except Exception as exc:  # noqa: BLE001 -- a crash is the finding
            problems.append(Problem(path.suffix, f"meta-{name}", f"{path}: {exc!r}"[:300]))
            continue
        want = _comparable(signature(outline, variant.shift), variant)
        if (got := _comparable(got, variant)) != want:
            lost = [s for s in want if s not in got][:3]
            extra = [s for s in got if s not in want][:3]
            detail = f"{path}: only before {lost} only after {extra}"
            problems.append(Problem(path.suffix, f"meta-{name}", detail))
    return problems


def _paths(symbols: tuple[Symbol, ...], prefix: str = "") -> list[tuple[str, Symbol]]:
    out: list[tuple[str, Symbol]] = []
    for s in symbols:
        dotted = f"{prefix}.{s.name}" if prefix else s.name
        out += [(dotted, s), *_paths(s.members, dotted)]
    return out


def structure_problems(path: Path, outline: Outline, total: int) -> list[Problem]:
    """Spans outside the file or missing their name line, and members outside their parent."""
    problems: list[Problem] = []
    for s in outline.flat():
        if not 1 <= s.span.start <= s.name_line <= s.span.end <= total:
            detail = f"{path}:{s.name_line} {s.name} span {s.span} of {total} lines"
            problems.append(Problem(path.suffix, "span", detail))
        problems += [
            Problem(path.suffix, "nest", f"{path}:{m.name_line} {m.name} outside {s.name} {s.span}")
            for m in s.members
            if not s.span.contains(m.name_line)
        ]
    return problems


def _path_problem(path: Path, dotted: str, names: set[str]) -> Problem | None:
    """Whether `cg show PATH@dotted` finds one of `names`."""
    try:
        got = show.resolve(show.parse_target(f"{path}@{dotted}")).symbol
    except Exception as exc:  # noqa: BLE001 -- a failure is the finding
        return Problem(path.suffix, "show-path", f"{path}@{dotted}: {exc!r}")
    # A declaration whose body is elsewhere resolves to the body, `Class::name`.
    # Or to a specialisation's body, `QuadMi<4>::getVertexOffset<0>`.
    bare = without_template_args(got.name) if got else ""
    if got is None or not any(got.name == n or bare.endswith(f"::{n}") for n in names):
        return Problem(path.suffix, "show-path", f"{path}@{dotted} -> {got.name if got else None}")
    return None


def _line_problem(path: Path, line: int) -> Problem | None:
    """Whether `cg show PATH:line` shows a span holding the line."""
    try:
        span = show.resolve(show.parse_target(f"{path}:{line}")).span
    except Exception as exc:  # noqa: BLE001 -- a failure is the finding
        return Problem(path.suffix, "show-line", f"{path}:{line}: {exc!r}")
    if not span.contains(line):
        return Problem(path.suffix, "show-line", f"{path}:{line} -> {span}")
    return None


def show_problems(path: Path, outline: Outline, total: int, rng: random.Random) -> list[Problem]:
    """`cg show` by symbol path and by line."""
    named = _paths(outline.symbols)
    # Lean's `def Int.ModEq` and `namespace Int` > `namespace ModEq` share a path;
    # resolving to either is right.
    by_path: defaultdict[str, set[str]] = defaultdict(set)
    for dotted, s in named:
        by_path[dotted].add(s.name)
    by_name = [
        _path_problem(path, d, by_path[d]) for d, _ in rng.sample(named, min(25, len(named)))
    ]
    by_line = [_line_problem(path, n) for n in rng.sample(range(1, total + 1), min(15, total))]
    return [p for p in (*by_name, *by_line) if p is not None]


def _misplaced_hits(path: Path, hits: list[Hit]) -> list[Problem]:
    return [
        Problem(path.suffix, "find-enclosing", f"{path}:{h.line} in {h.enclosing.name}")
        for h in hits
        if h.enclosing is not None and not h.enclosing.span.contains(h.line)
    ]


def _find_one(path: Path, s: Symbol, lines: tuple[str, ...]) -> list[Problem]:
    """`cg find` of `s.name`: its outline position, when it is the first on its line,
    and each hit on that line annotated with a symbol whose span holds it."""
    options = search.SearchOptions(fixed_string=True)
    hits = [h for h in search.find(s.name, (str(path),), options) if h.line == s.name_line]
    first = lines[s.name_line - 1].find(s.name) + 1 if s.name_line <= len(lines) else 0
    problems = _misplaced_hits(path, hits)
    if first == s.name_column and not any(h.column == s.name_column for h in hits):
        where = [(h.line, h.column) for h in hits]
        detail = f"{path}:{s.name_line}:{s.name_column} {s.name} found at {where}"
        problems.append(Problem(path.suffix, "find-pos", detail))
    return problems


def find_problems(
    path: Path, outline: Outline, lines: tuple[str, ...], rng: random.Random
) -> list[Problem]:
    """`cg find` positions and annotations for a sample of the outline's names."""
    names = [s for s in outline.flat() if s.name.isidentifier()]
    return [p for s in rng.sample(names, min(8, len(names))) for p in _find_one(path, s, lines)]


def ast_problems(path: Path, outline: Outline, rng: random.Random) -> list[Problem]:
    """`cg ast NAME` must not fail, other than for a language with no ast-grep grammar."""
    names = [s.name for s in outline.flat() if s.name.isidentifier()]
    problems: list[Problem] = []
    for name in rng.sample(names, min(4, len(names))):
        try:
            astgrep.search(name, (str(path),), lang=outline.language.lower())
        except astgrep.UnsupportedLanguageError:
            break
        except Exception as exc:  # noqa: BLE001 -- a failure is the finding
            problems.append(Problem(path.suffix, "ast", f"{path} {name}: {exc!r}"[:300]))
    return problems


def check(path: Path, seed: int, work: Path) -> list[Problem]:
    try:
        (outline,) = astgrep.outline((str(path),))
    except Exception as exc:  # noqa: BLE001 -- a failure is the finding
        return [Problem(path.suffix, "outline", f"{path}: {exc!r}"[:300])]
    rng = random.Random(f"{seed}{path}")  # noqa: S311 -- reproducible, not a secret
    lines = split_lines(path.read_bytes())
    return [
        *structure_problems(path, outline, len(lines)),
        *show_problems(path, outline, len(lines), rng),
        *find_problems(path, outline, lines, rng),
        *ast_problems(path, outline, rng),
        *variant_problems(path, outline, Path(tempfile.mkdtemp(dir=work))),
    ]


def main() -> None:
    root = Path(sys.argv[1])
    per_ext = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 7
    files = sample(root, per_ext, seed)
    work = OUT / f"work-{seed}"
    work.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(8) as pool:
        problems = [
            p for ps in pool.map(functools.partial(check, seed=seed, work=work), files) for p in ps
        ]
    (OUT / f"out-{seed}.json").write_text(json.dumps([asdict(p) for p in problems], indent=1))
    sys.stdout.write(f"files {len(files)}, problems {len(problems)}\n")
    sys.stdout.write(f"by check {dict(Counter((p.ext, p.check) for p in problems))}\n")
    shown: Counter[tuple[str, str]] = Counter()
    for p in problems:
        if shown[(p.ext, p.check)] < 5:
            shown[(p.ext, p.check)] += 1
            sys.stdout.write(f"[{p.ext} {p.check}] {p.detail}\n")


if __name__ == "__main__":
    main()
