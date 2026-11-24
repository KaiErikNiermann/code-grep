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

import os
from pathlib import Path
from typing import Final


class PathNotFoundError(RuntimeError):
    """Raised when a requested path does not exist, or cannot be read."""


def check_paths(paths: tuple[str, ...]) -> None:
    # An empty argument usually means an unset shell variable (`cg outline $f`
    # with f unset). Path("") resolves to ".", so without this it would silently
    # search the whole tree instead of reporting the mistake.
    if any(not p.strip() for p in paths):
        raise PathNotFoundError("empty path argument (an unset shell variable?)")
    missing = [p for p in paths if not Path(p).exists()]
    if missing:
        raise PathNotFoundError(f"no such path: {', '.join(missing)}")
    # ast-grep skips an unreadable file without a word and exits as for "no match",
    # so `cg ast` read one as "no matches" and `cg outline` as an unknown language.
    unreadable = [p for p in paths if not os.access(p, _NEEDED_ACCESS[Path(p).is_dir()])]
    if unreadable:
        raise PathNotFoundError(f"cannot read: {', '.join(unreadable)} (permission denied)")


# A file is read; a directory is listed and entered.
_NEEDED_ACCESS: Final = {False: os.R_OK, True: os.R_OK | os.X_OK}
