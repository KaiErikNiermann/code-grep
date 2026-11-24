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

## ~~6. `cg outline` on a shell script says "no symbols found" and exits 0~~

**Fixed** in `8dc6747`. Cause: `ast-grep outline` (0.45.3) parses Bash but returns `items: []`, since it has no outline rules for it. `cg outline` now falls back, for languages listed in `_OUTLINE_FALLBACK_KIND` in `src/codegrep/astgrep.py`, to an `ast-grep scan` rule on `function_definition` and returns a flat list of functions (nested shell functions are not nested in the result). Other languages with the same gap, such as Haskell, still report empty.

A bash script with a dozen functions outlines as empty, with the same message and exit code as a file that really has no definitions. Nothing says the language is unsupported, so the reader concludes the file has no functions and falls back to reading all of it.

```
$ grep -c '^stage_[a-z_]*()' ci/run.sh
12
$ cg outline ci/run.sh; echo "exit $?"
no symbols found
exit 0
```

**Severity: low.** Shell is a small share of the code read, but "no symbols" is a false statement about the file, and exit 0 hides it from a script that checks.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-09-27.

---

## ~~7. `cg find` gives a decorator line no enclosing symbol~~

**Fixed** in `d327403`. Cause: `ast-grep outline` spans a definition from the `def`, so the decorator line above it is outside every span. `annotate` in `src/codegrep/search.py` now resolves a hit whose text starts with `@` or `#[` to the next symbol that starts after it (`Outline.following`).

A match on a decorator line is printed with `-` as its enclosing symbol, the same as a module-level line, although the decorator belongs to the definition right below it. A sweep for cached or decorated functions (`@functools.cache`) then names none of the functions it found, and every hit needs a second `cg show F:N+1` to learn what it decorates.

```
$ cd python-project
$ cg find '@functools\.cache' src/app/core/storage.py
src/app/core/storage.py
  60:1  -                             @functools.cache
1 match(es) in 1 file(s)
$ echo $?
0
```

The function is `kind_of`, at line 61.

**Severity: low.** Nothing is wrong or missing, but the one question a decorator search asks (which functions?) goes unanswered, and "-" reads as "at module level".

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-09-29.

## ~~8. `cg errors` finds nothing when lines carry ANSI colour codes~~

**Fixed** in `46dabf8`. Cause: the parsers anchor on `^error`, and the escape sequences sat in front of it. `parse_all` in `src/codegrep/diagnostics.py` now reduces the input to plain text (`rich.text.Text.from_ansi`) before any parser runs.

`docker build` (the legacy builder) wraps every line a `RUN` step writes to stderr in colour codes, so a failing `cargo build` inside a Dockerfile produces lines like `\033[0m\033[91merror[E0308]: ...`. `cg errors` does not strip them, matches nothing, and reports success:

```
$ printf 'error[E0308]: mismatched types\n  --> src/main.rs:71:4\n' | cg errors; echo "exit=$?"
error   src/main.rs:71:4                                E0308  mismatched types
1 error(s), 0 warning(s) from cargo
exit=0
$ printf '\033[0m\033[91merror[E0308]: mismatched types\n  --> src/main.rs:71:4\n' | cg errors; echo "exit=$?"
no diagnostics
exit=0
```

The same applies to any tool forced into colour (`cargo --color=always`, `CLICOLOR_FORCE`, CI logs captured from a TTY).

**Severity: medium.** A failed build reads as "no diagnostics" with exit 0, which is the answer the command exists to rule out; the four real errors in that build log only showed up by reading it raw.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-01.

## ~~9. `cg outline` / `cg show F@name` lose most functions in a C file that uses `Py_BEGIN_ALLOW_THREADS`~~

**Fixed** in `cb0baa3`. Two causes, not one. (1) ast-grep's default C/C++ `function` outline rules (0.45.3 through 0.50.0) only match a `function_declarator` directly under `function_definition`, so every function returning a pointer or C++ reference (`PyObject *f(...)`, `int &g()`) is never listed; cg now passes `src/codegrep/outline_rules.yml` through `--outline-rules`. (2) The bare macros make tree-sitter read the next statement as a K&R function; for C/C++ files that use them, cg re-parses a copy via `--stdin` with each macro replaced by the brace or `;` it expands to, padded to the same width. psutil's C sources went from 206 to 366 functions. Upstream record: `.upstream-issues/ast-grep-outline-skips-c-pointer-returning-functions-2026-10-11.md`.

In psutil's `psutil/arch/osx/cpu.c` (7 top-level `PyObject *` functions, e.g. `psutil_per_cpu_times` at line 376), `cg outline` reports 4 symbols, two of which are `if` statements labelled `fn`, and every `PyObject *psutil_*` function is missing. `cg show F@name` then fails for them, and `cg show F:N` inside one says "no enclosing definition":

```
$ cg outline psutil/arch/osx/cpu.c
psutil/arch/osx/cpu.c C
  98:12    struct vmmeter
  133:1    fn     psutil_find_pmgr_entry  [133-166]
  216:5    fn     if  [216-220]
  226:5    fn     if  [226-231]
4 symbol(s)
$ cg show psutil/arch/osx/cpu.c@psutil_per_cpu_times
error: symbol 'psutil_per_cpu_times' not found in psutil/arch/osx/cpu.c. Known: if, psutil_find_pmgr_entry, vmmeter
$ cg show psutil/arch/osx/cpu.c:376
psutil/arch/osx/cpu.c:356-396 (no enclosing definition; +/-20 line window, 41 lines)
```

The bogus `if` symbols start right after bare `Py_BEGIN_ALLOW_THREADS` / `Py_END_ALLOW_THREADS` lines (statement-like macros with no trailing semicolon; they expand to an unbalanced `{` / `}`), so tree-sitter's error recovery appears to swallow the rest of the file. Not verified by bisecting the file. psutil's C sources use these macros widely since #2939, so this likely affects most of `psutil/arch/`.

**Severity: medium.** Outline silently under-reports with exit 0 and invents `fn if` entries, so it reads as a complete answer; name lookup then fails and forces a `sed` fallback.

Observed with the global `cg`, 2026-10-11.

## ~~10. `name_column` matches the name as a substring, so a short name lands inside another word~~

**Fixed** in `8fc6bb4`. `_name_column` became `_name_position` in `src/codegrep/astgrep.py`: it matches the name only as a whole identifier and searches every line of the symbol's span, not just the first, and `Symbol` gained a `name_line` that `position` and the outline's `line:col` use. The repro now prints `2:1      fn     b  [1-4]`. It falls back to the node's start only when the name is nowhere in the span.

`_name_column` in `src/codegrep/astgrep.py` uses `str.find(name)` on the symbol's first line. When the name is not on that line (GNU-style C puts the return type on its own line), a short name can still match inside another identifier. For a function `b` defined as `PyObject *` / `b(PyObject *self) {`:

```
$ printf 'PyObject *\nb(PyObject *self) {\n    return NULL;\n}\n' > m.c && cg outline m.c
m.c C
  1:4      fn     b  [1-4]
```

Column 4 is the `b` in `PyObject`, so an LSP `hover`/`findReferences` at `1:4` resolves `PyObject`, not `b`. Longer names that do not occur on the first line fall back to column 1 (the return type), which is the documented behaviour, but it is still the wrong token for LSP.

**Severity: low.** Only the column is wrong, and only for names absent from (or embedded in a word on) the definition's first line; the line and span are correct.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-11.

## ~~11. `cg find` drops ripgrep's complaint when part of the tree is unreadable~~

**Fixed** in `c14951b`. Cause: `raw_hits` raised on rg's exit 2 only when there were no hits. It now logs rg's stderr as a warning when there are hits too.

Found while stress-testing the fix for issue 1. A tree with one unreadable directory returns the readable hits with exit 0, and nothing says part of it was never searched. ripgrep itself exits 2 and names the directory:

```
$ chmod 000 tree/locked
$ cg find foo tree; echo "exit=$?"
tree/a.py
  1:5  fn foo                        def foo():
1 match(es) in 1 file(s)
exit=0
$ rg --json foo tree >/dev/null; echo "rg exit=$?"
rg: tree/locked: Permission denied (os error 13)
rg exit=2
```

**Severity: medium.** A partial result reads as the whole one, which is the same kind of silent gap issue 1 was about, one level down.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-12.

## ~~12. `cg find` rejects `--fixed-strings`, `-w` and `--word-regexp`, and passes negative counts to rg~~

**Fixed** in `78f8ebc`. They are now aliases of `--fixed` and `--word`, and `-A/-B/-C` below 0 or `-m` below 1 are usage errors.

Next to issue 4: the fix there added ripgrep's context flags, but ripgrep's own names for the literal and whole-word options still fail, and cg spells whole-word `-W` where rg uses `-w`. A negative count got as far as rg and came back as an rg parse error:

```
$ cg find --fixed-strings 'foo(' d
│ No such option: --fixed-strings (Possible options: --fixed)                  │
$ cg find -w fo d
│ No such option: -w                                                           │
$ cg find foo d -A -1
error: ripgrep failed: rg: error parsing flag --after-context: value is not a valid number: invalid digit found in string
```

**Severity: low.** Loud failures, each costing a retry.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-12.

## ~~13. `cg errors` reads a log with CRLF line endings as "no diagnostics"~~

**Fixed** in `ed86ded`. A regression from the fix for issue 8: `rich.text.Text.from_ansi` keeps only what follows the last `\r` on each line, so a CRLF line comes out empty. `parse_all` now replaces `\r\n` with `\n` before stripping colour. Upstream record: `.upstream-issues/rich-from-ansi-blanks-crlf-lines-2026-10-12.md` (Textualize/rich#4090).

```
$ ruff check --output-format=concise bait.py | sed 's/$/\r/' | cg errors; echo "exit=$?"
no diagnostics
exit=0
```

Every parser handled CRLF when called on its own; only the shared ANSI-stripping step lost it, so `-t ruff` failed the same way.

**Severity: high.** Same failure as issues 3 and 8: a broken build reads as clean with exit 0, here for any log written on Windows or captured from a TTY.

Observed with `cg 0.1.0` (editable, `src/codegrep`), rich 15.0.0, 2026-10-12.

## ~~14. `cg errors` drops diagnostics for paths with spaces or drive letters, and eslint output for most file types~~

**Fixed** in `dfd5a69`. The ruff concise, gcc, tsc and pytest parsers took the path as `[^\s:]+`-style runs, and rustc's `-->` line as `[^:]+`. They now share one pattern that allows spaces and a leading drive letter. The eslint header pattern only accepted `.js/.jsx/.ts/.tsx` made of `[\w./-]`; it now accepts any unindented line ending in an extension.

Stress-testing issue 3: against real ruff output for two files, `my dir/bait.py` and `syn.py`, concise format reports only the two from `syn.py`:

```
$ ruff check --output-format=concise "my dir/bait.py" syn.py | cg errors | tail -1
2 error(s), 0 warning(s) from ruff
```

A matrix of one diagnostic per parser against `src/m.ts`, `my dir/m.ts`, `C:\proj\m.ts` and `./src/m.ts`: ruff, gcc, tsc and pytest dropped the spaced path, and ruff, gcc, pytest and rustc dropped the drive letter. eslint dropped `.mjs`, `.cjs`, `.mts`, `.vue`, `+page.svelte`, `[id]/a.ts` and any path with a space.

**Severity: medium.** Silent and partial: the count looks plausible, so nothing prompts a second look.

Observed with `cg 0.1.0` (editable, `src/codegrep`), ruff 0.16.6, 2026-10-12.

## ~~15. `cg errors` parses nothing from ruff's `grouped` or `pylint` formats~~

**Fixed** in `d86a8f8`. Both formats now have parsers.

```
$ ruff check --output-format=grouped "my dir/bait.py" syn.py | cg errors
no diagnostics
$ ruff check --output-format=pylint "my dir/bait.py" syn.py | cg errors
no diagnostics
```

**Severity: low.** Both are opt-in formats, but a project that sets `output-format` in its ruff config gets them on every run.

Observed with `cg 0.1.0` (editable, `src/codegrep`), ruff 0.16.6, 2026-10-12.

## ~~16. `cg outline` says "no symbols found" for an extensionless script, or for any file it cannot parse~~

**Fixed** in `520b8e5`. ast-grep infers the language from the file name alone and silently leaves out a file it cannot place. A file named explicitly but missing from ast-grep's result is now outlined by content in the language its `#!` line names. Without a shebang it fails with exit 2 and says to pass `--lang`. The shell fallback scan now reads the file through `--stdin`, because ast-grep skips a path whose extension does not match the rule's language, even with `--lang`.

Next to issue 6: the same false "no symbols found", exit 0, for scripts in `bin/` and for files in no language at all, while `cg show` on the same file already said "no parseable structure":

```
$ cg outline noext; echo "exit=$?"            # #!/usr/bin/env bash, 9 functions
no symbols found
exit=0
$ cg outline noext --lang bash; echo "exit=$?"
no symbols found
exit=0
$ cg outline notes.txt; echo "exit=$?"
no symbols found
exit=0
```

**Severity: medium.** Same false statement as issue 6, about executables, which are often the files someone wants an outline of.

Observed with `cg 0.1.0` (editable, `src/codegrep`), ast-grep 0.45.3, 2026-10-12.

## ~~17. `cg find` misattributes multi-line decorators and TypeScript decorators~~

**Fixed** in `f5e9aac`. A hit is now traced back to the line its decorator opened on. If the enclosing symbol's span already starts there, as with TypeScript classes, that symbol is the answer. Otherwise it is the next symbol to start within the same scope.

Stress-testing issue 7, whose fix only looked at lines that themselves start with `@` or `#[`:

```
$ cg find '"/x"|Debug|selector|@Component|@Input' deco.py deco.rs deco.ts
deco.ts
  1:1  field name                    @Component({
  2:3  class Comp                    selector: "x",
  5:3  fn onClick                    @Input() name = "";
deco.py
  6:5   -                             "/x",
deco.rs
  4:5   -                             Debug,
```

`@Component` decorates `Comp`, not the field `name`, and `@Input()` decorates the field `name` on its own line, not `onClick`. The continuation lines `"/x",` and `Debug,` belong to `handler` and `S`.

**Severity: low.** Wrong labels rather than missing ones, but a wrong label is trusted where `-` would have prompted a check.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-12.

## ~~18. `cg outline` misses `T ***f`, misnames a function returning a function pointer, and lists no inline C++ methods~~

**Fixed** in `7aedb14`. The supplemental rules now descend through any number of pointer and reference wrappers. A parenthesized declarator name is reduced to its identifier, and a member rule lists C++ methods defined in the class body. Recorded in `.upstream-issues/ast-grep-outline-skips-c-pointer-returning-functions-2026-10-11.md`.

Stress-testing issue 9:

```
$ cg outline m.c s.cpp
s.cpp Cpp
  1:8      struct C  [1-4]
  5:7      class  K  [5-8]
m.c C
  5:20     fn     names
  7:5      fn     (*get_handler(int k))
  ...
```

`static PyObject ***triple(void)` is missing; `get_handler` is named `(*get_handler(int k))`, so `cg show m.c@get_handler` fails; `struct C { int plain() {...} int *ptr() {...} }` and `class K { void m() {} }` list no members. The statement macros from issue 9 held up, including `Py_BEGIN_CRITICAL_SECTION`, `Py_TRASHCAN_BEGIN/END` and the macros written with a trailing `;`.

**Severity: medium.** Silent under-reporting with exit 0, the same as issue 9, for header-style C++ classes in particular.

Observed with `cg 0.1.0` (editable, `src/codegrep`), ast-grep 0.45.3, 2026-10-12.

## ~~19. `cg outline` positions a symbol on its name used as a type, tag or string~~

**Fixed** in `22347c7`. Matches inside quotes are skipped. On the first match's line and the next, an occurrence followed by `(`, `<`, `{`, `:`, `=`, `;` or the end of the line wins over the first occurrence.

Stress-testing issue 10, whose fix took the first whole-word occurrence in the span:

```
$ cg outline n.c c.ts n.go
n.c C
  1:8      fn     node  [1-5]          # `struct node *` above `node(int x)`
c.ts TypeScript
  1:21     class  Comp  [1-4]          # inside `@Component({ name: "Comp" })`
n.go Go
  5:9      fn     Name                 # the receiver in `func (n Name) Name()`
```

**Severity: low.** As with issue 10, only the column is wrong, but LSP `hover`/`findReferences` at that column resolves a different symbol.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-12.

## ~~20. `cg show` cannot read a file whose extension ast-grep does not know, and has no `--lang` to name it~~

**Fixed** in `34ba7ff`. `cg show` takes `--lang`/`-l`, passed through `resolve` in `src/codegrep/show.py` to the outline as `cg outline --lang` does. On the repro, `cg show -l python …/list.codon:68` now prints `68-72  fn __getitem__ (enclosing method __getitem__, 5 lines)` and `@__iter__` prints `209-215`. An invalid or grammar-less `--lang` exits 2 instead of printing a window. Without `--lang`, the `@SYMBOL` error and the window's reason (`language not recognised, pass --lang`) both name the flag.

Codon's standard library is Python syntax in `.codon` files. `cg outline` reads it once told the language, but `cg show` has no such option, so it falls back to a line window and `FILE@SYMBOL` fails outright:

```
$ cd codon   # a checkout of exaloop/codon @ 45261e0
$ cg outline stdlib/internal/types/collections/list.codon
error: cannot outline stdlib/internal/types/collections/list.codon: ast-grep does not recognise its language. Pass --lang to name it.
exit 2
$ cg outline --lang python stdlib/internal/types/collections/list.codon | head -3
stdlib/internal/types/collections/list.codon Python
  5:1      const  _DEFAULT_LIST_CAPACITY
  8:7      class  List  [8-547]
$ cg show stdlib/internal/types/collections/list.codon@__iter__
error: cannot resolve @__iter__: no parseable structure in stdlib/internal/types/collections/list.codon
$ cg show stdlib/internal/types/collections/list.codon:68
stdlib/internal/types/collections/list.codon:48-88 (no enclosing definition; +/-20 line window, 41 lines)
```

`cg show --help` lists only `--context`, `--window`, `--numbers` and `--json`. The `:68` form prints a guessed window around `__getitem__` (lines 68-72) instead of the function, which is exactly the `sed -n` guess `cg show` exists to replace.

**Severity: low.** Only affects files with an unknown extension; `cg outline --lang` gives the line ranges, and a manual read of that range works around it.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-14.

## ~~21. `cg show FILE@NAME` does not find a C++ method by its bare name, though the error lists it qualified~~

**Fixed** in `8cbb6b2`. `_find_symbol` in `src/codegrep/show.py` falls back, after exact and dotted matches, to the one symbol whose name ends in `::NAME`. On the repro, `cg show …/scoping.cpp@visitName` prints `867-945  fn ScopingVisitor::visitName`. When several scopes define the name (`Visitor::visitCall`, `Printer::visitCall`), it exits 2 with `symbol 'visitCall' is ambiguous` and lists both, instead of the truncated `Known:` list.

In a C++ file, `@NAME` only matches the qualified out-of-line name. The error message lists the symbol it could have matched, so the lookup knows the method exists:

```
$ cd codon   # a checkout of exaloop/codon @ 45261e0
$ cg show codon/parser/visitors/scoping/scoping.cpp@visitName
error: symbol 'visitName' not found in codon/parser/visitors/scoping/scoping.cpp. Known: ScopingVisitor::apply, ScopingVisitor::findDominatingBinding, ..., ScopingVisitor::visitName, format_as
$ cg show codon/parser/visitors/scoping/scoping.cpp@ScopingVisitor::visitName | head -1
codon/parser/visitors/scoping/scoping.cpp:867-945  fn ScopingVisitor::visitName (definition of ScopingVisitor::visitName, 79 lines)
```

For Python files a bare method name resolves (issue 20 uses `@__iter__`), so the same habit fails silently differently per language. When the bare name is a unique suffix of one known symbol (`::visitName`), it is presumably what was meant.

**Severity: low.** The error lists the qualified name, so the retry is one step; it costs a round trip each time.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-15.

## ~~22. `cg show FILE:N` on a trait impl inside a nested Rust `mod` returns the whole module, and `cg outline` lists none of its impls~~

**Fixed** in `bb09cd6`. `_with_module_bodies` in `src/codegrep/astgrep.py` outlines each inline module body again as if it were a file, with everything outside the bodies blanked so byte offsets and lines are unchanged, and recurses into modules nested in those. On the repro, `cg show …/item.rs:3060` prints `3060-3070  impl ItemFn (enclosing object ItemFn, 11 lines)`, and `cg outline` lists every impl in `mod printing` with its `to_tokens`. A bodiless `mod name;` and directory outlines are left as they were.

syn's `src/item.rs` keeps its `ToTokens` impls in `mod printing { ... }`. Line 3060 is `impl ToTokens for ItemFn {`, but `cg show` resolves it to the enclosing module (559 lines), and `cg outline` stops at the module:

```
$ f=~/.cargo/registry/src/index.crates.io-1949cf8c6b5b557f/syn-2.0.119/src/item.rs
$ cg show $f:3060 | head -1
.../syn-2.0.119/src/item.rs:2981-3539  mod printing (enclosing module printing, 559 lines)
$ cg outline $f | grep -c 'ToTokens'
0
$ cg outline $f | grep printing
  2981:5   mod    printing  [2981-3539]
```

Exit status 0 both times. The impls at the top level of a file are outlined (`cg outline` on kani's `contracts/initialize.rs` lists `impl ContractFunctionState [16-29]` and its methods), so it is the nesting inside a `mod` that loses them. The impl at 3060 is 11 lines; the read that came back was 559.

**Severity: medium.** It returns a correct-looking result 50x the size asked for, with no hint that a narrower symbol exists; reading the impl needed `sed -n` on the grep'd line.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-18.

## ~~23. `.hlsl` and `.hlsli` files are not mapped to a language, so `cg outline` refuses them and `cg find` cannot name enclosing symbols~~

**Fixed** in `83d6476`. `.hlsl` and `.hlsli` map to `cpp` in `_EXT_LANG` (`src/codegrep/astgrep.py`) and `_LANG_GLOBS` (`src/codegrep/search.py`). Since ast-grep skips an extension it was not built with even under `--lang`, a bundled `src/codegrep/sgconfig.yml` adds them through `languageGlobs` and is passed with `--config` to every ast-grep call. File and directory outlines, `cg ast` and `cg find --lang cpp` now reach shaders, and `cg find GetTerrainHeight` names `fn main` as the enclosing symbol.

HLSL is C-like and parses usefully as C++, but `cg` does not map the extensions, so every shader file needs `--lang` spelled out:

```
$ cd .research/repos/cs/package/Shaders     # Community Shaders source
$ cg outline Lighting.hlsl
error: cannot outline .../Lighting.hlsl: ast-grep does not recognise its language. Pass --lang to name it.
$ echo $?
2
$ cg outline --lang cpp Lighting.hlsl | head -2
Lighting.hlsl Cpp
  36:8     struct VS_INPUT  [36-59]
$ cg find GetTerrainHeight .
Lighting.hlsl
  1383:38  -   unusedHeight = ExtendedMaterials::GetTerrainHeight(...)
```

`cg find` still matches, but the enclosing-symbol column is `-` for every HLSL hit, which is the information `cg find` exists to add.

**Severity: low.** `--lang cpp` works for `outline`; but a shader codebase (Community Shaders ships 114 `.hlsl`/`.hlsli` files) loses the enclosing symbols on every `find`, and the first `outline` always fails.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-20.

## ~~24. `cg show FILE@name` on a C++ member declared in-class and defined out of line returns the one-line declaration, labelled "definition"~~

**Fixed** in `943ff63`. `_out_of_line` in `src/codegrep/show.py`: when an exact or dotted match is a member of `Parent` and the outline has `Parent::name` (or `…::Parent::name`), that out-of-line definition is returned, since C++ forbids defining a member twice. On the repro shape, `@parse` prints `8-12  fn TableParser::parse`; a member with an inline body (`@count`) and a lookalike scope (`OtherTableParser::parse` is not `TableParser::parse`) are unchanged.

When a struct declares a member function and the definition follows outside the class
(`CreatureTable CreatureTableParser::parse(...) { ... }`), the bare name resolves to the in-class
declaration and reports it as the definition:

```
$ cd skyrim-mod/runtime
$ cg show core/src/creatures.cpp@parse | head -2
core/src/creatures.cpp:77  fn parse (definition of parse, 1 lines)
77|     static CreatureTable parse(const toml::table& root);
$ cg show "core/src/creatures.cpp@CreatureTableParser::parse" | head -1
core/src/creatures.cpp:117-175  fn CreatureTableParser::parse (definition of CreatureTableParser::parse, 59 lines)
$ cg outline core/src/creatures.cpp | grep parse
    77:26    fn     parse
  117:15   fn     CreatureTableParser::parse  [117-175]
```

The qualified name works; the bare name picks the declaration even though the only body is the
out-of-line one, and the header line calls a 1-line prototype a "definition".

**Severity: medium.** The answer looks complete and is the wrong symbol: a reader asking for the
function body gets its prototype, with no hint that a 59-line definition exists. For C++ the bare
name should prefer the symbol with a body, or list both.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-20.

## ~~25. redscript (`.script`, `.reds`) is not mapped to a language, and `--lang swift` names every function `tion`~~

**Fixed** in `d9ebe48`. `.script` and `.reds` map to `swift` in `_EXT_LANG`, `_LANG_GLOBS` and `sgconfig.yml`. Before ast-grep parses one, `src/codegrep/redscript.py` rewrites its declarations into the nearest Swift (`function`/`event`/`cast`/`operator` headers, modifiers Swift lacks, `extends`, `default`/`hint` fields, `weak<T>`, `T[ 8 ]`, attribute lines, enum members) and empties function bodies, line for line, so nothing inside a body can end the class. Signatures are read back from the real file, and a directory outline lists every top-level name, since redscript marks no type `public`. On all 2077 files of `Cyberpunk-Scripts` it recovers every one of the 53748 function, event, class, struct and enum declarations; `cg show FILE@OnGameAttach` returns lines 62-83.

Cyberpunk 2077's decompiled scripts (`CDPR-Modding-Documentation/Cyberpunk-Scripts`, 2077 `.script` files) and redscript mods (`.reds`) use a Swift-like syntax: `public export function OnGameAttach()`, `class NPCStatesComponent extends AINPCStatesComponent`. `cg` refuses them without `--lang`, and the nearest grammar mis-parses the `function` keyword:

```
$ cd Cyberpunk-Scripts/scripts
$ cg outline cyberpunk/NPC/components/npcStateComponent.script
error: cannot outline cyberpunk/NPC/components/npcStateComponent.script: ast-grep does not recognise its language. Pass --lang to name it.
$ cg outline --lang swift cyberpunk/NPC/components/npcStateComponent.script | sed -n 4,6p
  29:7     class  NPCStatesComponent  [29-587]
    62:2     fn     tion  [62-83]
    85:2     fn     tion  [85-88]
$ sed -n 62p cyberpunk/NPC/components/npcStateComponent.script
	public export function OnGameAttach()
$ cg outline --lang rust cyberpunk/NPC/components/npcStateComponent.script | sed -n 5,6p
    5:6      propertym_upperBodyState
    6:6      propertym_upperBodyStateValid
```

Swift gets the classes and line ranges right but labels every method `tion` (it reads `func` and leaves the rest as the name), so `cg show FILE@OnGameAttach` cannot find anything. Rust and Kotlin are worse.

**Severity: low.** Class ranges from `--lang swift` are usable for `sed`-free reading; but method names, `cg show FILE@name` and enclosing symbols in `cg find` are all lost on a whole game's script corpus.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-27.

## ~~26. `cg find` rejects `-n` and `-r`, the two flags of the `grep -rn` habit it replaces~~

**Fixed** in `9cdff05`. `-n`/`--line-number` and `-r`/`-R`/`--recursive` are hidden options of `cg find` that change nothing, so `cg find -rn PAT` prints the same as `cg find PAT`.

`cg find` is advertised as the replacement for `grep -rn`, and #4 and #12 already accept grep's context, type, `-F` and `-w` flags. The two flags in the habit itself are still usage errors, though `cg find` always recurses and always prints line numbers:

```
$ cg find -rn _EXT_LANG src
Usage: cg find [OPTIONS] {pattern} [paths]...
Try 'cg find --help' for help.
╭─ Error ──────────────────────────────────────────────────────────────────────╮
│ No such option: -r                                                           │
$ cg find -n _EXT_LANG src            # exit 2
│ No such option: -n                                                           │
$ cg find --line-number _EXT_LANG src
│ No such option: --line-number                                                │
```

**Severity: low.** It is a loud failure, not a silent one, but it costs a retry every time the habit fires, and the habit is exactly the one `cg find` exists to replace.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-27.

## ~~27. `.h` is outlined as C, so every C++ `enum class` in a header is named `class` and loses its range~~

**Fixed** in `d565ccd`. A `.h` that ast-grep outlines as C is re-parsed as C++ when a `.cpp`, `.cc`, `.cxx` or `.c++` of the same name sits beside it, or, with no `.c` beside it, when its code (comments and string literals dropped) has `namespace`, `template <`, an access label, `using namespace`, `enum class`, a class definition, `std::` or an extensionless standard include. The outline then says `Cpp` and lists what `--lang cpp` gave in the record above (`ACTOR_LIFE_STATE [7-18]` with its enumerators); checked on a trimmed copy of `ActorState.h` in `tests/fixtures/cpp_header`, not on the CommonLibSSE-NG tree. `--lang c` is never overridden. Of CPython's 647 headers, 4 switch, all dual C/C++ headers with the same symbols under either grammar; sqlite and libseccomp switch none.

A C++ header is parsed with the C grammar by default. In C++-only syntax the C parser recovers badly: `enum class ACTOR_LIFE_STATE : std::uint32_t { ... }` comes out as an `enum` named `class`, with no line range and none of its enumerators. CommonLibSSE-NG's `include/RE/` (a few thousand `.h` files, all C++) is affected throughout:

```
$ cd CommonLibSSE-NG/include/RE      # alandtse/CommonLibSSE-NG @ 07dadea
$ cg outline A/ActorState.h | sed -n 2,3p
  7:7      enum   class
  20:7     enum   class
$ sed -n 7p A/ActorState.h
	enum class ACTOR_LIFE_STATE : std::uint32_t
$ cg outline --lang cpp A/ActorState.h | sed -n 2,4p
  7:13     enum   ACTOR_LIFE_STATE  [7-18]
    9:3      field  kAlive
    10:3     field  kDying
```

Structs and member functions in the same file come out right under the C grammar, so the outline looks plausible, and only the six enums are wrong. Nothing says the file was parsed as C.

**Severity: medium.** The wrong output looks valid: six symbols called `class` with no range, in a header whose whole point is those enums. `--lang cpp` fixes it, but only if the reader already suspects the grammar. A `.h` with `namespace`, `class`, `template` or `enum class` in it (or a sibling `.cpp`) is C++.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-27.

## ~~28. GDScript (`.gd`) is not supported, and `--lang python` gives a near-empty outline that looks valid~~

**Fixed** in `1f02035`. `src/codegrep/gdscript.py` outlines `.gd` files (and any file named with `--lang gdscript`) with py-tree-sitter and the `tree-sitter-gdscript` wheel: `class_name`, signals, enums, constants, variables, functions and inner classes with their members. Directories are walked for `.gd` files with `rg --files`. `cg show` and `cg find` follow from the outline, `cg find --lang gdscript` globs `*.gd`, and `cg ast` refuses GDScript with a reason, since ast-grep still cannot parse it. `cg outline main.gd` lists 82 symbols; the project's directory outline, 595. py-tree-sitter is held below 0.26, whose 0.26.0 release segfaults walking the tree (`.upstream-issues/py-tree-sitter-point-use-after-free-segfault-2026-11-03.md`).

Godot's GDScript has no grammar in `cg`. Outlining a `.gd` file fails, and the nearest-looking override parses it as Python, which recovers on two top-level lines and silently drops every `func`:

```
$ cd godot-game      # a Godot 4.7 project, main.gd is ~600 lines
$ cg outline main.gd; echo "exit $?"
error: cannot outline main.gd: ast-grep does not recognise its language. Pass --lang to name it.
exit 1
$ cg outline --lang python main.gd
main.gd Python
  22:7     const  WALL_ORDER
  24:5     var    reader
```

**Severity: low.** The refusal is honest. The `--lang python` output is not: it looks like a complete outline of a file with two symbols. A tree-sitter grammar exists (`tree-sitter-gdscript`, PrestonKnopp/tree-sitter-gdscript), so `.gd` could be mapped properly.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-10-28.

## ~~29. A C prototype is missing from the outline, and each `struct T` parameter in it is listed as a struct, all at the first one's column~~

**Fixed** in `beee7da`. `cg-c-prototype` and `cg-cpp-prototype` in `src/codegrep/outline_rules.yml` list a top-level declaration whose declarator is a function's own, directly or under pointer or reference wrappers, so `int point_dist(...)` and `const char *name_of(...)` are listed; `int (*fp)(int);` stays a variable and a prototype inside a function body is not listed. In C, the bundled `c-global-variable` rule claims `char *f(void);` first as a variable, and `_c_family_items` in `src/codegrep/astgrep.py` re-kinds it. The same function drops a struct, union, enum or class specifier with no body unless it is a whole forward declaration (`struct opaque;`). The repro now lists `struct point` and `fn point_dist` (3:5). On CPython 3.14's 306 installed headers: 3,243 prototypes added, 375 re-kinded from variable, 218 struct and 5 enum references dropped, none of them definitions; on libstdc++'s `bits/`, 748 added and 68 references dropped. The bundled-rule gaps are recorded in `.upstream-issues/ast-grep-outline-c-prototypes-missing-and-type-references-listed-2026-11-04.md`.

A top-level function declaration (a prototype, as in every header) is not outlined. The `struct point` types in its parameter list are, one per parameter, with no range, and both are placed on the first parameter's `struct`:

```
$ printf 'struct point { int x; };\n\nint point_dist(const struct point *a, const struct point *b);\n' > p.h
$ cg outline p.h; echo "exit $?"
p.h C
  1:8      struct point
    1:20     field  x
  3:29     struct point
  3:29     struct point
4 symbol(s)
exit 0
```

Raw `ast-grep outline --json=compact p.h` (0.51.0) returns the same three `struct_specifier` items, at columns 0, 21 and 44, and nothing for `point_dist`, so the entries come from ast-grep's default C rules. The shared `3:29` is `cg`'s: the name search for the second parameter finds the first `point` on the line.

**Severity: medium.** A header outline is mostly prototypes. Here it lists none of them and, in their place, one false `struct` per struct-typed parameter, which in a real header (CPython's `Include/`, most of `libseccomp`) outnumbers the real definitions. Seen while fixing 27, on `tests/fixtures/cpp_header/plain_c/plain.h` before its prototype was dropped.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-11-03.

## ~~30. `.svelte` files cannot be outlined without `--lang`, and with `--lang typescript` the markup is silently missing~~

**Fixed** in `49240c5`, with `bd1d58d` for the props. `src/codegrep/svelte.py` finds the `<script>` bodies with tree-sitter-svelte; ast-grep outlines them from stdin as their own language (`lang="ts"`, else JavaScript) with the rest of the file blanked, so lines and columns are the real file's. `{#snippet}` blocks are listed as definitions (kind `snippet`), also when passed to a child component, and a nested one is its parent's member. The header says `Svelte`, and `--lang typescript` or `javascript` on a `.svelte` still reads it as a component. Props destructured from `$props()` were missing too, since ast-grep lists no destructured binding in any TypeScript or JavaScript file; `bd1d58d` lists each one (`.upstream-issues/ast-grep-outline-ts-destructuring-missing-or-named-for-pattern-2026-11-04.md`). Directory outlines walk `.svelte` files, `cg find --lang svelte` searches them, and `cg ast` refuses them with a reason. `src/App.svelte` there now outlines to 54 symbols under `Svelte`. On 314 local components no script definition that `--lang typescript` found is lost (the differences are 3 corrupt files, `{@const}` template locals and markup misread as TypeScript), and 242 destructured bindings are added.

Seen 2026-11-04 in a Svelte GUI crate (`crates/app-gui`), cg 0.1.0:

```
$ cg outline src/App.svelte; echo "exit=$?"
error: cannot outline src/App.svelte: ast-grep does not recognise its language. Pass --lang to name it.
exit=2
$ cg outline --lang typescript src/App.svelte | head -3
src/App.svelte TypeScript
  54:11    const  MAX_LOG_ENTRIES
  59:11    const  showDevPanel  [59-67]
```

With `--lang typescript` the `<script>` block's definitions come out at correct lines, but nothing says that the template and `<style>` were skipped, and the header claims the whole file is TypeScript.

**Severity:** medium. Svelte is the default frontend stack in these projects, so every component falls back to `grep`/`sed`.

Why it matters: the error suggests `--lang` as the fix, and the output then looks like a complete outline of the file.

## ~~31. `cg errors` reports "No diagnostics" and exits 0 for a `cargo test` log with a failing test~~

**Fixed** in `68a8a22`. `parse_rustc` reports each panic at its `panicked at file:line:col` location, with the Rust 1.73+ message from the next lines, or the pre-1.73 quoted message (one line or several), and with or without the thread id. A panic is named after the `---- NAME stdout ----` section it is in, so a doctest's, which panics on thread `main`, is reported once under the doctest's name. A failing test with no panic (one returning `Err`) is reported without a location, with its `Error:` line. cargo's `test failed, to rerun pass --lib` is dropped. The repro now gives `error crates/app-core/tests/embedded_ledger.rs:24:5 ledger_docs_are_current docs/ledger.md is out of date`; checked on rustc 1.101.0-nightly logs of `cargo test`, `cargo test -q` and a doctest (`tests/fixtures/diagnostics/cargo-test-*.txt`). The exit code is still 0 even when errors are reported, which is recorded as 35.

Seen 2026-11-04 in a Rust workspace, cg 0.1.0. The log is `cargo test -q --workspace`, which exited 101 with one failure:

```
$ printf '%s\n' 'ledger_docs_are_current --- FAILED' '' "thread 'ledger_docs_are_current' (2504122) panicked at crates/app-core/tests/embedded_ledger.rs:24:5:" 'docs/ledger.md is out of date' '' 'failures:' '    ledger_docs_are_current' 'test result: FAILED. 2 passed; 1 failed; 0 ignored' | cg errors; echo "exit=$?"
No diagnostics
exit=0
```

The `panicked at <file>:<line>:<col>:` line has the same location shape as a rustc diagnostic, and the message is on the next line. `--tool cargo` gives the same result.

**Severity:** high. The help says `cg errors` replaces grepping build/test output, and a failing test suite then reads as clean. A caller that trusts the exit code or the "No diagnostics" line moves on with a red suite.

Why it matters: Rust test failures are the most common thing piped into it after build errors, and the panic location is the one line a reader needs.

## ~~32. A C++ name that spans lines, or follows an unexpanded macro, is outlined with the newline and the type in it~~

**Fixed** in `23b1a6a`. `src/codegrep/cdecl.py` cleans every C and C++ item and member name: comments and preprocessor lines inside it are dropped, a line break after `::` is joined, and the last token outside `<>`, `()` and `[]` is kept, so a macro-shifted return type falls away; an operator keeps all its words and its class (`A::operator new`). A rejoined qualified name is positioned at its last part. The repro now lists `basic_string<T>::swap` (5:3) and `minmax` (9:3), and `cg show names.hpp@swap` returns the out-of-line definition: `_out_of_line` in `src/codegrep/show.py` now compares names without template arguments, which also fixes a class template member defined out of line on one line. Across libstdc++'s `bits/` and CPython's headers, 0 of 19,330 names hold a newline or whitespace outside brackets other than in an operator name.

Seen 2026-11-04 while checking 29 on libstdc++'s `bits/` headers, cg 0.1.0:

```
$ printf 'template <class T> struct basic_string { void swap(basic_string&); };\n\ntemplate <class T>\nvoid basic_string<T>::\n  swap(basic_string& s) {}\n\n#define CONSTEXPR constexpr\nCONSTEXPR pair<int, int>\n  minmax(int a, int b);\n' > names.hpp
$ cg outline names.hpp; echo "exit=$?"
names.hpp Cpp
  1:27     struct basic_string
    1:47     fn     swap
  4:1      fn     basic_string<T>::
  swap  [4-5]
  8:1      fn     pair<int, int>
  minmax  [8-9]
4 symbol(s)
exit=0
```

The names are `'basic_string<T>::\n  swap'` and `'pair<int, int>\n  minmax'`. The first is a qualified name broken across lines. In the second, tree-sitter reads `CONSTEXPR` as the type, because it cannot expand the macro, and `pair<int, int> minmax` becomes the declarator. In libstdc++'s 189 `bits/` headers, 403 function names carried whitespace before 29 was fixed, and 433 after it (the prototypes add 30 at the same rate). `cg show F@swap` cannot find either one, and the outline breaks its own one-line-per-symbol layout.

**Severity:** medium. Out-of-line member definitions and macro-prefixed declarations (`_GLIBCXX20_CONSTEXPR`, `Q_DECL_EXPORT`, `API_EXPORT`) are common in C++ code.

Why it matters: the name is the lookup key for `cg show` and the text an LSP call is aimed at, and here it is neither.

## ~~33. C typedefs, function-pointer variables, and a struct defined in a variable's declaration are not outlined~~

**Fixed** in `34c5a3a`. `cg-c-typedef` in `src/codegrep/outline_rules.yml` lists a typedef as a `type` named by its declarator (also through `*`, `[N]` and a function pointer's parentheses), with an anonymous body's fields and enumerators, and any named struct defined in it, as members. A typedef of a named struct with a body keeps the struct's own item and adds the typedef name beside it (`cg-c-typedef-name`). `cg-c-function-pointer-variable` lists `handler`, with or without an initializer, and `cg-c-prototype` now also lists a function returning a function pointer. `_specifiers_in_variables` in `src/codegrep/astgrep.py` re-outlines a struct defined in a variable's declaration, so `struct node` is listed before `head`. The repro now lists `point_t`, `anon_t`, `cmp_fn`, `node` and `handler`. CPython 3.14's headers gain 584 typedefs. C++ typedefs and `using` aliases are not covered.

Seen 2026-11-04 while fixing 29, cg 0.1.0:

```
$ printf 'typedef struct point { int x; } point_t;\ntypedef struct { int y; } anon_t;\ntypedef int (*cmp_fn)(const void *, const void *);\nstruct node { int v; } head;\nstatic int (*handler)(int);\n' > types.h
$ cg outline types.h; echo "exit=$?"
types.h C
  1:16     struct point
    1:28     field  x
  4:24     var    head
3 symbol(s)
exit=0
```

None of the three typedef names (`point_t`, `anon_t`, `cmp_fn`) is listed, `struct node` is hidden inside the `head` variable that declares it, and `handler` is missing entirely. Raw `ast-grep outline` 0.51.1 gives the same: its C rules have no `type_definition` rule, an item nested in another is not listed, and `c-global-variable` needs an identifier reachable through the declarator, which a `parenthesized_declarator` hides.

**Severity:** medium. `typedef struct { ... } name_t;` is how most C libraries name their types, so a header outline loses most of them.

Why it matters: the outline looks complete, and `cg show types.h@anon_t` finds nothing to show.

## ~~34. A TypeScript type alias is outlined as a `struct`, and a typed `let` as a `const`~~

**Fixed** in `6baf04b`. `_js_kind` in `src/codegrep/astgrep.py` kinds a type alias `type`, so `--kind type` finds it, and kinds every constant or variable by its declaration's own keyword: the one at the item's start, the one right before a first declarator, or, for a later declarator, the keyword of the declaration range from an `ast-grep scan`, so a `let` inside a string literal earlier in the statement does not mislead it. The repro now lists `type Rating` and `var typed`. On 314 local Svelte components, 21 type aliases changed from `class` to `type` and typed `let`s from `const` to `var`; nothing else changed.

Seen 2026-11-04 while fixing 30, cg 0.1.0:

```
$ printf "type Rating = 'a' | 'b';\nlet typed: number = 1;\n" > kinds.ts
$ cg outline kinds.ts; echo "exit=$?"
kinds.ts TypeScript
  1:6      struct Rating
  2:5      const  typed
2 symbol(s)
exit=0
```

`--json` gives `"kind": "class"`, `"raw_kind": "struct"` for `Rating`, so `cg outline --kind type` leaves it out and `--kind class` includes it. ast-grep's `ts-top-level-const-typed` rule does not check the keyword, which is why `typed` is a constant (recorded in `.upstream-issues/ast-grep-outline-ts-destructuring-missing-or-named-for-pattern-2026-11-04.md`; destructured bindings were fixed in `bd1d58d`, a plain typed `let` was not).

**Severity:** low. The name and position are right; the kind is wrong.

Why it matters: kind filters (`--kind`) silently include or drop these symbols.

## ~~35. `cg errors` exits 0 when it reports errors~~

**Fixed** in `84d83a4`. `cg errors` exits 1 when it reports at least one error (with `--json` too, and after `--no-warnings`), 0 when it reports only warnings and notes or nothing, and 2 on a usage error, as linters do; `--help` says so. Chosen over grep's convention (0 on a match) because the command reports problems rather than matches, and `cmd 2>&1 | cg errors && next` should stop on a broken build.


Seen 2026-11-04 while fixing 31, cg 0.1.0:

```
$ printf 'error[E0308]: mismatched types\n  --> src/main.rs:5:9\n' | cg errors; echo "exit=$?"
error   src/main.rs:5:9                                 E0308  mismatched types
1 error(s), 0 warning(s) from cargo
exit=0
```

The exit code is the same for a clean log and for one with errors, so a script cannot branch on it: `cargo build 2>&1 | cg errors && deploy` deploys either way. The help does not say what the exit code means.

**Severity:** medium. Whether to exit non-zero on errors is a design choice (grep exits 0 on a match), but it is not documented, and 31's record assumed callers trust it.

Why it matters: `cg errors` replaces a `grep '^error'` filter, and `grep -q '^error'` gives scripts exactly this signal.

## ~~36. TypeScript and JavaScript `var` declarations are not outlined~~

**Fixed** in `17ed1da`. `cg-JS_ID-var` and `cg-JS_ID-var-function` in `src/codegrep/outline_rules_js.yml` list a top-level `var` declarator as a variable, or as a function when its value is an arrow or function expression; one in a function body or a `for` head is not listed. The JavaScript-family rules are now written once and expanded per language into a content-hashed file under `~/.cache/codegrep`. The destructuring rules moved there and now say `isExported` only inside an `export_statement`, so a directory outline (exports only) no longer lists unexported bindings. The repro now lists `v` and `w`.

Seen 2026-11-04 while fixing 34, cg 0.1.0:

```
$ printf 'var v = 1;\nvar w: number = 2;\n' > var.ts
$ cg outline var.ts; echo "exit=$?"
no symbols found
exit=0
```

The same for `var v = 1;` in a `.js` file. Raw `ast-grep outline` 0.51.1 prints `nothing found`: its TypeScript and JavaScript rules match `lexical_declaration` (`let`, `const`) and never `variable_declaration` (`var`). A destructuring `var { a } = o;` is listed, by `cg-*-destructured`.

**Severity:** medium. `var` is rare in new TypeScript but common in older JavaScript, bundled or generated code, and Svelte 3/4 compiler output.

Why it matters: "no symbols found" reads as an empty file.

## ~~37. A C++ method declared in a class that returns a pointer or reference is listed as a field~~

**Fixed** in `25c557d`. `_cpp_members` in `src/codegrep/astgrep.py` re-kinds a field member whose name is followed by `(` in its declaration as a method, and a method named in parentheses (a function-pointer field, which ast-grep listed as a method named `(*cb)`) as a field named by its last identifier; `cg-cpp-pointer-member-method` lists pointer-returning methods no default rule matches, such as `void *operator new(size_t)`. The repro now lists `f`, `g` and `h` as methods. libstdc++ `bits/`: 69 members field to method, 33 operators added, each checked by its declaration line.

Seen 2026-11-04 while fixing 32, cg 0.1.0:

```
$ printf 'struct A {\n  void *f();\n  int &g();\n  int h();\n};\n' > members.hpp
$ cg outline members.hpp; echo "exit=$?"
members.hpp Cpp
  1:8      struct A  [1-5]
    2:9      field  f
    3:8      field  g
    4:7      fn     h
4 symbol(s)
exit=0
```

Raw `ast-grep outline` 0.51.1 gives `method: h` and `field: f, g`. Its `cpp-member-method` rule requires the declaration's declarator to be a `function_declarator`; a pointer or reference return type wraps it, and `cpp-member-field` then claims the declaration as a field. This is the in-class form of the pointer-returning gap in `.upstream-issues/ast-grep-outline-skips-c-pointer-returning-functions-2026-10-11.md`. `void* operator new(size_t)` declared in a class is missing for the same reason.

**Severity:** medium. `cg outline --kind method` leaves these methods out, and every C++ class with pointer-returning accessors is affected.

Why it matters: the member is listed, so nothing looks missing, but under the wrong kind.

## ~~38. C++ typedefs and `using` aliases are not outlined~~

**Fixed** in `85a8866`. Found 2026-11-04 after 33, which covered C only, cg 0.1.0:

```
$ printf 'typedef int myint;\nusing V = std::vector<int>;\nstruct C { using value_type = int; typedef int size_type; };\n' > a.hpp
$ cg outline a.hpp
a.hpp Cpp
  3:8      struct C
```

Neither the typedef, the alias nor the member aliases were listed; ast-grep 0.51.1 has no C++ rule for `type_definition` or `alias_declaration`. The C typedef rules are now written once in `src/codegrep/outline_rules_c.yml` and expanded for C and C++, and `cg-cpp-using-alias` and `cg-cpp-member-alias` list aliases at namespace scope and in classes, all as types. libstdc++ `bits/` gains 600.

**Severity:** medium. Containers and iterators are mostly member type aliases.

## ~~39. `cg show FILE@name` fails for names with `~`, `<`, `'`, `$` or `@`~~

**Fixed** in `1b5c71b`. Found 2026-11-04 by an outline sweep over local source checkouts, cg 0.1.0:

```
$ cg show Chrome.cpp@Chrome::~Chrome; echo "exit=$?"
error: no such file: Chrome.cpp@Chrome::~Chrome
exit=2
```

The same for `@operator<<`, `@Wrap<T>`, `@PerlConfig<'_>` and `@$` (a JS identifier): the symbol part of a target was `[\w.:*]+`. Each `@` is now tried from the right, the first whose left side is an existing file wins (a path such as `node_modules/@scope/x.ts` still works), and `FILE:LINE` is matched first.

**Severity:** high. `cg show` could not read names its own outline listed.

## ~~40. An empty or non-UTF-8 file "does not recognise its language"~~

**Fixed** in `ae75171`. Found 2026-11-04 by the sweep, cg 0.1.0:

```
$ : > empty.py; cg outline empty.py; echo "exit=$?"
error: cannot outline empty.py: ast-grep does not recognise its language. Pass --lang to name it.
exit=2
```

ast-grep skips an empty file and a file that is not UTF-8 (CPython's Latin-1 test modules). The fallback now also tries the file's extension and reads a non-UTF-8 file with replacement characters; `empty.py` gives "no symbols found" and exit 0.

**Severity:** low. The message sent the caller after the wrong fix.

## ~~41. A multi-line Rust `impl` name keeps its newlines and comments, and a multi-line C++ specialisation is placed on a continuation line~~

**Fixed** in `a35200f`. Found 2026-11-04 by the sweep, cg 0.1.0: `impl<T> Trait for S<\n    // comment\n    T,\n> {}` was named with the newlines and the comment, and `ExclusiveScanImpl<T, Sum, std::integer_sequence<...>>` (tinyceres) was placed at 77:31, the closing line, since the position fallback split the name at its last `::`, inside the template arguments. Names with a newline are now put on one line (`S<T>`), and the fallback strips template arguments before taking the last part, so the specialisation is at 74:8.

**Severity:** low.

## ~~42. A typedef through a calling-convention macro is named after the macro, and an `extern "C"` typedef is listed as a function~~

**Fixed** in `3393c62`. Found 2026-11-04 by the sweep (Tracy's profiler), cg 0.1.0: `typedef LONG (WINAPI *t_Fn)(int);` was named `WINAPI`, and `extern "C" typedef BOOL (WINAPI *t_X)(void);` was a function named `(WINAPI *t_X)`. The typedef rules skip a `type_identifier` inside an `ERROR` (where tree-sitter puts the unknown macro), and `extern "C"` before `typedef` is blanked before the re-parse, since tree-sitter-c's `linkage_specification` has no typedef body (`.upstream-issues/tree-sitter-c-extern-c-typedef-misparsed-2026-11-04.md`).

**Severity:** low.

## ~~43. C++ variables are not outlined~~

**Fixed** in `78ec511`. Found 2026-11-04 while fixing 42, cg 0.1.0: ast-grep 0.51.1's C++ rules have no variable rule, so `int counter;`, `static T x = ...;`, variable templates and `int S::count = 0;` were never listed. `cg-cpp-global-variable` lists them (the last as `S::count`), and a class defined in a variable's declaration is outlined beside it. libstdc++ `bits/` gains 481 at the top level.

**Severity:** medium.

## ~~44. A region or visibility macro breaks whole C++ classes~~

**Fixed** in `645ee88`. Found 2026-11-04 while checking 43 on libstdc++, cg 0.1.0: `_GLIBCXX_BEGIN_NAMESPACE_VERSION` alone on a line made tree-sitter read it and the whole class after it as one declaration (`node_handle.h` listed `_Node_handle_common`'s members at the top level and no class), and `namespace std _GLIBCXX_VISIBILITY(default)` can leave a file one `ERROR`. Region macros (`*_BEGIN*`/`*_END*` words alone on a line, not after a `,`) become `;` and the namespace macro is blanked; since a rewrite can also tip a fragile `#if`/`#else` file into a worse parse, the parse with the most non-variable items is kept. This also exposed that a class whose head spans lines was dropped as a bare reference (`class map` in `stl_map.h`), now fixed by reading the body from the source range. libstdc++ `bits/`, every level: 12,300 to 15,358 names; CPython's headers 9,266 to 9,356, none lost.

**Severity:** high. Every libstdc++ header uses these macros, as do GLib, Qt and most C libraries with `extern "C"` guards.

## ~~45. In Eigen's MSA `MathFunctions.h`, a function body full of declaration macros is listed as a function named `(Packet4f)`~~

**Fixed** in `2ed5449`. The trigger was the `static` before each `EIGEN_DECLARE_CONST_Packet4f(name, value);` local, not the `EIGEN_DEFINE_FUNCTION_ALLOWING_MULTIPLE_DEFINITIONS` specifier: a minimal repro is two `static FOO_CONST(a, 1);` lines in one function, which made it swallow the next function. `_STATIC_MACRO_DECLARATION` in `src/codegrep/astgrep.py` blanks the storage specifiers before an indented `UPPER_Name(...);` to their width, leaving a call statement; a file-scope `static DEFINE_MUTEX(m);` and a C++ local `static Foo(x);` are untouched. The file now lists its 7 functions. On 1,504 C/C++ files (Eigen, FreeBSD `bin/`, basalt, CPython) only 3 files changed against the commit before, each for the better (AltiVec `PacketMath.h` lists 4 functions instead of 18 leaked locals and macro calls; `TypeCasting.h` gains 8 items); CPython is unchanged.


Seen 2026-11-04 by the sweep, cg 0.1.0, on Eigen's `Eigen/src/Core/arch/MSA/MathFunctions.h` (vendored in basalt-headers):

```
$ cg outline .../Eigen/src/Core/arch/MSA/MathFunctions.h
.../MathFunctions.h Cpp
  38:3     fn     (Packet4f)  [38-312]
  315:62   fn     pcos<Packet4f>  [315-317]
2 symbol(s)
```

Line 37 is `EIGEN_DEFINE_FUNCTION_ALLOWING_MULTIPLE_DEFINITIONS Packet4f plog<Packet4f>(const Packet4f& _x) {`, and line 38 opens a run of `static EIGEN_DECLARE_CONST_Packet4f(name, value);` macro calls. Between them, tree-sitter's recovery turns 38-312 (`plog`, `pexp` and more) into one function named `(Packet4f)`. No minimal repro was found: the lines 36-45, 36-60 and 36-120 on their own, closed with `}`, each outline to nothing.

**Severity:** low. Seen once in the sweep's sample; it is tree-sitter error recovery around macros it cannot expand.

Why it matters: the functions in that range are missing, and the one listed has a junk name.

## ~~46. `cg outline` and `cg show` cannot read OCaml at all~~

**Fixed** in `aadde6f`. `src/codegrep/ocaml.py` outlines `.ml` and `.mli` with tree-sitter-ocaml through py-tree-sitter (the wheel hides the symbol ast-grep's `customLanguages` would load), as `gdscript.py` reads GDScript: `let` bindings, `val`, `external`, types with constructors and record fields, exceptions, modules and functors with their items, module types, classes with methods and instance variables. `cg outline`, `cg show` and `cg find`'s enclosing symbol work, with or without `--lang ocaml`; `cg ast` still refuses OCaml, and a `.mll`/`.mly` file says ocamllex and Menhir sources cannot be outlined instead of suggesting `--lang`. Over 319 OCaml files (OTT, Forester, CompCert and others): 6,860 items, no parse failures; the 8 files with no items define nothing (`include`, `open`, `let () =`).


Seen 2026-11-11, scoping a backend in the OTT repository (an OCaml project, `src/*.ml`):

```
$ cg outline src/system_pp.ml
Error: cannot outline src/system_pp.ml: ast-grep does not recognise its language. Pass --lang to name it.
$ cg outline --lang ocaml src/system_pp.ml
error: ast-grep has no ocaml grammar, so structural search is unavailable for it. Use `cg find --lang ocaml` (text search) instead.
```

The first error suggests `--lang`, which then fails too. Only `cg find` works on `.ml`, `.mli`, `.mll` and `.mly` files; `cg find` also prints `-` as the enclosing symbol for every hit, since no symbol table exists.

**Severity:** medium. The whole OTT tree (29k lines of OCaml) falls back to grep and sed.

Why it matters: the first message sends the user down a dead end, and an OCaml project gets none of outline, show or enclosing-symbol annotations.

## ~~47. `cg outline` on a CSS file reports "no symbols found" with exit 0~~

**Fixed** in `c2ca8c0`. `src/codegrep/css.py` outlines CSS with tree-sitter-css: each rule under its selectors, each block at-rule under its prelude (`@layer base`, `@media (min-width: 40rem)`, `@theme`), custom properties as variables, keyframe selectors as members, nested to any depth. ast-grep's outline rules could not do it, since they name an item after one captured node. `cg show F@'@layer base'` and `cg show F@--gap` work; `cg ast --lang css` still goes to ast-grep. On the issue's `base.css`, the `@layer base` block lists its rules and its `@media` block. Over 2,740 local stylesheets: 173,302 items, 3 misnamed by tree-sitter-css's missing Media Queries 4 range syntax (`.upstream-issues/tree-sitter-css-media-range-syntax-with-calc-misparsed-2026-11-24.md`).


Seen 2026-11-13 in ninja-keys `docs/src/styles/base.css` (112 lines: an `@layer base` block holding about 15 rules and an `@media` block):

```
$ cg outline docs/src/styles/base.css
no symbols found
$ echo $?
0
```

The same message and exit code as a file that really has no definitions, the pattern of the fixed Bash entry above. Nothing says CSS has no outline rules, and at-rules (`@layer`, `@media`, `@theme`, `@utility`) and selectors would make a usable outline.

**Severity:** low. CSS files are short enough to read whole, but the reader is told the file is empty of structure rather than that the language is unsupported.

Why it matters: a stylesheet is exactly where "which rule sets X, inside which layer and media query" is the question, and the empty answer looks authoritative.

## ~~48. compix (`.cx`) files cannot be outlined, shown, searched structurally or annotated~~

**Fixed** in `e0f501d`. Asked for 2026-11-16 after `cg show stage1/expr.cx@parse_call` failed in the compix repository:

```
$ cg show stage1/expr.cx@parse_call
error: no parseable structure in stage1/expr.cx. If ast-grep does not know its extension, pass --lang to name the language.
```

compix is a shell-like language that compiles to POSIX sh; ast-grep has no grammar for it. `src/codegrep/compix.py` now carries the generated parser of `tree-sitter-compix` (`src/codegrep/grammars/compix/`, with its commit in `PROVENANCE.md`), compiles it with `cc` into `~/.cache/codegrep/` on first use and hands it to ast-grep through a generated `sgconfig.yml` `customLanguages` entry, with `--custom-languages allow` (ast-grep 0.51 ignores native libraries otherwise). `outline_rules_compix.yml` lists `fn` and `proc` as functions and top-level `const` as constants, `let` and `var` as variables. `cg outline`, `cg show FILE@name`, `cg show FILE:LINE`, `cg find` (enclosing symbol) and `cg ast` work on `.cx`; `cg find --lang compix` globs `*.cx`. Without a C compiler the other languages are unaffected and compix reports why it cannot be read. Limits: `use` and `sh '...'` are not listed (ast-grep's outline rules accept no import symbol type, see `.upstream-issues/ast-grep-outline-rules-for-ignored-custom-language-fail-opaquely-2026-11-16.md`), a `.cx` file in a directory outline is skipped silently when the grammar cannot be built, and a pattern for `cg ast` must itself parse as compix (`$A` metavariables are written with `_` as the expando character, which is a valid identifier).

**Severity:** medium for the compix repository, whose compiler is 4,000 lines of `.cx`.

## ~~49. `cg show FILE@name` on a C function with a forward prototype returns the prototype, labelled "definition"~~

**Fixed** in `2e3fcf3`. `_definition` in `src/codegrep/show.py`: when the item a name resolves to only declares it (a C-family prototype or forward `struct`/`class` with no `{` and a closing `;`, an `extern` variable without an initialiser, or a Python def decorated `@overload`), a same-named item in the same scope that has a body wins; for a top-level declaration a `Scope::name` definition also counts (a prototype inside a namespace the outline does not list). The same check now runs after a qualified or `*` prefix match. With no body in the file, the header says `declaration of NAME, no body` instead of "definition". Sweeping the issue's neighbours found the same bug for C `extern` variables, C forward `struct`s, C++ free-function prototypes and Python `@overload` stubs, top level and in a class; TypeScript overloads were already right, since the outline drops their signatures. A Rust trait method and its `impl` are different scopes and are unchanged (`@speak` gives the trait's declaration, `@Dog.speak` the body). On the FreeBSD 15.1 and NetBSD `bin/sh` sources, all 290 names that occur twice at the top level of a `.c` file resolve to the item with the body. Fixtures in `tests/fixtures/declarations/`.

Seen 2026-11-24 on FreeBSD's `bin/sh/jobs.c` (freebsd-src 3fe8d7695f, sparse clone), which declares its static functions at the top and defines them later:

```
$ cg show jobs.c@getjob_nonotfound
jobs.c:130  fn getjob_nonotfound (definition of getjob_nonotfound, 1 lines)
130| static struct job *getjob_nonotfound(const char *);
$ echo $?
0
$ cg outline jobs.c | grep getjob_nonotfound
  130:20   fn     getjob_nonotfound
  636:1    fn     getjob_nonotfound  [635-705]
```

The outline has both the prototype (line 130) and the 71-line definition (635-705); `@name` picks the first. This is the plain-C form of entry 24 (fixed for C++ out-of-line members only): the same name occurs twice at top level and the one without a body wins. Every classic C file that forward-declares its static functions (ash-derived shells, much of BSD userland) hits it.

**Severity: medium.** Exit 0 and the label "definition" hide that a body exists elsewhere; the reader has to notice the one-line answer and fall back to `cg show FILE:LINE`.

Observed with `cg 0.1.0` (editable, `src/codegrep`), 2026-11-24.

## ~~50. `cg errors` reports "No diagnostics" and exits 0 for xenon's complexity failures~~

**Fixed** in `c104d2e`. `parse_xenon` in `src/codegrep/diagnostics.py` reads block, module and average infractions in both of xenon 0.9.3's forms (with and without `--paths-in-front`); a block keeps its file and line and its rank becomes the code (`rank-C`). It is auto-detected and selectable with `--tool xenon`.


Seen 2026-11-24 when this repository's own pre-push gate failed at the xenon step:

```
$ poetry run xenon --max-absolute A src/codegrep 2>&1 | cg errors
No diagnostics
$ echo $?
0
$ poetry run xenon --max-absolute A src/codegrep 2>&1 | head -1
ERROR:xenon:block "src/codegrep/paths.py:23 check_paths" has a rank of B
```

Each line carries a path, a line and the reason, in xenon's `ERROR:xenon:block "FILE:LINE NAME" has a rank of R` form, and `cg errors` recognises none of them. xenon is the complexity gate the global rules prescribe for every Python project, so its failure is a common one to triage.

**Severity:** low. The lines are short and readable as they are, but the empty answer says the failed gate has nothing to fix.

Why it matters: the same shape as entry 31: a failing log that `cg errors` reads as clean.

## ~~51. A path that starts with `-` is read as a flag by `cg find`, `cg outline` and `cg ast`~~

**Fixed** in `917051f`. Found 2026-11-24 while reading each subprocess call for the rcp gauntlet run:

```
$ printf 'def hello():\n    return 1\n' > ./-u.py
$ cg find hello -- -u.py
Error: ripgrep failed: rg: unrecognized flag -y
$ cg outline -- -u.py
error: ast-grep outline ... -u.py failed: error: unexpected argument '-u' found
```

The paths were spliced into the rg and ast-grep command lines after the options with no `--` before them, so a file named `-u.py` failed and one named `--pre=x.py` would have been an rg option instead of a search target. A `--` now goes before the paths in all three calls; `.semgrep/codegrep.yml` (`cg-subprocess-paths-after-double-dash`) flags a command line that splices `paths`, `dirs`, `targets` or `files` without one.

**Severity:** low. Such names are rare, but the failure was an error message about a flag nobody passed.

## ~~52. After a form feed, `cg show` prints every definition one line early~~

**Fixed** in `116cb7c`. Found 2026-11-24 while merging duplicate line-reading code:

```
$ printf 'int a(void) { return 1; }\n/* \f */\nint b(void) {\n  return 2;\n}\n' > f.c
$ cg show f.c@b
f.c:3-5  fn b (definition of b, 3 lines)
3|  */
4| int b(void) {
5|   return 2;
```

ast-grep, ripgrep and tree-sitter start a line at `\n` only; the file was split with `str.splitlines()`, which also breaks at a form feed, `\v`, `\x1c`-`\x1e`, `\x85` and U+2028/2029, and read with `read_text()`, which turns a lone `\r` into a line break. GNU-style C puts a form feed between pages. The GDScript, OCaml and CSS readers likewise took signatures and columns from the wrong line after one. `codegrep.lines` is now the one reader; `.semgrep/codegrep.yml` (`cg-source-lines-use-lines-module`) flags a source file split with `splitlines()` elsewhere.

**Severity:** medium for files that contain one: every definition after it was shown with the wrong first and last line, with exit 0.
