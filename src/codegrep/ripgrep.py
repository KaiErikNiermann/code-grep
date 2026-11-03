"""The `rg` binary, kept apart from `search` so modules it imports can run it too."""

from __future__ import annotations

import shutil


class RipgrepUnavailableError(RuntimeError):
    """Raised when the `rg` binary is not on PATH."""


def binary() -> str:
    found = shutil.which("rg")
    if found is None:
        raise RipgrepUnavailableError(
            "ripgrep (`rg`) is not on PATH. Install it: `pacman -S ripgrep`."
        )
    return found
