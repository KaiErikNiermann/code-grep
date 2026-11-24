"""End-to-end CLI behaviour through Typer's runner."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from codegrep.cli import app, run

runner = CliRunner()


def _need(flag: bool, name: str) -> None:
    if not flag:
        pytest.skip(f"{name} not installed")


class TestOutlineCmd:
    def test_lists_symbols(self, py_file: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        res = runner.invoke(app, ["outline", str(py_file)])
        assert res.exit_code == 0
        assert "Greeter" in res.stdout
        assert "free_function" in res.stdout

    def test_shell_functions_are_listed(self, tmp_path: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        script = tmp_path / "run.sh"
        script.write_text("say() { echo hi; }\nfunction stage_lint {\n  say\n}\n")
        res = runner.invoke(app, ["outline", str(script)])
        assert res.exit_code == 0
        assert "say" in res.stdout
        assert "stage_lint" in res.stdout
        assert "no symbols" not in res.stdout

    def test_kind_filter(self, py_file: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        res = runner.invoke(app, ["outline", str(py_file), "--kind", "class"])
        assert res.exit_code == 0
        assert "Greeter" in res.stdout
        assert "free_function" not in res.stdout

    def test_json_is_machine_readable(self, py_file: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        res = runner.invoke(app, ["outline", str(py_file), "--json"])
        assert res.exit_code == 0
        data = json.loads(res.stdout)
        assert any(s["name"] == "Greeter" for s in data[0]["symbols"])


class TestShowCmd:
    def test_by_symbol(self, py_file: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        res = runner.invoke(app, ["show", f"{py_file}@free_function", "--no-numbers"])
        assert res.exit_code == 0
        assert "def free_function" in res.stdout
        assert "TRAILING" not in res.stdout

    def test_missing_symbol_exits_nonzero_with_a_useful_message(
        self, py_file: Path, has_ast_grep: bool
    ) -> None:
        _need(has_ast_grep, "ast-grep")
        res = runner.invoke(app, ["show", f"{py_file}@nope"])
        assert res.exit_code != 0

    def test_numbers_are_absolute_file_lines(self, py_file: Path, has_ast_grep: bool) -> None:
        _need(has_ast_grep, "ast-grep")
        res = runner.invoke(app, ["show", f"{py_file}@free_function"])
        expected = next(
            i
            for i, ln in enumerate(py_file.read_text().splitlines(), 1)
            if ln.startswith("def free_function")
        )
        assert f"{expected}|" in res.stdout


class TestFindCmd:
    def test_reports_enclosing_symbol(self, tree: Path, has_rg: bool, has_ast_grep: bool) -> None:
        _need(has_rg, "rg")
        _need(has_ast_grep, "ast-grep")
        res = runner.invoke(app, ["find", "joined", str(tree)])
        assert res.exit_code == 0
        assert "greet" in res.stdout

    def test_no_match_exits_one(self, tree: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        res = runner.invoke(app, ["find", "zzz_absent", str(tree)])
        assert res.exit_code == 1

    def test_context_flags_merge_overlapping_windows(self, tmp_path: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        f = tmp_path / "ctx.py"
        f.write_text("".join(f"line{n}\n" for n in range(1, 21)))
        res = runner.invoke(app, ["find", "line(4|6|15)$", str(f), "-C", "1", "--bare"])
        assert res.exit_code == 0
        shown = [ln.split()[0].split(":")[0] for ln in res.stdout.splitlines()[1:-1]]
        # 5 sits in both windows but prints once; the jump to 14 is marked.
        assert shown == ["3", "4", "5", "6", "7", "--", "14", "15", "16"]

    def test_explicit_side_overrides_context(self, tmp_path: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        f = tmp_path / "ctx.py"
        f.write_text("".join(f"line{n}\n" for n in range(1, 11)))
        res = runner.invoke(app, ["find", "line5", str(f), "-C", "2", "-A", "0", "--json"])
        (hit,) = json.loads(res.stdout)
        assert ([c["line"] for c in hit["before"]], hit["after"]) == ([3, 4], [])

    def test_type_is_an_alias_for_lang(self, tree: Path, has_rg: bool) -> None:
        _need(has_rg, "rg")
        by_type = runner.invoke(app, ["find", "free_function", str(tree), "-t", "python", "--bare"])
        by_lang = runner.invoke(app, ["find", "free_function", str(tree), "-l", "python", "--bare"])
        assert by_type.exit_code == 0
        assert "notes.md" not in by_type.stdout
        assert by_type.stdout == by_lang.stdout

    def test_a_mapped_language_scopes_to_its_files(self, tree: Path, has_rg: bool) -> None:
        # `--lang css` once filtered nothing: find's own copy of the extension table
        # had no css, and a language without globs searched every file.
        _need(has_rg, "rg")
        res = runner.invoke(app, ["find", "free_function", str(tree), "--lang", "css", "--bare"])
        assert (res.exit_code, res.stdout.strip()) == (1, "no matches")

    def test_an_unknown_language_exits_two_and_names_the_known_ones(
        self,
        tree: Path,
        has_rg: bool,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _need(has_rg, "rg")
        monkeypatch.setattr(sys, "argv", ["cg", "find", "free_function", str(tree), "-t", "py"])
        with pytest.raises(SystemExit) as exc:
            run()
        assert exc.value.code == 2
        assert "unknown --lang 'py'; known: bash, c," in capsys.readouterr().err


class TestRegexFlavourHint:
    def test_empty_result_from_a_bre_pattern_is_explained(
        self, tree: Path, has_rg: bool, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _need(has_rg, "rg")
        monkey_argv = ["cg", "find", r"free_function\|other", str(tree)]
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(sys, "argv", monkey_argv)
            with pytest.raises(SystemExit):
                run()
        captured = capsys.readouterr()
        assert "no matches" in captured.out
        # The hint goes to stderr so it cannot corrupt a piped or --json result.
        assert "Rust regex" in captured.err

    def test_no_hint_when_the_pattern_is_already_ere(
        self, tree: Path, has_rg: bool, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _need(has_rg, "rg")
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(sys, "argv", ["cg", "find", "zzz_absent|also_absent", str(tree)])
            with pytest.raises(SystemExit):
                run()
        assert capsys.readouterr().err == ""


class TestFailLoudPaths:
    """A path typo must read as an error in every subcommand, never as "no matches".

    `cg find PAT src/detector/` when the real directory is `detectors/` is the
    realistic shape: an empty result there is indistinguishable from "this
    symbol is not used here", which is the conclusion the search was for.
    """

    @pytest.mark.parametrize(
        "args",
        [
            ["find", "joined", "{missing}"],
            ["find", "joined", "{missing}/x.py"],
            ["outline", "{missing}"],
            ["ast", "$X.foo()", "{missing}", "--lang", "python"],
        ],
    )
    def test_missing_path_exits_two_and_says_so(
        self,
        args: list[str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        missing = str(tmp_path / "nope")
        monkeypatch.setattr(sys, "argv", ["cg", *(a.format(missing=missing) for a in args)])
        with pytest.raises(SystemExit) as exc:
            run()
        assert exc.value.code == 2
        assert "no such path" in capsys.readouterr().err

    def test_empty_path_argument_is_rejected(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # `cg find PAT $dir` with an unset dir would otherwise search the whole tree.
        monkeypatch.setattr(sys, "argv", ["cg", "find", "joined", ""])
        with pytest.raises(SystemExit) as exc:
            run()
        assert exc.value.code == 2
        assert "empty path" in capsys.readouterr().err


class TestErrorsCmd:
    def test_reads_stdin(self) -> None:
        res = runner.invoke(app, ["errors"], input="src/a.py:3:1: F401 `os` unused\n")
        assert res.exit_code == 1  # it reported an error (issue 35)
        assert "F401" in res.stdout

    def test_no_warnings_filter(self, tmp_path: Path) -> None:
        log = tmp_path / "l.log"
        log.write_text(
            "  /x/a.py:1:1 - warning: unused (reportUnusedImport)\n  /x/a.py:2:1 - error: bad\n"
        )
        res = runner.invoke(app, ["errors", str(log), "--no-warnings"])
        assert "warning" not in res.stdout.replace("0 warning(s)", "")
        assert "bad" in res.stdout

    def test_json_output(self) -> None:
        res = runner.invoke(app, ["errors", "--json"], input="src/a.py:3:1: F401 `os` unused\n")
        assert json.loads(res.stdout)[0]["code"] == "F401"

    # Known issue 35: exit 1 when an error is reported, 0 for warnings only or nothing.
    def test_exit_code_reflects_errors(self) -> None:
        rust_error = "error[E0308]: mismatched types\n  --> src/main.rs:5:9\n"
        rust_warning = "warning: unused variable\n  --> src/main.rs:5:9\n"
        assert runner.invoke(app, ["errors"], input=rust_error).exit_code == 1
        assert runner.invoke(app, ["errors", "--json"], input=rust_error).exit_code == 1
        assert runner.invoke(app, ["errors"], input=rust_warning).exit_code == 0
        assert runner.invoke(app, ["errors"], input="all good\n").exit_code == 0

    def test_dropping_warnings_does_not_change_an_error_exit(self) -> None:
        log = "warning: unused\n  --> src/a.rs:1:1\nerror: bad\n  --> src/a.rs:2:1\n"
        assert runner.invoke(app, ["errors", "--no-warnings"], input=log).exit_code == 1


def test_version_names_the_code_that_is_running() -> None:
    res = runner.invoke(app, ["--version"])
    assert res.exit_code == 0
    assert str(Path(__file__).resolve().parent.parent / "src" / "codegrep") in res.stdout


class TestRendering:
    def test_paths_are_shortened_relative_to_cwd(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from codegrep.render import shorten_path

        monkeypatch.chdir(tmp_path)
        (tmp_path / "pkg").mkdir()
        target = tmp_path / "pkg" / "a.py"
        target.write_text("x = 1\n")
        assert shorten_path(str(target)) == "pkg/a.py"

    def test_unrelated_absolute_path_is_left_alone(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from codegrep.render import shorten_path

        monkeypatch.chdir(tmp_path)
        assert shorten_path("/etc/hosts") == "/etc/hosts"

    def test_location_elision_keeps_the_line_and_column(self) -> None:
        # Truncating from the right would drop `:12:5`, which is the part a
        # follow-up `cg show` or LSP call actually needs.
        from codegrep.render import elide_left

        got = elide_left("a/very/deeply/nested/path/to/some/module/file.py:12:5", 20)
        assert got.endswith("file.py:12:5")
        assert got.startswith("...")
        assert len(got) == 20

    def test_short_location_is_padded_not_elided(self) -> None:
        from codegrep.render import elide_left

        assert elide_left("a.py:1:1", 20) == "a.py:1:1".ljust(20)
