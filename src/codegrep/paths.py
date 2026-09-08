"""Path validation shared by every subcommand.

Both back ends fail quietly on a path that does not exist: `ast-grep` prints
`No such file or directory` to stderr but still exits 0, and `ripgrep` exits 2
while still emitting a well-formed (empty) JSON summary on stdout. Either way a
typo'd path is indistinguishable from a genuine empty result unless it is
checked up front -- and "this symbol is not used here" is exactly the conclusion
someone is reaching for when they scope a search to a directory.

Checking here rather than per-subcommand keeps that guarantee uniform: every
`cg` command fails with the same message and the same exit code.
"""

from __future__ import annotations

from pathlib import Path


class PathNotFoundError(RuntimeError):
    """Raised when a requested path does not exist."""


def check_paths(paths: tuple[str, ...]) -> None:
    # An empty argument usually means an unset shell variable (`cg outline $f`
    # with f unset). Path("") resolves to ".", so without this it would silently
    # search the whole tree instead of reporting the mistake.
    if any(not p.strip() for p in paths):
        raise PathNotFoundError("empty path argument (an unset shell variable?)")
    missing = [p for p in paths if not Path(p).exists()]
    if missing:
        raise PathNotFoundError(f"no such path: {', '.join(missing)}")
