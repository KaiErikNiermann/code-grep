"""Every option value `cg` accepts either does what it says or is refused (TASK-71 to 77)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from codegrep.cli import run


def _cg(
    args: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> tuple[int, str, str]:
    monkeypatch.setattr(sys, "argv", ["cg", *args])
    with pytest.raises(SystemExit) as exit_info:
        run()
    out, err = capsys.readouterr()
    return int(exit_info.value.code or 0), out, err


@pytest.mark.parametrize("flag", ["-C", "-w"])
def test_show_refuses_a_negative_line_count(
    flag: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    f = tmp_path / "a.py"
    f.write_text("x = 1\n")
    code, out, err = _cg(["show", f"{f}:1", flag, "-1"], monkeypatch, capsys)
    assert (code, out) == (2, "")
    assert "Invalid value for" in err
    code, out, _ = _cg(["show", f"{f}:1", flag, "0"], monkeypatch, capsys)
    assert code == 0
    assert "x = 1" in out
