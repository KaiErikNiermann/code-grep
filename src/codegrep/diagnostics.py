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
from itertools import pairwise
from typing import Final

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
}


def _sev(word: str) -> Severity:
    return _SEV.get(word.strip().lower(), Severity.ERROR)


# --- rustc / cargo -----------------------------------------------------------
# `error[E0308]: mismatched types` followed by `  --> src/main.rs:5:9`. The
# location is on the *following* line, which is exactly what a `grep '^error'`
# throws away -- the single most common filter in the logs (501 occurrences).
_RUSTC_HEAD: Final = re.compile(r"^(?P<sev>error|warning)(?:\[(?P<code>[A-Z]\d+)\])?: (?P<msg>.*)$")
_RUSTC_LOC: Final = re.compile(rf"^\s*--> {_FILE}:(?P<line>\d+):(?P<col>\d+)")


def parse_rustc(text: str) -> tuple[Diagnostic, ...]:
    out: list[Diagnostic] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _RUSTC_HEAD.match(line.strip())
        if not m:
            continue
        msg = m.group("msg").strip()
        if msg.startswith("could not compile") or msg.startswith("aborting due to"):
            continue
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


def parse_tsc(text: str) -> tuple[Diagnostic, ...]:
    out: list[Diagnostic] = []
    for line in text.splitlines():
        if (m := _TSC.match(line.strip())) is not None:
            out.append(
                Diagnostic(
                    tool="tsc",
                    severity=_sev(m.group("sev")),
                    file=m.group("file"),
                    line=int(m.group("l1") or m.group("l2")),
                    column=int(m.group("c1") or m.group("c2")),
                    code=m.group("code"),
                    message=m.group("msg").strip(),
                )
            )
    return tuple(out)


# --- pyright -----------------------------------------------------------------
_PYRIGHT: Final = re.compile(
    r"^(?P<file>[^\s].*?):(?P<line>\d+):(?P<col>\d+)\s*-\s*(?P<sev>error|warning|information):\s*(?P<msg>.*)$"
)
_PYRIGHT_RULE: Final = re.compile(r"\((report[A-Za-z]+)\)\s*$")


def parse_pyright(text: str) -> tuple[Diagnostic, ...]:
    out: list[Diagnostic] = []
    for line in text.splitlines():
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
    rf"^{_FILE}:(?P<line>\d+):(?P<col>\d+):\s*(?P<sev>error|warning|note|fatal error):\s*(?P<msg>.*)$"
)


def parse_gcc(text: str) -> tuple[Diagnostic, ...]:
    return tuple(
        Diagnostic(
            tool="cc",
            severity=_sev(m.group("sev").split()[-1]),
            file=m.group("file"),
            line=int(m.group("line")),
            column=int(m.group("col")),
            code=None,
            message=m.group("msg").strip(),
        )
        for line in text.splitlines()
        if (m := _GCC.match(line.strip())) is not None
    )


# --- OCaml / dune ------------------------------------------------------------
# `File "src/foo.ml", line 12, characters 4-9:` then `Error: ...` on the next line.
_OCAML_LOC: Final = re.compile(
    r'^File "(?P<file>[^"]+)", line[s]? (?P<line>\d+)(?:-\d+)?, characters (?P<col>\d+)'
)
_OCAML_SEV: Final = re.compile(r"^(?P<sev>Error|Warning)(?:\s+\d+)?:\s*(?P<msg>.*)$")


def parse_ocaml(text: str) -> tuple[Diagnostic, ...]:
    out: list[Diagnostic] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if (loc := _OCAML_LOC.match(line.strip())) is None:
            continue
        for nxt in lines[i + 1 : i + 3]:
            if (sev := _OCAML_SEV.match(nxt.strip())) is not None:
                out.append(
                    Diagnostic(
                        tool="ocaml",
                        severity=_sev(sev.group("sev")),
                        file=loc.group("file"),
                        line=int(loc.group("line")),
                        column=int(loc.group("col")) + 1,
                        code=None,
                        message=sev.group("msg").strip(),
                    )
                )
                break
    return tuple(out)


# --- pytest ------------------------------------------------------------------
_PYTEST_FAILED: Final = re.compile(
    r"^(?P<sev>FAILED|ERROR)\s+(?P<file>\S(?:[^:]|:(?!:))*?)::(?P<test>\S+)(?:\s+-\s+(?P<msg>.*))?$"
)


def parse_pytest(text: str) -> tuple[Diagnostic, ...]:
    return tuple(
        Diagnostic(
            tool="pytest",
            severity=Severity.ERROR,
            file=m.group("file"),
            line=None,
            column=None,
            code=m.group("test"),
            message=(m.group("msg") or "failed").strip(),
        )
        for line in text.splitlines()
        if (m := _PYTEST_FAILED.match(line.strip())) is not None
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


PARSERS: Final[dict[str, Parser]] = {
    "cargo": parse_rustc,
    "tsc": parse_tsc,
    "pyright": parse_pyright,
    "ruff": parse_ruff,
    "cc": parse_gcc,
    "ocaml": parse_ocaml,
    "pytest": parse_pytest,
    "eslint": parse_eslint,
}


def parse_all(text: str, *, tool: str | None = None) -> tuple[Diagnostic, ...]:
    """Run one named parser, or every parser and keep what matched.

    Auto-detection runs all parsers and concatenates their findings, deduplicated
    by (file, line, column, message). Running a build that emits both rustc and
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
    seen: set[tuple[str | None, int | None, int | None, str]] = set()
    out: list[Diagnostic] = []
    # `ruff` and `cc` share the `file:line:col:` shape, so ordering matters: the
    # more specific parser (a lint code) is given the first chance to claim a line.
    for name in ("cargo", "tsc", "pyright", "ruff", "cc", "ocaml", "pytest", "eslint"):
        for d in PARSERS[name](text):
            key = (d.file, d.line, d.column, d.message)
            if key in seen:
                continue
            seen.add(key)
            out.append(d)
    return tuple(out)
