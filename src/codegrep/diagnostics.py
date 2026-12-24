"""Normalise compiler / linter / test output into one diagnostic shape.

Nearly half of all `grep` invocations in the session logs (7,376 of 15,429) were
not searching code at all -- they were filtering a build log down to the few
lines that mattered (`^error`, `error TS`, `test result: ok`, `npm notice`).
Those hand-written filters are rewritten per toolchain, per session, and are
silently wrong when a message wraps onto a second line or a location sits on the
*next* line (rustc's `-->`).

This module replaces them with real per-toolchain parsers. Every parser is a
pure `str -> tuple[Diagnostic, ...]`, so each is directly testable against a
captured fixture.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from itertools import pairwise
from typing import Final
from urllib.parse import unquote, urlparse

from rich.text import Text

from codegrep.models import Diagnostic, Severity

# A file path at the start of a (stripped) line: it may hold spaces, and a
# Windows drive letter is the one colon it may contain. The tool's own
# `:line:col` after it is what ends the path, so the match is lazy.
_FILE: Final = r"(?P<file>(?:[A-Za-z]:)?[^:]+?)"

Parser = Callable[[str], tuple[Diagnostic, ...]]

_SEV: Final[dict[str, Severity]] = {
    "error": Severity.ERROR,
    "err": Severity.ERROR,
    "fatal": Severity.ERROR,
    "warning": Severity.WARNING,
    "warn": Severity.WARNING,
    "note": Severity.NOTE,
    "info": Severity.NOTE,
    "help": Severity.NOTE,
    "alert": Severity.WARNING,
}


def _sev(word: str) -> Severity:
    return _SEV.get(word.strip().lower(), Severity.ERROR)


def _unlocated(
    tool: str, file: str | None, msg: str, severity: Severity = Severity.ERROR
) -> Diagnostic:
    """A diagnostic with no line: a tool's own failure, or one naming only a file.

    These are what a parser that only knows `file:line:col` drops, so a build
    that failed before reaching any source line reads as clean.
    """
    return Diagnostic(
        tool=tool, severity=severity, file=file, line=None, column=None, code=None, message=msg
    )


def _uri_path(uri: str) -> str:
    """`file:///a/b%20c.py` -> `/a/b c.py`; anything else unchanged."""
    parsed = urlparse(uri)
    return unquote(parsed.path) if parsed.scheme == "file" else uri


# --- rustc / cargo -----------------------------------------------------------
# `error[E0308]: mismatched types` followed by `  --> src/main.rs:5:9`. The
# location is on the *following* line, which is exactly what a `grep '^error'`
# throws away -- the single most common filter in the logs (501 occurrences).
_RUSTC_HEAD: Final = re.compile(r"^(?P<sev>error|warning)(?:\[(?P<code>[A-Z]\d+)\])?: (?P<msg>.*)$")
_RUSTC_LOC: Final = re.compile(rf"^\s*--> {_FILE}:(?P<line>\d+):(?P<col>\d+)")
# cargo's own closing lines, which restate diagnostics already reported. The
# `test failed, to rerun pass --lib` line is matched by substring instead, since
# it starts with `test` or `doctest`.
_RUSTC_SUMMARIES: Final = ("could not compile", "aborting due to")
_LEAN_IN_MSG: Final = re.compile(r"^[^:]+?\.lean:")


def parse_rustc(text: str) -> tuple[Diagnostic, ...]:
    """Compiler diagnostics, then test panics, then failed tests that did not panic."""
    lines = text.splitlines()
    panics = _rust_panics(lines)
    panicked = {d.code for d in panics}
    returned = _rust_test_errors(lines)
    failed = tuple(
        _rust_diag(None, None, None, name, returned.get(name, "test failed"))
        for name in _rust_failed_tests(lines)
        if name not in panicked
    )
    return (*_rustc_compiler(lines), *panics, *failed)


def _rust_diag(
    file: str | None, line: int | None, col: int | None, code: str | None, msg: str
) -> Diagnostic:
    return Diagnostic(
        tool="cargo",
        severity=Severity.ERROR,
        file=file,
        line=line,
        column=col,
        code=code,
        message=msg,
    )


# A panic names its thread, which libtest names after the test; Rust 1.9x adds
# the thread id in parentheses. Since 1.73 the location ends the line and the
# message follows on the next lines; before it, the quoted message came first
# and could itself span lines (`assert_eq!` puts `left`/`right` on their own).
_PANIC_THREAD: Final = r"^thread '(?P<thread>[^']*)'(?: \(\d+\))? panicked at "
_PANIC_NEW: Final = re.compile(rf"{_PANIC_THREAD}{_FILE}:(?P<line>\d+):(?P<col>\d+):$")
_PANIC_OLD: Final = re.compile(rf"{_PANIC_THREAD}'(?P<msg>.*)$")
_PANIC_OLD_END: Final = re.compile(rf"^(?P<msg>.*)', {_FILE}:(?P<line>\d+):(?P<col>\d+)$")
# Where a panic message stops: a blank line, libtest's next section, the
# backtrace hint, or the next panic.
_PANIC_MSG_END: Final = re.compile(r"^(?:$|note: |stack backtrace:|---- |thread '|failures:$)")
_PANIC_MSG_MAX: Final = 12
# `test name ... FAILED` (default) and `name --- FAILED` (`-q`, since 1.8x).
_TEST_FAILED: Final = re.compile(r"^(?:test (?P<a>.+?) \.\.\. |(?P<b>.+?) --- )FAILED$")
# libtest prints each failing test's captured output under this header, so a
# panic inside it belongs to that test even when its thread is `main` (doctests)
# or a thread the test spawned.
_TEST_SECTION: Final = re.compile(r"^---- (?P<name>.+) std(?:out|err) ----$")


def _panic_code(m: re.Match[str], section: str | None) -> str | None:
    """The failing test: the libtest section the panic is in, else its thread."""
    if section is not None:
        return section
    return None if m.group("thread") == "main" else m.group("thread")


def _panic_new(m: re.Match[str], after: list[str], section: str | None) -> Diagnostic:
    msg: list[str] = []
    for nxt in after[:_PANIC_MSG_MAX]:
        if _PANIC_MSG_END.match(nxt.strip()):
            break
        msg.append(nxt.strip())
    return _rust_diag(
        m.group("file"),
        int(m.group("line")),
        int(m.group("col")),
        _panic_code(m, section),
        "; ".join(msg) or "panicked",
    )


def _panic_old(m: re.Match[str], after: list[str], section: str | None) -> Diagnostic | None:
    msg: list[str] = []
    for part in (m.group("msg"), *(s.strip() for s in after[:_PANIC_MSG_MAX])):
        if (end := _PANIC_OLD_END.match(part)) is not None:
            msg.append(end.group("msg"))
            return _rust_diag(
                end.group("file"),
                int(end.group("line")),
                int(end.group("col")),
                _panic_code(m, section),
                "; ".join(s for s in msg if s),
            )
        msg.append(part)
    return None


def _rust_panics(lines: list[str]) -> tuple[Diagnostic, ...]:
    out: list[Diagnostic] = []
    section: str | None = None
    for i, raw in enumerate(lines):
        line = raw.strip()
        if (sec := _TEST_SECTION.match(line)) is not None:
            section = sec.group("name")
        elif (m := _PANIC_NEW.match(line)) is not None:
            out.append(_panic_new(m, lines[i + 1 :], section))
        elif (m := _PANIC_OLD.match(line)) is not None and (
            d := _panic_old(m, lines[i + 1 :], section)
        ):
            out.append(d)
    return tuple(out)


def _rust_failed_tests(lines: list[str]) -> tuple[str, ...]:
    names = (
        m.group("a") or m.group("b")
        for line in lines
        if (m := _TEST_FAILED.match(line.strip())) is not None
    )
    return tuple(dict.fromkeys(names))


def _rust_test_errors(lines: list[str]) -> dict[str, str]:
    """The `Error: ...` a test returning `Err` prints, by test name."""
    out: dict[str, str] = {}
    section: str | None = None
    for raw in lines:
        line = raw.strip()
        if (sec := _TEST_SECTION.match(line)) is not None:
            section = sec.group("name")
        elif section is not None and section not in out and line.startswith("Error: "):
            out[section] = line
    return out


def _rustc_compiler(lines: list[str]) -> tuple[Diagnostic, ...]:
    out: list[Diagnostic] = []
    for i, line in enumerate(lines):
        m = _RUSTC_HEAD.match(line.strip())
        if not m:
            continue
        msg = m.group("msg").strip()
        if msg.startswith(_RUSTC_SUMMARIES) or "failed, to rerun pass" in msg:
            continue
        if _LEAN_IN_MSG.match(msg):
            continue  # Lake's `error: File.lean:3:4: msg`, which `parse_lean` reads.
        file = ln = col = None
        for nxt in lines[i + 1 : i + 4]:
            if (loc := _RUSTC_LOC.match(nxt)) is not None:
                file, ln, col = loc.group("file"), int(loc.group("line")), int(loc.group("col"))
                break
        out.append(
            Diagnostic(
                tool="cargo",
                severity=_sev(m.group("sev")),
                file=file,
                line=ln,
                column=col,
                code=m.group("code"),
                message=msg,
            )
        )
    return tuple(out)


# --- TypeScript (tsc) --------------------------------------------------------
# Both the classic `file(12,5): error TS2322: msg` and the pretty
# `file:12:5 - error TS2322: msg` forms.
_TSC: Final = re.compile(
    r"^(?P<file>[^\s(][^(]*?)(?:\((?P<l1>\d+),(?P<c1>\d+)\)|:(?P<l2>\d+):(?P<c2>\d+))\s*[-:]?\s*"
    r"(?P<sev>error|warning)\s+(?P<code>TS\d+):\s*(?P<msg>.*)$"
)


# Program-wide errors carry no location at all (`error TS6059: File '/x/a.ts' is
# not under 'rootDir'`, `error TS5058: The specified path does not exist`); the
# file a message names, if any, is taken as its file.
_TSC_GLOBAL: Final = re.compile(r"^(?P<sev>error|warning)\s+(?P<code>TS\d+):\s*(?P<msg>.*)$")
_TSC_FILE_IN_MSG: Final = re.compile(r"^File '(?P<file>[^']+)'")


def parse_tsc(text: str) -> tuple[Diagnostic, ...]:
    return tuple(d for line in text.splitlines() if (d := _tsc_line(line.strip())) is not None)


def _tsc_line(line: str) -> Diagnostic | None:
    if (m := _TSC.match(line)) is not None:
        file: str | None = m.group("file")
        ln, col = int(m.group("l1") or m.group("l2")), int(m.group("c1") or m.group("c2"))
    elif (m := _TSC_GLOBAL.match(line)) is not None:
        named = _TSC_FILE_IN_MSG.match(m.group("msg"))
        file, ln, col = (named.group("file") if named else None), None, None
    else:
        return None
    return Diagnostic(
        tool="tsc",
        severity=_sev(m.group("sev")),
        file=file,
        line=ln,
        column=col,
        code=m.group("code"),
        message=m.group("msg").strip(),
    )


# --- pyright -----------------------------------------------------------------
_PYRIGHT: Final = re.compile(
    r"^(?P<file>[^\s].*?):(?P<line>\d+):(?P<col>\d+)\s*-\s*(?P<sev>error|warning|information):\s*(?P<msg>.*)$"
)
_PYRIGHT_RULE: Final = re.compile(r"\((report[A-Za-z]+)\)\s*$")


# A path given on the command line that does not exist: pyright exits 4 and
# reports nothing else.
_PYRIGHT_MISSING: Final = re.compile(r'^File or directory "(?P<uri>[^"]+)" does not exist')


def parse_pyright(text: str) -> tuple[Diagnostic, ...]:
    out: list[Diagnostic] = []
    for line in text.splitlines():
        if (missing := _PYRIGHT_MISSING.match(line.strip())) is not None:
            out.append(_unlocated("pyright", _uri_path(missing.group("uri")), line.strip()))
            continue
        if (m := _PYRIGHT.match(line.strip())) is None:
            continue
        msg = m.group("msg").strip()
        code = None
        if (r := _PYRIGHT_RULE.search(msg)) is not None:
            code = r.group(1)
            msg = msg[: r.start()].strip()
        out.append(
            Diagnostic(
                tool="pyright",
                severity=_sev(m.group("sev")),
                file=m.group("file"),
                line=int(m.group("line")),
                column=int(m.group("col")),
                code=code,
                message=msg,
            )
        )
    return tuple(out)


# --- pyrefly -----------------------------------------------------------------
# `min-text`: `ERROR path:10:9-10: message [kind]`, one line each. `full-text` (the
# default): `ERROR message [kind]`, the location on a later `  --> path:10:9` line,
# as rustc does, then a source excerpt. Severities are ERROR, WARN and INFO, and
# INFO also marks the tool's own progress and summary lines, which carry no kind.
_PYREFLY_HEAD: Final = re.compile(
    r"^\s*(?P<sev>ERROR|WARN|INFO) (?P<rest>.*?) \[(?P<code>[a-z-]+)\]$"
)
_PYREFLY_MIN: Final = re.compile(rf"^{_FILE}:(?P<line>\d+):(?P<col>\d+)(?:-\d+)?: (?P<msg>.*)$")
# How far below its head a full-text error's `-->` line may be (a wrapped message).
_PYREFLY_LOC_LOOKAHEAD: Final = 4


# Paths given on the command line that name nothing to check; pyrefly exits 1.
_PYREFLY_NO_INPUT: Final = re.compile(
    r"^(?:Path `(?P<missing>[^`]+)` does not exist|No Python files matched pattern `(?P<empty>[^`]+)`)$"
)


def parse_pyrefly(text: str) -> tuple[Diagnostic, ...]:
    lines = text.splitlines()
    out: list[Diagnostic] = []
    for i, line in enumerate(lines):
        if (bad := _PYREFLY_NO_INPUT.match(line.strip())) is not None:
            path = bad.group("missing") or bad.group("empty")
            out.append(_unlocated("pyrefly", path, line.strip()))
            continue
        if (head := _PYREFLY_HEAD.match(line)) is None:
            continue
        loc: tuple[str | None, int | None, int | None] = (None, None, None)
        msg = head.group("rest")
        if m := _PYREFLY_MIN.match(msg):
            loc, msg = (m.group("file"), int(m.group("line")), int(m.group("col"))), m.group("msg")
        else:
            loc = _pyrefly_location(lines[i + 1 : i + 1 + _PYREFLY_LOC_LOOKAHEAD])
        out.append(
            Diagnostic(
                tool="pyrefly",
                severity=_sev(head.group("sev")),
                file=loc[0],
                line=loc[1],
                column=loc[2],
                code=head.group("code"),
                message=msg,
            )
        )
    return tuple(out)


def _pyrefly_location(following: list[str]) -> tuple[str | None, int | None, int | None]:
    for line in following:
        if _PYREFLY_HEAD.match(line):
            break
        if m := _RUSTC_LOC.match(line):
            return m.group("file"), int(m.group("line")), int(m.group("col"))
    return None, None, None


# --- ruff --------------------------------------------------------------------
# Two output formats. `concise` is one line, `file:line:col: F401 msg`. `full`,
# ruff's default, puts `F401 msg` on one line and the location on the *next*
# ` --> file:line:col` line, rustc-style. A syntax error carries no rule code but
# the kebab-case `invalid-syntax:` instead; requiring the hyphen keeps rustc's
# `warning:` / `error:` heads from being claimed as ruff's.
_RUFF_CODE: Final = r"(?:(?P<code>[A-Z]+\d+)|(?P<kind>[a-z]+(?:-[a-z]+)+):)"
_RUFF_CONCISE: Final = re.compile(
    rf"^{_FILE}:(?P<line>\d+):(?P<col>\d+):\s+{_RUFF_CODE}\s+(?P<msg>.*)$"
)
_RUFF_HEAD: Final = re.compile(rf"^{_RUFF_CODE}\s+(?P<msg>.*)$")
# `--output-format=pylint`: `file:line: [F401] msg`, with no column.
_RUFF_PYLINT: Final = re.compile(
    rf"^{_FILE}:(?P<line>\d+): \[(?:(?P<code>[A-Z]+\d+)|(?P<kind>[a-z]+(?:-[a-z]+)+))\]\s+(?P<msg>.*)$"
)
# `--output-format=grouped`: an unindented `file:` header, then indented
# `line:col CODE msg` entries for that file.
_RUFF_GROUP_FILE: Final = re.compile(r"^(?P<file>\S.*):$")
_RUFF_GROUP_ENTRY: Final = re.compile(
    rf"^\s+(?P<line>\d+):(?P<col>\d+)\s+{_RUFF_CODE}\s+(?P<msg>.*)$"
)


def _ruff_diag(code: re.Match[str], file: str, line: str, col: str | None) -> Diagnostic:
    return Diagnostic(
        tool="ruff",
        severity=Severity.ERROR,
        file=file,
        line=int(line),
        column=int(col) if col is not None else None,
        code=code.group("code") or code.group("kind"),
        message=code.group("msg").strip(),
    )


def _ruff_grouped(raw_lines: list[str]) -> list[Diagnostic]:
    out: list[Diagnostic] = []
    current: str | None = None
    for raw in raw_lines:
        if header := _RUFF_GROUP_FILE.match(raw):
            current = header.group("file")
        elif current is not None and (m := _RUFF_GROUP_ENTRY.match(raw)):
            out.append(_ruff_diag(m, current, m.group("line"), m.group("col")))
    return out


def parse_ruff(text: str) -> tuple[Diagnostic, ...]:
    raw_lines = text.splitlines()
    lines = [line.strip() for line in raw_lines]
    concise = [
        _ruff_diag(m, m.group("file"), m.group("line"), m.group("col"))
        for line in lines
        if (m := _RUFF_CONCISE.match(line))
    ]
    pylint = [
        _ruff_diag(m, m.group("file"), m.group("line"), None)
        for line in lines
        if (m := _RUFF_PYLINT.match(line))
    ]
    full = [
        _ruff_diag(head, loc.group("file"), loc.group("line"), loc.group("col"))
        for line, nxt in pairwise(lines)
        if (head := _RUFF_HEAD.match(line)) and (loc := _RUSTC_LOC.match(nxt))
    ]
    return (*concise, *pylint, *full, *_ruff_grouped(raw_lines))


# --- gcc / clang / generic `file:line:col: sev: msg` -------------------------
_GCC: Final = re.compile(
    rf"^{_FILE}:(?P<line>\d+):(?:(?P<col>\d+):)?\s*(?P<sev>error|warning|note|fatal error):\s*(?P<msg>.*)$"
)


# The driver, `cc1`, `collect2` and the linker report without a source position:
# `cc1: fatal error: a.c: No such file or directory`, `gcc: fatal error: no input
# files`, `<command-line>: fatal error: x.h: ...`, `mold: error: undefined symbol:
# foo`, `/usr/bin/ld: cannot find -lfoo`. A cross prefix (`aarch64-linux-gnu-`)
# and a version suffix (`gcc-14`, `clang-19`) are allowed.
_CC_PROGRAM: Final = (
    r"(?:\S*/)?(?:[\w.]+-)*?"
    r"(?P<prog>cc1(?:plus|obj)?|gcc|g\+\+|cc|c\+\+|clang(?:\+\+)?|collect2|ld(?:\.\w+)?|lld|mold)"
    r"(?:-[\d.]+)?(?:\.exe)?"
)
_CC_TOOL: Final = re.compile(
    rf"^(?:{_CC_PROGRAM}|<command-line>): "
    r"(?:(?P<sev>fatal error|error|warning|note): )?(?P<msg>.*)$"
)
_CC_LINKERS: Final = frozenset({"ld", "lld", "mold", "collect2"})
# GNU ld's `a.c:(.text+0x5): undefined reference to `foo'`: the file but no line.
_CC_LINK_REF: Final = re.compile(rf"^{_FILE}:\(\.[\w.$]*\+0x[0-9a-fA-F]+\): (?P<msg>.*)$")


def parse_gcc(text: str) -> tuple[Diagnostic, ...]:
    return tuple(d for line in text.splitlines() if (d := _gcc_line(line.strip())) is not None)


def _gcc_located(m: re.Match[str]) -> Diagnostic | None:
    # Lean's `File.lean:3:4: error: msg` has this shape, with a 0-based column;
    # `parse_lean` reads it.
    if m.group("file").endswith(".lean"):
        return None
    col = m.group("col")
    return Diagnostic(
        tool="cc",
        severity=_sev(m.group("sev").split()[-1]),
        file=m.group("file"),
        line=int(m.group("line")),
        column=int(col) if col else None,
        code=None,
        message=m.group("msg").strip(),
    )


def _gcc_line(line: str) -> Diagnostic | None:
    if (m := _GCC.match(line)) is not None:
        return _gcc_located(m)
    if (m := _CC_LINK_REF.match(line)) is not None:
        return _unlocated("cc", m.group("file"), m.group("msg").strip())
    if (m := _CC_TOOL.match(line)) is None:
        return None
    msg = m.group("msg").strip()
    if m.group("sev") is not None:
        return _unlocated("cc", None, msg, _sev(m.group("sev").split()[-1]))
    # A linker line with no severity word is an error (`cannot find -lfoo`),
    # except the `x.o: in function `main':` header that introduces the next one.
    if (m.group("prog") or "").split(".")[0] in _CC_LINKERS and msg and not msg.endswith(":"):
        return _unlocated("cc", None, msg)
    return None


# --- OCaml / dune ------------------------------------------------------------
# `File "src/foo.ml", line 12, characters 4-9:`, then since OCaml 4.08 a source
# excerpt (`12 | code`, a caret line, `...` where a long one is cut), then the
# message: `Error: ...`, `Warning 8 [partial-match]: ...`, `Error (warning 8
# [partial-match]): ...` under -warn-error, or `Alert deprecated: ...`. The
# message's own continuation lines are indented. dune passes all of it through
# and reports its own errors (in `dune` files) the same way.
_OCAML_LOC: Final = re.compile(
    r'^File "(?P<file>[^"]+)", lines? (?P<line>\d+)(?:-\d+)?(?:, characters (?P<col>\d+)-\d+)?:'
)
_OCAML_EXCERPT: Final = re.compile(r"^(?:\d+ \|.*|\^+|\.\.\.)$")
_OCAML_SEV: Final = re.compile(
    r"^(?P<sev>Error|Warning|Alert)"
    r"(?: \((?:warning|alert) (?P<as>[^)]*)\)| (?P<num>\d+)(?: \[(?P<name>[\w-]+)\])?| (?P<alert>[\w-]+))?"
    r":\s*(?P<msg>.*)$"
)
_OCAML_CODE: Final = re.compile(r"\[(?P<name>[\w-]+)\]|(?P<word>[\w-]+)$")


def parse_ocaml(text: str) -> tuple[Diagnostic, ...]:
    lines = text.splitlines()
    out: list[Diagnostic] = []
    for i, line in enumerate(lines):
        if (loc := _OCAML_LOC.match(line.strip())) is None:
            continue
        j = i + 1
        while j < len(lines) and _OCAML_EXCERPT.match(lines[j].strip()):
            j += 1
        if j == len(lines) or (sev := _OCAML_SEV.match(lines[j].strip())) is None:
            continue
        col = loc.group("col")
        out.append(
            Diagnostic(
                tool="ocaml",
                severity=_sev(sev.group("sev")),
                file=loc.group("file"),
                line=int(loc.group("line")),
                column=int(col) + 1 if col is not None else None,
                code=_ocaml_code(sev),
                message=" ".join([sev.group("msg").strip(), *_indented_after(lines, j)]),
            )
        )
    return tuple(out)


def _ocaml_code(sev: re.Match[str]) -> str | None:
    if (inner := sev.group("as")) is not None:
        # `warning 8 [partial-match]` -> `partial-match`; `alert foo` -> `foo`.
        if (c := _OCAML_CODE.search(inner)) is not None:
            return c.group("name") or c.group("word")
        return inner
    return sev.group("name") or sev.group("num") or sev.group("alert")


def _indented_after(lines: list[str], head: int) -> list[str]:
    """The indented, non-blank lines that continue the message on line `head`."""
    out: list[str] = []
    for line in lines[head + 1 :]:
        if not line.strip() or not line[0].isspace():
            break
        out.append(line.strip())
    return out


# --- Lean 4 / Lake -----------------------------------------------------------
# `lean` prints `File.lean:3:21: error: msg`, with a code since 4.2x:
# `error(lean.unknownIdentifier): msg`; Lake puts the severity first and drops
# the code: `error: Proj/Bad.lean:3:21: msg`. The column is 0-based (`def a :
# Nat := "s"` reports its `"s"` at :1:15). A message goes on over unindented
# lines (a type mismatch, a goal) until the next diagnostic or Lake status line.
# Lake's own errors have no position (`error: build failed`, `error: Proj/X.lean:
# bad import 'Y'`); they are taken only from output that is clearly Lake's, so a
# cargo `error: msg` is not read as Lean.
_LEAN_FILE: Final = r"(?P<file>(?:[A-Za-z]:)?[^:]+?\.lean)"
_LEAN_SEV: Final = r"(?P<sev>error|warning|info)"
_LEAN_PLAIN: Final = re.compile(
    rf"^{_LEAN_FILE}:(?P<line>\d+):(?P<col>\d+): {_LEAN_SEV}(?:\((?P<code>[\w.]+)\))?: (?P<msg>.*)$"
)
_LEAN_LAKE: Final = re.compile(
    rf"^{_LEAN_SEV}: {_LEAN_FILE}:(?P<line>\d+):(?P<col>\d+): (?P<msg>.*)$"
)
_LEAN_LAKE_FILE: Final = re.compile(rf"^{_LEAN_SEV}: {_LEAN_FILE}: (?P<msg>.*)$")
# Lake's `info:` lines (a manifest created, a toolchain checked) report nothing wrong.
_LAKE_OWN: Final = re.compile(r"^(?P<sev>error|warning): (?P<msg>.*)$")
_LAKE_STATUS: Final = re.compile(r"^(?:[✔✖⚠] \[\d+/\d+\]|trace: |Some required targets|- )")
_LAKE_FILE_NOTE: Final = re.compile(r"^\s+file: (?P<file>.+)$")
# A goal can run to hundreds of lines; this many are kept, then `...`.
_LEAN_MSG_LINES: Final = 8


def parse_lean(text: str) -> tuple[Diagnostic, ...]:
    lines = text.splitlines()
    lake = any(_LAKE_STATUS.match(line) for line in lines)
    out: list[Diagnostic] = []
    for i, line in enumerate(lines):
        if (d := _lean_line(line, lake=lake)) is not None:
            rest = _lean_continuation(lines, i + 1)
            if d.file is None and rest and (note := _LAKE_FILE_NOTE.match(lines[i + 1])):
                d = replace(d, file=note.group("file").strip())
            elif d.line is not None and rest:
                d = replace(d, message=" ".join([d.message, *rest]))
            out.append(d)
    return tuple(out)


def _lean_line(line: str, *, lake: bool) -> Diagnostic | None:
    if (m := _LEAN_PLAIN.match(line) or _LEAN_LAKE.match(line)) is not None:
        code = m.group("code") if "code" in m.groupdict() else None
        return Diagnostic(
            tool="lean",
            severity=_sev(m.group("sev")),
            file=m.group("file"),
            line=int(m.group("line")),
            column=int(m.group("col")) + 1,
            code=code,
            message=m.group("msg").strip(),
        )
    if (m := _LEAN_LAKE_FILE.match(line)) is not None:
        return _unlocated("lean", m.group("file"), m.group("msg").strip(), _sev(m.group("sev")))
    if lake and (m := _LAKE_OWN.match(line)) is not None:
        return _unlocated("lean", None, m.group("msg").strip(), _sev(m.group("sev")))
    return None


def _lean_continuation(lines: list[str], start: int) -> list[str]:
    """The lines after a diagnostic's head that carry on its message."""
    out: list[str] = []
    for line in lines[start:]:
        if not line.strip() or _LAKE_STATUS.match(line) or _lean_line(line, lake=True):
            break
        if len(out) == _LEAN_MSG_LINES:
            out.append("...")
            break
        out.append(line.strip())
    return out


# --- pytest ------------------------------------------------------------------
# `FAILED tests/test_x.py::test_y - msg`, and for a module that failed to
# collect (an import error) `ERROR tests/test_x.py`, with no `::test`. Without
# the `::` the path must end in `.py`, so pyrefly's `ERROR message [kind]` is
# not taken for one.
_PYTEST_FAILED: Final = re.compile(
    r"^(?P<sev>FAILED|ERROR)\s+(?P<file>\S(?:[^:]|:(?!:))*?)(?:::(?P<test>\S+)|(?<=\.py))"
    r"(?:\s+-\s+(?P<msg>.*))?$"
)
# pytest's usage errors, which stop the run before any test: `ERROR: file or
# directory not found: x` (exit 4), and argparse's `pytest: error: ...`. pip
# also starts its errors with `ERROR: `; they are errors there as well.
_PYTEST_USAGE: Final = re.compile(r"^(?:ERROR|pytest: error): (?P<msg>.+)$")


def parse_pytest(text: str) -> tuple[Diagnostic, ...]:
    return tuple(d for line in text.splitlines() if (d := _pytest_line(line.strip())) is not None)


def _pytest_line(line: str) -> Diagnostic | None:
    if (m := _PYTEST_USAGE.match(line)) is not None:
        return _unlocated("pytest", None, m.group("msg").strip())
    if (m := _PYTEST_FAILED.match(line)) is None:
        return None
    test = m.group("test")
    default = "failed" if test is not None else "error collecting module"
    return Diagnostic(
        tool="pytest",
        severity=Severity.ERROR,
        file=m.group("file"),
        line=None,
        column=None,
        code=test,
        message=(m.group("msg") or default).strip(),
    )


# --- eslint (stylish) --------------------------------------------------------
# A bare file path on its own line, then indented `12:5  error  msg  rule`.
# The header is unindented and ends in an extension; eslint lints far more than
# `.js`/`.ts` (`.mjs`, `.vue`, SvelteKit's `+page.svelte`), and paths hold spaces.
_ESLINT_FILE: Final = re.compile(r"^\S(?:.*\S)?\.[A-Za-z0-9]+$")
_ESLINT_MSG: Final = re.compile(
    r"^(?P<line>\d+):(?P<col>\d+)\s+(?P<sev>error|warning)\s+(?P<msg>.+?)(?:\s\s+(?P<rule>[\w\-/@]+))?$"
)


def parse_eslint(text: str) -> tuple[Diagnostic, ...]:
    out: list[Diagnostic] = []
    current: str | None = None
    for raw in text.splitlines():
        stripped = raw.strip()
        if _ESLINT_FILE.match(raw.rstrip()):
            current = stripped
            continue
        if (m := _ESLINT_MSG.match(stripped)) is not None and current:
            out.append(
                Diagnostic(
                    tool="eslint",
                    severity=_sev(m.group("sev")),
                    file=current,
                    line=int(m.group("line")),
                    column=int(m.group("col")),
                    code=m.group("rule"),
                    message=m.group("msg").strip(),
                )
            )
    return tuple(out)


# --- xenon (radon complexity gate) -------------------------------------------
# Logged through `logging`, so each line is `ERROR:xenon:<message>`. A block is
# `block "FILE:LINE NAME" has a rank of C`, or with `--paths-in-front`
# `FILE:LINE "NAME" block has a rank of C`; a module is `module 'FILE' has a
# rank of B` (or `'FILE' module ...`); averages name no file. Formats from
# xenon 0.9.3, `xenon/core.py` `find_infractions`.
_XENON: Final = re.compile(r"^ERROR:xenon:(?P<msg>.*)$")
_XENON_BLOCK: Final = re.compile(
    r'^(?:block "(?P<file>[^"]+?):(?P<line>\d+) (?P<name>[^"]*)"'
    r'|(?P<file2>.+?):(?P<line2>\d+) "(?P<name2>[^"]*)" block) has a rank of (?P<rank>[A-F])$'
)
_XENON_MODULE: Final = re.compile(
    r"^(?:module '(?P<file>[^']+)'|'(?P<file2>[^']+)' module) has a rank of (?P<rank>[A-F])$"
)


def _xenon_diag(msg: str) -> Diagnostic:
    if (b := _XENON_BLOCK.match(msg)) is not None:
        file, line = b.group("file") or b.group("file2"), b.group("line") or b.group("line2")
        name = b.group("name") if b.group("file") else b.group("name2")
        return Diagnostic(
            tool="xenon",
            severity=Severity.ERROR,
            file=file,
            line=int(line),
            column=None,
            code=f"rank-{b.group('rank')}",
            message=f"{name} has a cyclomatic complexity rank of {b.group('rank')}",
        )
    if (m := _XENON_MODULE.match(msg)) is not None:
        return Diagnostic(
            tool="xenon",
            severity=Severity.ERROR,
            file=m.group("file") or m.group("file2"),
            line=None,
            column=None,
            code=f"rank-{m.group('rank')}",
            message=f"module has an average complexity rank of {m.group('rank')}",
        )
    return Diagnostic(
        tool="xenon",
        severity=Severity.ERROR,
        file=None,
        line=None,
        column=None,
        code=None,
        message=msg.strip(),
    )


def parse_xenon(text: str) -> tuple[Diagnostic, ...]:
    return tuple(
        _xenon_diag(m.group("msg"))
        for line in text.splitlines()
        if (m := _XENON.match(line.strip())) is not None
    )


# Also the order auto-detection runs them in: `ruff` and `cc` share the
# `file:line:col:` shape, so the more specific parser (a lint code) is given the
# first chance to claim a line. One table, so a parser added here is auto-detected
# too (xenon once had to be added to a second list as well).
PARSERS: Final[dict[str, Parser]] = {
    "lean": parse_lean,
    "cargo": parse_rustc,
    "tsc": parse_tsc,
    "pyright": parse_pyright,
    "pyrefly": parse_pyrefly,
    "ruff": parse_ruff,
    "cc": parse_gcc,
    "ocaml": parse_ocaml,
    "pytest": parse_pytest,
    "eslint": parse_eslint,
    "xenon": parse_xenon,
}


def parse_all(text: str, *, tool: str | None = None) -> tuple[Diagnostic, ...]:
    """Run one named parser, or every parser and keep what matched.

    Auto-detection runs all parsers and concatenates their findings, deduplicated
    by (file, line, column, code, message). Running a build that emits both rustc and
    ruff output therefore yields both, which a single hand-written `grep '^error'`
    could never do.

    Colour codes are stripped first: `docker build` and `--color=always` wrap each
    line in escapes, which would otherwise hide every `^error` from the anchors.
    CRLF goes before that, since `Text.from_ansi` reads the `\r` as a carriage
    return and blanks the whole line.
    """
    text = Text.from_ansi(text.replace("\r\n", "\n")).plain
    if tool is not None:
        parser = PARSERS.get(tool)
        if parser is None:
            raise ValueError(f"unknown tool {tool!r}; known: {', '.join(sorted(PARSERS))}")
        return parser(text)
    seen: set[tuple[str | None, int | None, int | None, str | None, str]] = set()
    # A message one parser placed in a file, another may report with no place
    # (Lake's `error: msg` then `  file: x`, which cargo's `error: msg` also takes).
    placed: set[str] = set()
    out: list[Diagnostic] = []
    for parser in PARSERS.values():
        for d in parser(text):
            key = (d.file, d.line, d.column, d.code, d.message)
            if key in seen or (d.file is None and d.message in placed):
                continue
            seen.add(key)
            if d.file is not None:
                placed.add(d.message)
            out.append(d)
    return tuple(out)
