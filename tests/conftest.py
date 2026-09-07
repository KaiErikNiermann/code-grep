"""Shared fixtures: real source files on disk, since ast-grep parses paths."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

PY_SAMPLE = '''\
"""Module docstring."""
import os

CONST = 3


class Greeter:
    """A class."""

    prefix: str = "hi"

    def greet(self, name: str) -> str:
        joined = f"{self.prefix} {name}"
        return joined

    def shout(self, name: str) -> str:
        return self.greet(name).upper()


def free_function(a: int, b: int) -> int:
    total = a + b
    return total


TRAILING = os.sep
'''

RS_SAMPLE = """\
pub struct Point { pub x: i32 }

pub enum Shape { Circle, Square }

pub fn area(s: &Shape) -> i32 {
    match s {
        Shape::Circle => 3,
        Shape::Square => 4,
    }
}
"""


@pytest.fixture(scope="session")
def has_ast_grep() -> bool:
    return shutil.which("ast-grep") is not None


@pytest.fixture(scope="session")
def has_rg() -> bool:
    return shutil.which("rg") is not None


@pytest.fixture
def py_file(tmp_path: Path) -> Path:
    p = tmp_path / "sample.py"
    p.write_text(PY_SAMPLE)
    return p


@pytest.fixture
def rs_file(tmp_path: Path) -> Path:
    p = tmp_path / "sample.rs"
    p.write_text(RS_SAMPLE)
    return p


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    d = tmp_path / "tree"
    (d / "pkg").mkdir(parents=True)
    (d / "pkg" / "a.py").write_text(PY_SAMPLE)
    (d / "pkg" / "b.py").write_text("def other() -> None:\n    pass\n")
    (d / "notes.md").write_text("free_function is mentioned here in prose\n")
    return d
