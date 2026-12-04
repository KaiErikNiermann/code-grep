"""The one order results are printed in: by the path argument, then by file path.

ast-grep and ripgrep walk directories on several threads and report files in
whatever order they finish, so the same `cg outline DIR`, `cg find` or `cg ast`
printed files in a different order on each run (three runs over 245 compix
files gave three orders for each command). Every result list goes through
`by_argument` before it is returned.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from pathlib import PurePath
from typing import Protocol

from codegrep.models import Hit


class _HasLocation(Protocol):
    @property
    def file(self) -> str: ...


def file_key(paths: tuple[str, ...]) -> Callable[[str], tuple[int, tuple[str, ...]]]:
    """Sort key of a reported file: the first argument that names or contains it,
    then its path parts. A file under no argument sorts last."""
    roots = [PurePath(os.path.normpath(p)) for p in paths]

    def key(file: str) -> tuple[int, tuple[str, ...]]:
        path = PurePath(os.path.normpath(file))
        index = next(
            (i for i, root in enumerate(roots) if path == root or path.is_relative_to(root)),
            len(roots),
        )
        return index, path.parts

    return key


def by_argument[T: _HasLocation](
    items: Iterable[T], paths: tuple[str, ...], position: Callable[[T], tuple[int, int]]
) -> tuple[T, ...]:
    """`items` in argument order, then file path, then `position(item)`.

    The sort is stable, so items at the same position keep the order they came in.
    """
    key = file_key(paths)
    return tuple(sorted(items, key=lambda item: (key(item.file), position(item))))


def hits(items: Iterable[Hit], paths: tuple[str, ...]) -> tuple[Hit, ...]:
    """Search hits in argument order, then file path, line and column."""
    return by_argument(items, paths, lambda hit: (hit.line, hit.column))
