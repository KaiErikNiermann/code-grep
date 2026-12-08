"""Vendored tree-sitter grammars, compiled into a shared library on first use.

A plugin whose language ast-grep does not ship carries the grammar's generated
`parser.c` (and `scanner.c`, if it has one) and builds them with the first C
compiler on PATH. The library lands in cg's cache under a hash of the sources,
so an updated grammar is rebuilt rather than read stale. ast-grep loads it as a
custom language, and py-tree-sitter can load the same library through
`language()`.

Without a C compiler everything else keeps working, and the grammar reports why
it cannot be read.
"""

from __future__ import annotations

import ctypes
import functools
import hashlib
import shutil
import subprocess
from pathlib import Path
from typing import Final

from tree_sitter import Language

from codegrep.cachefile import cached_file

_COMPILERS: Final = ("cc", "gcc", "clang")
_BUILD_TIMEOUT_S: Final = 300
# The name py-tree-sitter checks on a language capsule.
_CAPSULE_NAME: Final = b"tree_sitter.Language"


class GrammarUnavailableError(RuntimeError):
    """A vendored grammar could not be built, so its files cannot be parsed."""


class VendoredGrammar:
    """The generated sources of one grammar, in `directory`."""

    def __init__(self, name: str, directory: Path) -> None:
        self.name = name
        self.directory = directory

    def _sources(self) -> tuple[Path, ...]:
        return tuple(
            self.directory / f for f in ("parser.c", "scanner.c") if (self.directory / f).is_file()
        )

    def _digest(self) -> str:
        digest = hashlib.sha256()
        for path in sorted(self.directory.rglob("*")):
            if path.is_file() and path.suffix in {".c", ".h"}:
                digest.update(path.relative_to(self.directory).as_posix().encode())
                digest.update(path.read_bytes())
        return digest.hexdigest()

    def _compile(self, output: Path) -> None:
        compiler = next((c for c in map(shutil.which, _COMPILERS) if c), None)
        if compiler is None:
            raise GrammarUnavailableError(
                f"{self.name} needs a C compiler (cc, gcc or clang) to build its grammar; "
                "none is on PATH"
            )
        command = [
            compiler, "-shared", "-fPIC", "-O2", "-std=c11", f"-I{self.directory}",
            *map(str, self._sources()), "-o", str(output),
        ]  # fmt: skip
        proc = subprocess.run(  # noqa: S603 -- argv list, no shell; the compiler comes from shutil.which
            command, capture_output=True, text=True, timeout=_BUILD_TIMEOUT_S, check=False
        )
        if proc.returncode != 0:
            raise GrammarUnavailableError(
                f"building the {self.name} grammar failed: {proc.stderr.strip()}"
            )

    @functools.cached_property
    def library(self) -> Path:
        """The compiled grammar, built into the cache on first use."""
        return cached_file(self.name, ".so", self._digest(), self._compile)

    @functools.cached_property
    def unavailable_reason(self) -> str | None:
        """Why the grammar cannot be built or loaded here, or None when it can."""
        try:
            _ = self.library
        except (GrammarUnavailableError, OSError, subprocess.SubprocessError) as exc:
            return str(exc)
        return None

    @functools.cached_property
    def language(self) -> Language:
        """The grammar for py-tree-sitter, from the same library ast-grep loads."""
        entry = getattr(ctypes.CDLL(str(self.library)), f"tree_sitter_{self.name}")
        entry.restype = ctypes.c_void_p
        new_capsule = ctypes.pythonapi.PyCapsule_New
        new_capsule.restype = ctypes.py_object
        new_capsule.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p)
        capsule: object = new_capsule(entry(), _CAPSULE_NAME, None)
        return Language(capsule)
