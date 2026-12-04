"""Results come in one order every run: by path argument, then file path (TASK-14)."""

from __future__ import annotations

from pathlib import Path

import pytest

from codegrep import astgrep, order, search
from codegrep.models import Hit
from codegrep.search import SearchOptions

# Enough files that ast-grep's and ripgrep's parallel walks finish out of order:
# with 245 files every one of three runs came back in a different order.
N_FILES = 120


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    for i in range(N_FILES):
        sub = tmp_path / f"d{i % 7}"
        sub.mkdir(exist_ok=True)
        (sub / f"m{i:03}.py").write_text(
            f"def f{i}():\n    return {i}\n\n\ndef g{i}():\n    pass\n"
        )
    return tmp_path


def _sorted_files(tree: Path) -> list[str]:
    return sorted(str(p) for p in tree.rglob("*.py"))


def test_directory_outline_is_sorted_by_path(tree: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    runs = [[o.file for o in astgrep.outline((str(tree),))] for _ in range(3)]
    assert runs[0] == _sorted_files(tree)
    assert runs[1] == runs[0]
    assert runs[2] == runs[0]


def test_files_named_explicitly_keep_the_order_they_were_given(
    tree: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    later, earlier = _sorted_files(tree)[-1], _sorted_files(tree)[0]
    assert [o.file for o in astgrep.outline((later, earlier))] == [later, earlier]


def test_find_hits_are_sorted_by_file_then_line(tree: Path, has_rg: bool) -> None:
    if not has_rg:
        pytest.skip("ripgrep not installed")
    runs = [search.raw_hits("def ", (str(tree),), SearchOptions()) for _ in range(3)]
    positions = [(h.file, h.line) for h in runs[0]]
    assert positions == sorted(positions)
    assert len(positions) == 2 * N_FILES
    assert runs[1] == runs[0]
    assert runs[2] == runs[0]


def test_ast_hits_are_sorted_by_file_then_line(tree: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    runs = [astgrep.search("def $F(): $$$B", (str(tree),), lang="python") for _ in range(3)]
    positions = [(h.file, h.line) for h in runs[0]]
    assert positions == sorted(positions)
    assert len(positions) == 2 * N_FILES
    assert runs[1] == runs[0]


def test_a_file_under_no_argument_sorts_last() -> None:
    hits = (Hit("elsewhere/x.py", 1, 1, ""), Hit("b/y.py", 1, 1, ""), Hit("a/z.py", 2, 1, ""))
    ordered = order.hits(hits, ("a", "./b/"))
    assert [h.file for h in ordered] == ["a/z.py", "b/y.py", "elsewhere/x.py"]


def test_the_first_argument_that_contains_a_file_wins() -> None:
    key = order.file_key(("src/codegrep", "src"))
    assert key("src/codegrep/a.py")[0] == 0
    assert key("src/other.py")[0] == 1
