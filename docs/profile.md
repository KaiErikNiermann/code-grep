# What the session logs actually show

Every design decision in `cg` comes from measurement, not intuition. This is the
measurement.

**Corpus:** 1,366 Claude Code session logs (`~/.claude/projects/**/*.jsonl`,
772 MB), 42,297 tool calls, of which 31,862 were `Bash`. Bash commands were
lexed with `shlex` and split on `|`, `&&`, `||`, `;` into individual simple
commands, then bucketed by program.

## 1. Search tool usage is overwhelmingly lopsided

| Program | Invocations |
|---|---|
| `grep` | 15,357 |
| `sed` | 6,152 |
| `find` | 781 |
| `awk` | 676 |
| `rg` | 72 |
| **`ast-grep`** | **19** |
| **LSP tool** | **1** |

The standing instruction in `CLAUDE.md` is *"Prefer structural and semantic
search over raw grep"*, with a stated preference order of LSP → ast-grep →
semgrep → grep. Actual usage inverts that order completely.

Worse, of the 19 `ast-grep` invocations, 5 were `--version` or `--help` — i.e.
checking whether the tool existed. Real structural searches: 14, across 1,366
sessions.

**This is a friction problem, not a knowledge problem.** `grep -rn 'foo' src/`
is one remembered idiom. `ast-grep run -l python -p '...' --json=compact` is
four flags and a pattern syntax that has to be recalled correctly under load.
The tool with the lower activation energy wins every time.

> **Design consequence:** `cg` gives the structural path an idiom *shorter* than
> the grep it replaces. `cg outline f.py` beats `grep -n '^def \|^class ' f.py`
> on both keystrokes and correctness.

## 2. Half of all "grep" is not searching code

Classifying each `grep` by whether it named a path/glob target or `-r`:

| | count | share |
|---|---|---|
| Searching files | 8,053 | 52.2% |
| Filtering piped output | 7,376 | 47.8% |

Of the pipe filters, 36.4% match an error/test-output shape. The single most
common pattern in the entire corpus is `'^error'` — **501 occurrences**.

The most-filtered toolchains: `ott` (1,933), `cargo` (1,531), `pnpm` (1,117),
`just` (733), `poetry run` (629), `make` (629), `vitest` (253), `tsc` (215),
`dune` (206), `pytest` (202), `ruff` (193), `pyright` (139).

`grep '^error'` on cargo output is actively wrong: rustc prints the message on
one line and the **location on the next**:

```
error[E0308]: mismatched types
  --> src/main.rs:5:9      <-- discarded by '^error'
```

So the single most-used pattern in the corpus systematically throws away the
file and line number.

> **Design consequence:** `cg errors` — real per-toolchain parsers that keep the
> location, normalise severity, and handle several toolchains in one log.

## 3. Reading code means guessing line windows

Of 6,152 `sed` invocations, **74.4% were `sed -n 'A,Bp' file`** — printing a
line range. Median span 41 lines, mean 55, p90 120.

Two follow-on measurements explain why this is the costliest habit in the data:

- **31.8%** of those range reads were preceded within 3 commands by a `grep`
  naming the same file — the *find-then-read* handoff.
- **27.1%** overlapped a range **already read from the same file** in that
  session.

That 27% is pure waste with a clear mechanism: grep reports line 112, a window
of 100–140 gets read, the function turns out to start at 96 and end at 180, so
it gets read again wider. The same lines are paid for twice.

> **Design consequence:** `cg show FILE:LINE` resolves the *enclosing syntactic
> node* and prints exactly that. The span is correct on the first read, so the
> second read never happens.

## 4. The same outline patterns get rebuilt from scratch

Among the 1,381 definition-hunting patterns, the recurring hand-rolls:

```
^def \|^class                 ^def \|^class \|^    def
^let \|^and                   pub fn\|pub struct
^module                       ^def \|^    def
```

These are per-language reimplementations of one operation — *list this file's
definitions* — and each is subtly wrong. `^def ` misses decorated, indented, and
`async def` functions. `pub fn` misses private ones.

`ast-grep outline` already does this correctly for every grammar it ships.

> **Design consequence:** `cg outline` is a thin wrapper over it. Nothing about
> file structure is handrolled.

## 5. Matches arrive without context

Only **16.6%** of greps used `-A`/`-B`/`-C`. The default output is a bare
matching line — which is precisely what forces the follow-up `sed` read in
finding 3.

Adding `-C 10` is not the fix; it pads by a guessed amount in both directions.
What the reader actually wants to know is *which definition this line is in*.

> **Design consequence:** `cg find` annotates every hit with its enclosing
> symbol. One line of output answers what previously took a match plus a
> range read.

## 6. Language mix

From file paths in `Read`/`Edit`/`Write` calls: Python 2,474 · TypeScript 966 ·
Rust 600 · Markdown 548 · OCaml 187 · Haskell 174 · Shell 170.

> **Design consequence:** Python, TypeScript and Rust — the top three — are
> fully supported by ast-grep 0.45, so no grammar work is needed. Two
> qualifications, both verified against the binary rather than assumed:
>
> - **OCaml has no ast-grep grammar at all.** `cg outline`/`cg ast` refuse it
>   with a message pointing at `cg find --lang ocaml`, which works normally
>   because that path is ripgrep.
> - **Haskell parses but has no `outline` extraction rules**, so `cg ast` works
>   while `cg outline` returns nothing and `cg find` hits come back
>   unannotated (`-` in the symbol column) rather than failing.

## Reproducing

The extraction scripts are not vendored — they read a private log directory. The
method is four steps: walk `~/.claude/projects/**/*.jsonl`, take
`message.content[]` blocks where `type == "tool_use"`, `shlex`-split every Bash
`command` on shell operators, then bucket by `argv[0]`.
