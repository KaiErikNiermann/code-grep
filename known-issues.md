# Known issues

Found while using `cg` in anger. Each entry records what was observed, how to
reproduce it, and why it matters — not a proposed fix.

Struck-through headings are fixed; the body is kept as the record of what was
observed, and each entry ends with what the fix was.

---

## ~~1. `cg find` does not validate its path, so a typo reads as "no matches"~~

**Fixed** in `61a81a2`. Path validation moved out of `astgrep` into
`codegrep.paths` — it is a property of every back end, not of ast-grep — and
`search.raw_hits` now calls it, so `cg find` fails with `error: no such path`
and exit 2 like every other subcommand. The ripgrep failure check was also
judging errors by whether stdout was empty, which under `--json` it never is;
it now judges by whether any match was parsed.

**Severity: high.** This is the failure mode the skill doc itself calls out as
the one that "can cause real damage", and `find` is the subcommand that has it.

`find` is the only subcommand that accepts a nonexistent path and reports an
empty result. Every other one errors with exit 2:

```console
$ cg find 'Substrate' src/nope.ts        # file does not exist
no matches
$ echo $?
1

$ cg find 'x' src/nope/                  # directory does not exist
no matches
$ echo $?
1

$ cg ast '$X.foo()' src/nope/ --lang typescript
error: no such path: src/nope/
$ echo $?
2

$ cg show src/nope.ts@bar
error: no such file: src/nope.ts
$ echo $?
2

$ cg outline src/nope.ts
error: no such path: src/nope.ts
$ echo $?
2
```

The realistic shape is not an obviously fake path — it is a plausible typo in a
real tree:

```console
$ cg find 'listClaimsDetector' src/substrate/detector/    # real dir is detectors/
no matches
```

That is indistinguishable from "this symbol is not used here", which is the
conclusion someone is usually reaching for when they scope a search to a
directory. `README`/skill guidance says *"A path that does not exist — fails
with `error: no such path`, exit 2. ast-grep itself exits 0 there, so never read
an empty result as 'no matches' without checking the path."* — so the
documented contract is that this cannot happen, and for `find` it does.

Exit 1 vs exit 2 does distinguish the two cases for a caller that checks, but
"no matches" is also exit 1, so the exit code alone cannot separate "searched,
found nothing" from "never searched".

Observed with `cg 0.1.0`.

---

## ~~2. `cg find` regex flavour is undocumented, and a grep habit fails silently~~

**Fixed** in `688abd6` (behaviour) and `317be41` (docs). README, SKILL.md and
`cg find --help` now name the flavour and show both forms. Since the pattern is
well-formed there is still nothing to flag at match time — so on an *empty*
result the pattern is scanned for escapes that only mean something in BRE
(`\|`, `\(`, `\+`, `\?`, `\{`) and a hint naming the ERE equivalent goes to
stderr, where it cannot corrupt a piped or `--json` result.

`find` is presented as the replacement for `grep -rn`, so a caller carries grep
habits into it. It is ripgrep underneath — Rust regex, ERE-flavoured — where
`\|` is a literal pipe rather than alternation:

```console
$ cg find 'Substrate\|makeListQuery' src/entrypoints/background.ts
no matches

$ cg find 'Substrate|makeListQuery' src/entrypoints/background.ts
  19:10  -  import { Substrate } from "@/substrate/service";
  ...
  18 match(es) in 1 file(s)
```

The first form is a well-formed pattern that legitimately matches nothing, so
there is nothing for the tool to warn about — but the decision table says "Find
text, know where it lives → `cg find PAT`, not `grep -rn PAT`" without ever
naming the flavour, and BRE-style alternation is the single most common thing a
grep user brings across. It compounds issue 1: both mistakes produce the same
"no matches" line.

Observed with `cg 0.1.0`.

---

## ~~3. `cg errors` silently drops ALL ruff output — its parser predates ruff's current default format~~

**Fixed** in `0f11784`. `parse_ruff` now reads both the `concise` shape and the
default `full` shape, pairing each `CODE msg` head with the ` --> file:line:col`
line after it (the rustc location regex, reused). Ruff's code-less
`invalid-syntax:` diagnostics, which the old pattern dropped in *both* formats,
are parsed too. Tested against captured ruff 0.16 `full` output.

`cg errors` parses nothing from `ruff check` as shipped, and reports that as
`no diagnostics` — the same words a clean run produces. Forcing `-t ruff` does
not help.

```
$ .venv/bin/ruff --version
ruff 0.15.20

$ cat /tmp/ruffbait.py
import os
def f():
    return NOPE

$ .venv/bin/ruff check --no-cache /tmp/ruffbait.py
I001 [*] Import block is un-sorted or un-formatted
 --> /tmp/ruffbait.py:1:1
  |
1 | import os
  | ^^^^^^^^^
...
F821 Undefined name `NOPE`
 --> /tmp/ruffbait.py:3:12

$ .venv/bin/ruff check --no-cache /tmp/ruffbait.py | cg errors
no diagnostics                      # exit 0

$ .venv/bin/ruff check --no-cache /tmp/ruffbait.py | cg errors -t ruff
no diagnostics                      # exit 0
```

Cause, read from the source rather than guessed: `_RUFF` at
`src/codegrep/diagnostics.py:137` is

```python
r"^(?P<file>[^\s:]+):(?P<line>\d+):(?P<col>\d+):\s+(?P<code>[A-Z]+\d+)\s+(?P<msg>.*)$"
```

a one-line `file:line:col: CODE msg` shape. That is ruff's **`concise`** output
format. Ruff's default is now `full`, which puts the code and message on one
line and the location on the *following* ` --> file:line:col` line — the exact
two-line split the module docstring says the cargo parser exists to handle
(`parse_all`'s own comment: rustc "sits on the following `-->` line"). Ruff
moved to that shape and the parser did not follow.

Workaround: `ruff check --output-format=concise | cg errors` parses correctly
(verified: 3 diagnostics, `I001`/`F401`/`F821`, right lines and columns).

**Severity: high.** This is the failure mode `cg errors` was written to prevent,
turned on itself. A clean run and an unparsed run are the same output and the
same exit code, so a harness that shells out to `cg errors` for a lint gate
reads "no diagnostics" as green — and `ruff` is the single most likely Python
tool to be piped into it. The pyright parser is unaffected (verified on real
pyright output, including `--context`).

Observed with `cg 0.1.0`, ruff 0.15.20.

---

## ~~4. `cg find` rejects ripgrep's context and type flags, with no equivalent~~

**Fixed** in `7358829`. `cg find` takes `-A`/`-B`/`-C N`, rendered grep-style with overlapping windows merged and gaps marked `--`, and carried in `--json` as `before`/`after` on each hit. `-t/--type` is an alias for `--lang`.

`cg find` has no context-lines option, and the ripgrep spellings a grep habit reaches for fail with a usage error:

```
$ cg find 'enum Aggressiveness' src -A 12
Usage: cg find [OPTIONS] {pattern} [paths]...
╭─ Error ─────────────────────╮
│ No such option: -A          │
╰─────────────────────────────╯
$ cg find 'pub struct .*Config' src --type rust
│ No such option: --type      │
```

`--type` has an equivalent (`--lang`); `-A`/`-B`/`-C` do not. The intended follow-up is `cg show F:N` on the hit, which costs a second call where `rg -A 12` took one.

**Severity: low.** Loud failure, nothing is silently wrong. It costs a round trip each time, and the path of least resistance after the error is `sed -n`, which is what the tool exists to replace.

Observed with `cg 0.1.0`, 2026-09-23.

---

## ~~5. The global `cg` is a stale pipx snapshot, so fixes 1 and 2 never reached it~~

**Fixed** in `d721c7f` and by reinstalling. The global `cg` is now `pipx install --editable .`, which the README recommends, so it tracks the working tree. `cg --version` also prints the directory the running code was loaded from, so a stale copy is visible. With pipx's uv backend `--force` does not replace the venv; it took `pipx uninstall code-grep` first.

`~/.local/bin/cg` is a regular (non-editable) pipx install. It predates commits `61a81a2` and `688abd6`, so the global command still has issue 1, which is struck through above as fixed. Both copies report the same version, so `--version` cannot tell them apart:

```
$ cg --version
0.1.0
$ cg find 'x' no_such_dir; echo "exit $?"
no matches
exit 1
$ poetry run cg find 'x' no_such_dir; echo "exit $?"
Error: no such path: no_such_dir
exit 2
$ diff -rq src/codegrep ~/.local/share/pipx/venvs/code-grep/lib/python3.14/site-packages/codegrep | grep -v __pycache__
Files src/codegrep/astgrep.py and .../codegrep/astgrep.py differ
Files src/codegrep/cli.py and .../codegrep/cli.py differ
Only in src/codegrep: paths.py
Files src/codegrep/search.py and .../codegrep/search.py differ
```

**Severity: medium.** Anything invoked as `cg`, which is every agent following the global instructions, still gets the silent "no matches" on a mistyped path. Fixes look done in this file and in `git log`, but they do not reach the command people actually run.

Observed with `cg 0.1.0`, 2026-09-23.

---

## What worked well, for contrast

Recording these so the issues above are not read as a general verdict:

- `cmd 2>&1 | cg errors --no-warnings` on `tsc --noEmit` output — prints
  `no diagnostics` on a clean run and `file:line:col` otherwise. Replaced every
  ad-hoc grep over compiler output in the session.
- `cg show F@name` and `cg show F:N` — bounded correctly every time, including
  on a 1700-line generated-ish script where a `sed` window would have been a
  guess.
- `cg outline DIR --kind function` — one call replaced reading five files.
- `cg find` annotating each hit with its enclosing symbol — repeatedly removed
  the need to open the file at all.
