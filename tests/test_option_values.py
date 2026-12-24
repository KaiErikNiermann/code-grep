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


@pytest.mark.parametrize(
    ("kind", "listed", "left_out"),
    [
        ("method", ["A", "m"], ["x", "f"]),
        ("field", ["A", "x"], ["m", "f"]),
        ("class", ["A"], ["x", "m", "f"]),
        ("function", ["f"], ["A", "x", "m"]),
    ],
)
def test_outline_kind_reaches_members(
    kind: str,
    listed: list[str],
    left_out: list[str],
    tmp_path: Path,
    has_ast_grep: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    f = tmp_path / "k.py"
    f.write_text("class A:\n    x: int = 0\n    def m(self):\n        pass\n\ndef f():\n    pass\n")
    code, out, _ = _cg(["outline", str(f), "-k", kind, "--json"], monkeypatch, capsys)
    assert code == 0
    assert all(f'"name": "{n}"' in out for n in listed)
    assert not any(f'"name": "{n}"' in out for n in left_out)


def test_directory_outline_says_it_has_no_methods(
    tmp_path: Path,
    has_ast_grep: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    (tmp_path / "k.py").write_text("class A:\n    def m(self):\n        pass\n")
    _, _, err = _cg(["outline", str(tmp_path), "-k", "method"], monkeypatch, capsys)
    assert "top-level items only" in err
    _, _, err = _cg(["outline", str(tmp_path), "-k", "class"], monkeypatch, capsys)
    assert "hint" not in err


@pytest.mark.parametrize("name", ["nope.log", "."])
def test_errors_refuses_what_is_not_a_log_file(
    name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, _, err = _cg(["errors", str(tmp_path / name)], monkeypatch, capsys)
    assert code == 2
    assert "Traceback" not in err


@pytest.mark.parametrize(("body", "lines"), [(5, 6), (600, 2 * 41)])
def test_errors_context_prints_bounded_excerpts_once(
    body: int,
    lines: int,
    tmp_path: Path,
    has_ast_grep: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Two diagnostics in one short function show it once; in a long one, a window each."""
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    src = tmp_path / "c.py"
    src.write_text("def big():\n" + "".join(f"    v{i} = {i}\n" for i in range(body)))
    second = 300 if body > 100 else 4
    first = 30 if body > 100 else 3
    log = tmp_path / "log.txt"
    log.write_text(f"{src}:{first}:5: error: a\n{src}:{second}:5: error: b\n")
    _, out, _ = _cg(["errors", str(log), "--context"], monkeypatch, capsys)
    assert sum("| " in line for line in out.splitlines()) == lines


@pytest.mark.parametrize(
    ("args", "option"), [(["find", "x", "-q"], "--quiet"), (["errors", "--context"], "--context")]
)
def test_an_option_json_ignores_is_named(
    args: list[str],
    option: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    f = tmp_path / "a.txt"
    f.write_text("x\n")
    _, _, err = _cg([*args, str(f), "--json"], monkeypatch, capsys)
    assert f"{option} has no effect" in err
    _, _, err = _cg([args[0], *args[1:-1], str(f), "--json"], monkeypatch, capsys)
    assert "no effect" not in err


@pytest.mark.parametrize(
    "args", [["outline"], ["show"], ["ast", "x"], ["find", "x"]], ids=lambda a: a[0]
)
def test_an_unknown_language_is_named_the_same_way_everywhere(
    args: list[str],
    tmp_path: Path,
    has_ast_grep: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    f = tmp_path / "a.py"
    f.write_text("x = 1\n")
    code, _, err = _cg([*args, str(f), "--lang", "nope"], monkeypatch, capsys)
    assert code == 2
    assert "unknown --lang 'nope'; known: " in err
    assert "outline-rules" not in err


@pytest.mark.parametrize("severity", ["error", "warning"])
def test_errors_reads_a_diagnostic_without_a_column(
    severity: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    log = tmp_path / "log.txt"
    log.write_text(f"x.c:5: {severity}: boom\n")
    code, out, _ = _cg(["errors", str(log), "--json"], monkeypatch, capsys)
    assert '"line": 5' in out
    assert '"column": null' in out
    assert code == (1 if severity == "error" else 0)


@pytest.mark.parametrize("command", [["outline"], ["show"], ["ast", "x = 1"], ["find", "x"]])
def test_a_language_alias_works_in_every_command(
    command: list[str],
    tmp_path: Path,
    has_ast_grep: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    f = tmp_path / "a.py"
    f.write_text("x = 1\n")
    code, _, err = _cg([*command, str(f), "--lang", "py"], monkeypatch, capsys)
    assert (code, err) == (0, "")
