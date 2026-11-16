"""Files cg derives from its own data and keeps in the user cache.

A cached file is named by a hash of its content, so an edited source gets a new
file instead of a stale one, and it is written to a temporary name first, so a
concurrent run never reads half of it.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Callable
from pathlib import Path


def cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "codegrep"


def cached_file(stem: str, suffix: str, digest: str, write: Callable[[Path], None]) -> Path:
    """`<stem>-<digest[:16]><suffix>` in the cache, produced by `write(path)` if absent."""
    target = cache_dir() / f"{stem}-{digest[:16]}{suffix}"
    if not target.is_file():
        cache_dir().mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=cache_dir(), suffix=".tmp", delete=False) as fh:
            temporary = Path(fh.name)
        try:
            write(temporary)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    return target


def cached_text(stem: str, suffix: str, text: str) -> Path:
    """A cached file holding `text`, named by its hash."""

    def write(path: Path) -> None:
        path.write_text(text)

    return cached_file(stem, suffix, text_digest(text), write)


def text_digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
