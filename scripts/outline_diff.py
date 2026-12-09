"""Compare cg's outlines of a tree between two versions of cg.

Usage:
  poetry run python -m scripts.outline_diff dump OUT.json ROOT EXT...
  poetry run python -m scripts.outline_diff compare BEFORE.json AFTER.json
  poetry run python -m scripts.outline_diff recheck BEFORE.json AFTER.json OUT.json

`dump` outlines every file under ROOT with one of the extensions (the same
skipped directories and size limit as `outline_sweep`) and writes each file's
symbol signatures. Run it once per version: for the committed code, from a
worktree of it put first on the path (`PYTHONPATH=WORKTREE/src`). `compare`
prints how many files changed, the symbols lost and gained, and up to 20
changed files with their differences, so a rewrite of the parse can be measured
on real code before it is kept. `recheck` outlines again, with the code as it is
now, only the files whose outlines differ between two dumps, and writes AFTER
with those replaced to OUT: a quick second round after a fix to the change.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts.outline_sweep import MAX_BYTES, SKIP_PARTS
from scripts.query_fuzz import Signature, signature

from codegrep import astgrep

Dump = dict[str, list[Signature]]


def _files(root: Path, exts: frozenset[str]) -> list[Path]:
    return sorted(
        p
        for p in root.rglob("*")
        if p.suffix in exts
        and not SKIP_PARTS & set(p.parts)
        and p.is_file()
        and p.stat().st_size < MAX_BYTES
    )


def _signatures(path: Path) -> tuple[str, list[Signature]]:
    try:
        return str(path), signature(astgrep.outline((str(path),))[0])
    except Exception as exc:  # noqa: BLE001 -- a crash is recorded as the file's result
        return str(path), [(f"crash: {exc!r}"[:200], "", 0, 0, 0, 0)]


def dump(out: Path, root: Path, exts: frozenset[str]) -> None:
    files = _files(root, exts)
    with ThreadPoolExecutor(8) as pool:
        result: Dump = dict(pool.map(_signatures, files))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result))
    sys.stdout.write(f"{len(files)} files, {sum(map(len, result.values()))} symbols -> {out}\n")


def _load(path: Path) -> Dump:
    raw: dict[str, list[list[str | int]]] = json.loads(path.read_text())
    return {
        f: [(str(a), str(b), int(c), int(d), int(e), int(g)) for a, b, c, d, e, g in s]
        for f, s in raw.items()
    }


def compare(before_path: Path, after_path: Path) -> None:
    before, after = _load(before_path), _load(after_path)
    changed: list[tuple[str, list[Signature], list[Signature]]] = []
    kinds: Counter[str] = Counter()
    for f in sorted(before.keys() & after.keys()):
        old, new = Counter(before[f]), Counter(after[f])
        if old != new:
            lost, gained = list((old - new).elements()), list((new - old).elements())
            changed.append((f, lost, gained))
            kinds.update(f"lost {s[1]}" for s in lost)
            kinds.update(f"gained {s[1]}" for s in gained)
    total = len(before.keys() & after.keys())
    sys.stdout.write(f"{total} files, {len(changed)} changed; {dict(kinds)}\n")
    for f, lost, gained in changed[:20]:
        sys.stdout.write(f"{f}\n  lost {lost[:4]}\n  gained {gained[:4]}\n")


def recheck(before_path: Path, after_path: Path, out: Path) -> None:
    before, after = _load(before_path), _load(after_path)
    changed = [
        Path(f) for f in before.keys() & after.keys() if Counter(before[f]) != Counter(after[f])
    ]
    with ThreadPoolExecutor(8) as pool:
        redone: Dump = dict(pool.map(_signatures, changed))
    out.write_text(json.dumps(after | redone))
    sys.stdout.write(f"{len(changed)} changed files outlined again -> {out}\n")


def main() -> None:
    match sys.argv[1:]:
        case ["dump", out, root, *exts] if exts:
            dump(Path(out), Path(root), frozenset(exts))
        case ["compare", before, after]:
            compare(Path(before), Path(after))
        case ["recheck", before, after, out]:
            recheck(Path(before), Path(after), Path(out))
        case _:
            sys.exit(__doc__)


if __name__ == "__main__":
    main()
