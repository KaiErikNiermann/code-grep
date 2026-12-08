"""The C-family rewrites keep every line where it was."""

from __future__ import annotations

from pathlib import Path

import pytest

from codegrep import astgrep

pytestmark = pytest.mark.usefixtures("has_ast_grep")


def _members(tmp_path: Path, name: str, text: str) -> list[tuple[int, int, str]]:
    path = tmp_path / name
    path.write_text(text)
    (o,) = astgrep.outline((str(path),))
    return [(m.name_line, m.name_column, m.name) for s in o.symbols for m in s.members]


def test_blanking_extern_c_keeps_every_line(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From codon's runtime/lib.h: the blank spanned two newlines, and every
    # member below it was reported two lines early.
    text = '#define SEQ_FUNC extern "C"\n\ntypedef int seq_int_t;\n\nstruct S {\n  int *ptr;\n};\n'
    assert _members(tmp_path, "lib.h", text) == [(6, 8, "ptr")]
