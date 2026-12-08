"""Edits that change nothing a reader cares about leave every fixture's outline as it was.

The edits are `scripts.query_fuzz.VARIANTS` (CRLF line ends, a BOM, trailing
whitespace, lines added above, no final newline). Over real checkouts that script
found outlines that lost symbols under each of the first three.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.outline_sweep import EXTS
from scripts.query_fuzz import variant_problems

from codegrep import astgrep

pytestmark = pytest.mark.usefixtures("has_ast_grep")

FIXTURES = Path(__file__).parent / "fixtures"
FILES = sorted(p for p in FIXTURES.rglob("*") if p.is_file() and p.suffix in EXTS)


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(FIXTURES)))
def test_fixture_outline_survives_neutral_edits(
    path: Path, tmp_path: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    (outline,) = astgrep.outline((str(path),))
    assert [p.detail for p in variant_problems(path, outline, tmp_path)] == []
