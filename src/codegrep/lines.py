"""A source file's lines, numbered the way ast-grep, ripgrep and tree-sitter number them.

All three start a new line at `\n` only. `str.splitlines` also breaks at a form
feed, `\v`, `\x1c`-`\x1e`, `\x85`, U+2028 and U+2029, and `Path.read_text`
turns a lone `\r` into a line break, so a file with one form feed (GNU-style C
puts one between pages) printed every later definition one line early.
"""

from __future__ import annotations

import functools
from pathlib import Path

BOM = b"\xef\xbb\xbf"


def bom_columns(file: str) -> int:
    """The columns a UTF-8 byte order mark takes at the start of `file`'s first line:
    1 when it has one, which a tool that counts it adds to every column there."""
    return 1 if _starts_with_bom(file) else 0


@functools.lru_cache(maxsize=512)
def _starts_with_bom(file: str) -> bool:
    try:
        with Path(file).open("rb") as f:
            return f.read(3) == BOM
    except OSError:
        return False


def split_lines(source: bytes) -> tuple[str, ...]:
    """`source` split at `\\n`, each line decoded and without its `\\r`.

    A final line ending does not start another line, as `splitlines` has it, and
    a UTF-8 byte order mark is not part of the first line: editors and language
    servers drop it, so a column counted with it is one past theirs.
    """
    raw = source.removeprefix(BOM).split(b"\n")
    if raw and not raw[-1]:
        raw.pop()
    return tuple(r.decode("utf-8", errors="replace").removesuffix("\r") for r in raw)


def characters(prefix: bytes) -> int:
    """The characters in `prefix`, the UTF-8 bytes of a line before a column.

    tree-sitter and ripgrep count a column in bytes, ast-grep and editors in
    characters, so a column after an `é` differed by one between `cg` commands.
    """
    return len(prefix.decode("utf-8", errors="replace"))


def split_keeping_ends(text: str) -> list[str]:
    """`text` split after each `\n`, every line keeping its ending, as
    `str.splitlines(keepends=True)` would without its extra line breaks."""
    parts = text.split("\n")
    out = [part + "\n" for part in parts[:-1]]
    return [*out, parts[-1]] if parts[-1] else out


def read_lines(path: str | Path) -> tuple[str, ...]:
    """The lines of the file at `path`, as `split_lines` splits them."""
    return split_lines(Path(path).read_bytes())


@functools.lru_cache(maxsize=512)
def cached_lines(file: str) -> tuple[str, ...]:
    """`read_lines(file)`, remembered for the last 512 files, and `()` for one that
    cannot be read: for annotating many hits in the same few files."""
    try:
        return read_lines(file)
    except OSError:
        return ()


def blank(text: str) -> str:
    """`text` with every character but `\\r` and `\\n` as spaces, one per UTF-8 byte.

    A rewrite parsed in place of a file must keep its lines and its byte offsets,
    which the passes that read the file's bytes at ast-grep's offsets rely on: a
    BOM or an `é` blanked to one space moved every later offset, and names
    declared after the first were read short (`fa` for `far`).
    """
    return "".join(
        c if c in "\r\n" else " " * len(c.encode("utf-8", "surrogatepass")) for c in text
    )
