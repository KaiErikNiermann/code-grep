"""Check `cg outline` invariants on a random sample of real files, per language.

Usage: poetry run python scripts/outline_sweep.py ROOT [PER_EXT] [SEED]

For every symbol, members included:
  - its name has no newline and does not start with `(`, `{` or `[`;
  - its name line holds the name (its last `::`/`.` part, template arguments
    stripped) at the column given;
  - its span contains its name line.
For up to three top-level symbols per file, `cg show FILE@name` must succeed.
Prints counts per extension and up to five examples per (extension, check).
Its first runs, over a sample of local source checkouts, found seven outline bugs.
"""

from __future__ import annotations

import json
import random
import re
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from codegrep.cdecl import without_template_args
from codegrep.lines import read_lines

EXTS = frozenset(
    {".py", ".rs", ".ts", ".tsx", ".js", ".mjs", ".go", ".c", ".h", ".cpp", ".hpp", ".cc"}
    | {".java", ".rb", ".lua", ".kt", ".swift", ".php", ".cs", ".sh", ".svelte", ".gd"}
    | {".ex", ".scala", ".hs", ".reds", ".script", ".ml", ".mli", ".css", ".lean"}
)
SKIP_PARTS = frozenset(
    {"node_modules", ".git", "target", ".venv", "venv", "dist", "build", ".svelte-kit"}
    | {"__pycache__", ".scratch"}
)
MAX_BYTES = 400_000
# `( * )` keeps its spaces, since `(*` opens an OCaml comment; `( @ )` is often written so too.
# An indexing operator holds its brackets: `(.%())`, `( .%[] <- )`.
OCAML_OPERATOR = re.compile(r"\( ?(?:[^()\s]+|\.[^\s()\[\]{}]*+(?:\(\)|\[\]|\{\})(?: ?<-)?) ?\)")
# A JavaScript or TypeScript computed member key (`[Symbol.asyncIterator]`), a Rust
# `impl Trait for ()` or `for [[f32; 4]; 2]`, and Ruby's `[]` methods.
BRACKETED_BY_LANGUAGE = {
    ".ts": re.compile(r"\[[\w.]+\]"),
    ".tsx": re.compile(r"\[[\w.]+\]"),
    ".js": re.compile(r"\[[\w.]+\]"),
    ".jsx": re.compile(r"\[[\w.]+\]"),
    ".rs": re.compile(r"[(\[].*[)\]]"),
    ".rb": re.compile(r"\[\]=?"),
}
# One `cg` call that takes longer than this is reported as a problem, not waited on.
CG_TIMEOUT_S = 120


@dataclass(frozen=True, slots=True)
class Problem:
    ext: str
    check: str
    detail: str


def sample(root: Path, per_ext: int, seed: int) -> list[Path]:
    by_ext: dict[str, list[Path]] = defaultdict(list)
    for p in root.rglob("*"):
        wanted = p.suffix in EXTS and not SKIP_PARTS & set(p.parts)
        if wanted and p.is_file() and p.stat().st_size < MAX_BYTES:
            by_ext[p.suffix].append(p)
    rng = random.Random(seed)  # noqa: S311 -- a reproducible sample, not a secret
    return [f for fs in by_ext.values() for f in rng.sample(fs, min(per_ext, len(fs)))]


def _walk(symbols: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for s in symbols:
        out.append(s)
        out += _walk(s.get("members", []))
    return out


def _bracketed_by_design(path: Path, name: str, raw_kind: str) -> bool:
    """An OCaml operator binding (`(+++)`), a CSS selector (`[hidden]`, `:is(a, b)`), a
    Lean instance without a name, listed by its class (`(F x).Faithful`), or a name in
    `BRACKETED_BY_LANGUAGE`."""
    ocaml_operator = path.suffix in {".ml", ".mli"} and OCAML_OPERATOR.fullmatch(name) is not None
    lean_instance = path.suffix == ".lean" and raw_kind == "instance"
    by_language = (form := BRACKETED_BY_LANGUAGE.get(path.suffix)) is not None
    return (
        ocaml_operator
        or lean_instance
        or path.suffix == ".css"
        or (by_language and form.fullmatch(name) is not None)
    )


def _symbol_problems(path: Path, s: dict[str, Any], lines: list[str]) -> list[Problem]:
    name, line, col = str(s["name"]), int(s["name_line"]), int(s["name_column"])
    where = f"{path}:{line}:{col} {s['raw_kind']} {name!r}"
    bracketed = name[:1] in "({[" and not _bracketed_by_design(path, name, str(s["raw_kind"]))
    if "\n" in name or bracketed:
        return [Problem(path.suffix, "bad-name", where)]
    if name == "exports" and s["raw_kind"] == "module":
        return []  # ast-grep's own name for an `export { ... }` clause
    text = lines[line - 1] if 0 < line <= len(lines) else ""
    problems: list[Problem] = []
    if not _name_at(name, text[col - 1 :]):
        problems.append(Problem(path.suffix, "position", f"{where} | {text.strip()[:70]}"))
    if not s["span"]["start"] <= line <= s["span"]["end"]:
        problems.append(Problem(path.suffix, "span", f"{where} span {s['span']}"))
    return problems


def _name_at(name: str, at: str) -> bool:
    """Whether the text from the name's column starts with the name or its last component.

    A CSS selector list is named in full but written over several lines, so only
    its first selector is on the name line; an at-rule prelude may span lines too.
    """
    if ", " in name and at.startswith(name.split(", ", 1)[0]):
        return True
    # A CSS at-rule prelude is named with its whitespace runs collapsed, and may
    # go on past the name line.
    collapsed = " ".join(at.split())
    if " " in name and collapsed and (collapsed.startswith(name) or name.startswith(collapsed)):
        return True
    bare = without_template_args(name)
    last = bare.replace("::", "\0").replace(".", "\0").rsplit("\0", 1)[-1]
    return not last or any(at.startswith(n) for n in (last, bare, name))


def _cg(*args: str) -> subprocess.CompletedProcess[str]:
    """Run this checkout's `cg` (not whichever is on PATH), giving up after `CG_TIMEOUT_S`."""
    argv = [sys.executable, "-m", "codegrep.cli", *args]
    try:
        return subprocess.run(  # noqa: S603 -- argv list, no shell
            argv, capture_output=True, text=True, timeout=CG_TIMEOUT_S, check=False
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, "", f"timed out after {CG_TIMEOUT_S}s")


def _outline_records(path: Path) -> list[dict[str, Any]] | Problem:
    """`cg outline --json` of `path`, or the problem that stopped it."""
    proc = _cg("outline", "--json", str(path))
    if proc.returncode not in (0, 1):
        return Problem(path.suffix, "error", f"{path}: exit {proc.returncode} {proc.stderr[:160]}")
    try:
        records: list[dict[str, Any]] = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return Problem(path.suffix, "no-json", f"{path}: {proc.stderr.strip()[:120]}")
    return records


def _show_problems(path: Path, records: list[dict[str, Any]]) -> list[Problem]:
    """`cg show FILE@name` for the first three plain top-level names, each of which must resolve."""
    tops = [s for rec in records for s in rec["symbols"] if not s.get("is_import")][:3]
    names = [n for s in tops if not _skip_show(n := str(s["name"]))]
    return [
        Problem(path.suffix, "show-fails", f"{path}@{name}: {shown.stderr.strip()[:150]}")
        for name in names
        if (shown := _cg("show", f"{path}@{name}")).returncode != 0
    ]


def _skip_show(name: str) -> bool:
    return name == "exports" or name[:1] in "[{(" or " " in name


def check(path: Path) -> list[Problem]:
    records = _outline_records(path)
    if isinstance(records, Problem):
        return [records]
    lines = list(read_lines(path))
    symbol_problems = [
        p
        for rec in records
        for s in _walk(rec["symbols"])
        for p in _symbol_problems(path, s, lines)
    ]
    return symbol_problems + _show_problems(path, records)


def main() -> None:
    root = Path(sys.argv[1])
    per_ext = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 7
    files = sample(root, per_ext, seed)
    with ThreadPoolExecutor(16) as pool:
        problems = [p for ps in pool.map(check, files) for p in ps]
    sys.stdout.write(f"files {len(files)} by ext {dict(Counter(f.suffix for f in files))}\n")
    sys.stdout.write(f"problems {dict(Counter((p.ext, p.check) for p in problems))}\n")
    shown: Counter[tuple[str, str]] = Counter()
    for p in problems:
        if shown[(p.ext, p.check)] < 5:
            shown[(p.ext, p.check)] += 1
            sys.stdout.write(f"[{p.ext} {p.check}] {p.detail}\n")


if __name__ == "__main__":
    main()
