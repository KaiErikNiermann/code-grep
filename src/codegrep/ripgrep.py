"""The `rg` binary: locating it, and listing the files a directory walk would visit.

Kept apart from `search` so that `astgrep` can list files the way ripgrep does
(honouring `.gitignore`, skipping hidden paths) without importing the module
that imports it.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import Final

TIMEOUT_S: Final = 120


class RipgrepUnavailableError(RuntimeError):
    """Raised when the `rg` binary is not on PATH."""


def binary() -> str:
    found = shutil.which("rg")
    if found is None:
        raise RipgrepUnavailableError(
            "ripgrep (`rg`) is not on PATH. Install it: `pacman -S ripgrep`."
        )
    return found


def files(dirs: tuple[str, ...], globs: tuple[str, ...]) -> tuple[str, ...]:
    """Files under `dirs` matching any of `globs`, sorted, as `rg --files` walks them."""
    if not dirs:
        return ()
    proc = subprocess.run(  # noqa: S603 -- argv list, no shell; the binary comes from shutil.which
        [binary(), "--files", "--sort", "path", *(f"--glob={g}" for g in globs), "--", *dirs],
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        check=False,
    )
    # rg exits 1 when nothing matched; 2 with output means some paths were unreadable.
    if proc.returncode not in (0, 1) and not proc.stdout:
        raise RuntimeError(f"rg --files failed: {proc.stderr.strip()}")
    return tuple(proc.stdout.splitlines())
