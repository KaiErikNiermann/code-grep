---
name: code-grep
description: Read and search code precisely with minimal token cost. Outline a file's definitions, read the exact function containing a line (instead of guessing a sed range), search with each hit annotated by its enclosing symbol, match by AST shape, and normalise compiler/test output into `file:line:col` diagnostics. Use whenever exploring an unfamiliar codebase, locating a definition, tracing callers, checking whether something is safe to change, reading a specific function, or triaging a failing build — and instead of reaching for `grep -rn`, `sed -n 'A,Bp'`, `grep '^def \|^class '` or `... 2>&1 | grep '^error'`. Also on "/code-grep", "find where X is defined", "what's in this file", "show me function X", "who calls X", "what broke the build".
disable-model-invocation: false
user-invocable: true
argument-hint: "<what you want to find or read> (e.g. 'where is resolve defined', 'outline src/', 'show me Handler.serve', 'why did the build fail')"
allowed-tools: Bash, Read, Glob, LSP
---

# Code reading with `cg`

The engine is the `cg` CLI from the code-grep repository, which also holds this
skill (`skills/code-grep/`); links below are relative to this file. If `cg` is
not on PATH, run it through poetry from the repository root:

```bash
poetry run cg <command>
```

Everything here is **read-only**. No command in this skill modifies a file.

## Why this exists

Profiling 42,297 tool calls across 1,366 sessions found three costly habits
([docs/profile.md](../../docs/profile.md) has the numbers):

- **74% of `sed` calls were `sed -n 'A,Bp' file`** — guessing a line window.
  **27% of those re-read lines already read**, because the guess cut a
  definition in half.
- **`grep` was used 15,357 times; `ast-grep` 19 times; the LSP once** — despite
  a standing structural-first instruction. Friction beat intent.
- **The most common pattern in the whole corpus was `'^error'` (501 uses)**,
  which discards rustc's location line and so throws away the file and line.

`cg` removes the friction rather than restating the intent.

## The decision table

| You want | Command | Not |
|---|---|---|
| What's in this file? | `cg outline F` | `grep -n '^def \|^class ' F` |
| Read the function at line N | `cg show F:N` | `sed -n 'N-20,N+20p' F` |
| Read a named definition | `cg show F@name` | grep for it, then `sed` |
| Find text, know where it lives | `cg find PAT` | `grep -rn PAT` (and `a\|b` — see below) |
| Find a code *shape* | `cg ast 'PAT'` | a regex that half-works |
| Why did the build fail? | `cmd 2>&1 \| cg errors` | `... \| grep '^error'` |
| **What does this name refer to?** | **the LSP tool** | any of the above |

## The five commands

### `cg outline` — start here

```bash
cg outline src/api/handlers.py        # one file: definitions + members
cg outline src/ --kind class          # a tree: top-level items only
cg outline src/ --kind function --kind class
```

Output is `line:col  kind  name  [span]`. **Read this before reading a file.**
A 600-line file outlines in ~30 lines, and tells you which one function you
actually need.

`--kind` takes: `function`, `method`, `class`, `type`, `field`, `module`,
`constant`, `variable`, `import`, `other`.

### `cg show` — read exactly one definition

```bash
cg show src/api/handlers.py@serve         # by name
cg show src/api/handlers.py@Handler.serve # disambiguate by parent
cg show src/api/handlers.py:142           # by line -> prints its whole function
cg show src/api/handlers.py:142 -C 3      # plus 3 lines either side
```

Given a line, it prints the **enclosing definition, complete** — first line to
last. This is the replacement for `sed -n 'A,Bp'` and the reason the re-read
disappears.

A whole-file read over 400 lines is refused on purpose; outline first.

### `cg find` — search that says where the match lives

```bash
cg find 'TargetError' --lang python
cg find 'retry' src/ -i
cg find 'DATABASE_URL' --glob '*.env*' --glob '*.toml'
cg find 'parse' -W --quiet          # whole word, locations only
```

Every hit prints as `line:col  <enclosing symbol>  <matched text>`, grouped by
file. The enclosing symbol is the point — it usually removes the need to read
anything further.

**The pattern is Rust regex, ERE-flavoured** — it is ripgrep underneath, not
grep. Alternation is `a|b`; **`a\|b` matches a literal pipe** and so is a
well-formed pattern that finds nothing. That is the one grep habit that crosses
over silently:

```bash
cg find 'Substrate|makeListQuery' src/    # correct
cg find 'Substrate\|makeListQuery' src/   # matches a literal `|` -> no matches
```

An empty result whose pattern carries a BRE-only escape (`\|`, `\(`, `\+`, `\?`,
`\{`) prints a hint on stderr saying so. Use `-F` when a literal was intended.

Flags: `-i` ignore case, `-F` literal, `-W` whole word, `-l/--lang` (alias
`-t/--type`), `-g/--glob`, `-m/--max-count`, `-A`/`-B`/`-C N` context lines
(grep-style, overlapping windows merged), `--bare` (skip annotation, faster),
`-q/--quiet`, `--json`.

### `cg ast` — match by shape, not spelling

```bash
cg ast 'except: $$$' --lang python           # bare excepts
cg ast '$X.unwrap()' --lang rust             # every unwrap
cg ast 'conn.execute($$$)' --lang python     # real calls only
cg ast 'console.log($$$)' --lang typescript
```

`$NAME` captures one node; `$$$` captures any number. Immune to formatting,
line breaks, and — critically — **does not match the pattern inside comments or
strings**, which a regex always will.

Language is inferred from the paths; pass `--lang` when searching `.`.

### `cg errors` — triage a build

```bash
cargo build 2>&1 | cg errors
pnpm tsc --noEmit 2>&1 | cg errors --no-warnings
poetry run pyright 2>&1 | cg errors
just build 2>&1 | cg errors --context      # + the code at each location
```

Parses cargo/rustc, tsc, pyright, pyrefly, ruff, gcc/clang, OCaml/dune, pytest, eslint
and xenon, auto-detecting which are present — **several at once in one log**,
which no single `grep` can do. Output is `severity file:line:col code message`.
Exits 1 when it reports an error, 0 for warnings only or a clean log, so
`cargo build 2>&1 | cg errors && deploy` deploys only a clean build.

## Then hand off to the LSP

`cg` finds things by shape. The LSP resolves them by **meaning** — it is the only
tool here that knows what a name binds to.

Every location `cg` prints is `line:col` in exactly the form the LSP tool takes,
with the column on the *identifier*, so the handoff needs no extra searching:

```bash
cg outline src/codegrep/show.py --kind function
#   88:5     fn     _find_symbol  [88-101]
```
```
LSP(operation="findReferences", filePath="src/codegrep/show.py",
    line=88, character=5)
```

**Use the LSP — not grep — whenever the answer depends on what a name refers
to:** `goToDefinition`, `findReferences` (is this safe to delete?), `hover`
(what type is this?), `goToImplementation`, `incomingCalls`/`outgoingCalls`.

Grep cannot tell `self.parse` on a `Parser` from `self.parse` on a `Config`;
`findReferences` can. Full guidance in [docs/lsp.md](../../docs/lsp.md).

Servers this was tested with: pyright, typescript-language-server, clangd,
rust-analyzer (nightly). Python and TypeScript work well through the LSP tool.

**Rust semantic ops are currently broken through the LSP tool** (measured, not
assumed): rust-analyzer is spawned but never loads a workspace, so `hover`,
`goToDefinition` and `findReferences` return empty while `documentSymbol` works.
For Rust use `cg ast` instead — `cg ast '$X.unwrap()' --lang rust`.

**Never read "no references found" as proof a symbol is unused.** Those ops fail
*empty rather than erroring*. Always cross-check with `cg find <name>`: if that
returns call sites and the LSP returns none, the LSP is not loaded — the symbol
is not unused. This is the one failure mode here that can cause real damage.

## Standard exploration sequence

Unfamiliar codebase, need to change one thing:

```bash
cg outline src/ --kind class          # 1. the map
cg find 'thing_i_care_about' src/     # 2. where it appears, and inside what
cg show src/mod.py@TheFunction        # 3. read exactly that, once
# 4. LSP findReferences at the printed line:col, before changing it
```

Four steps, no whole-file reads, no guessed windows, no re-reads.

## Rules

- **Outline before reading.** Never open a source file top-to-bottom to find
  something. `cg outline` then `cg show F@name` costs a fraction of the tokens.
- **Never `sed -n 'A,Bp'` a source file again.** `cg show F:N` is the same
  keystrokes and is bounded correctly.
- **Prefer `cg ast` when the target is a call, a construct, or a shape.**
  Prefer `cg find` for identifiers, strings, comments, config and prose.
- **Pipe build output through `cg errors`** rather than grepping it. `'^error'`
  loses rustc's location line.
- **Escalate to the LSP before deleting or renaming anything.** Text search
  cannot prove a symbol is unused; `findReferences` can.
- `cg` is read-only and safe to run without asking.
- Add `--json` to any command when you need to post-process the result.

## Failure modes

- **`ast-grep`/`rg` not on PATH** — `cg` fails loudly with the install command.
  Do not fall back to grep silently; install the binary.
- **OCaml (`.ml`, `.mli`), GDScript (`.gd`)** — outlined by tree-sitter-ocaml
  and tree-sitter-gdscript, not ast-grep, so `cg outline`, `cg show` and
  `cg find` work, but `cg ast` refuses them. Do not pass `--lang python` for a
  `.gd` file: it parses two lines and drops the rest. ocamllex and Menhir
  sources (`.mll`, `.mly`) are not outlined; use `cg find` on them.
- **CSS** — outlined by tree-sitter-css: each rule under its selectors, each
  at-rule under its prelude (`@layer base`, `@media (...)`), custom properties
  (`--gap`) as variables, nested to any depth. `cg show F@'@layer base'` and
  `cg show F@--gap` work; `cg ast --lang css` goes to ast-grep as usual.
- **Lua, Elixir, Scala and Haskell** — outlined through cg's own ast-grep
  rules (ast-grep 0.51 has none for them). Lua functions keep their table
  name (`M.run`, `M:method`), and `cg show F@run` finds `M.run`. A Haskell
  binding's type signature and all its equations are one item, so
  `cg show F@greet` prints all of them; an instance is named `Class Type`.
- **YAML, JSON and HTML** — mapped (so `cg find --lang yaml` scopes to them)
  but not outlined: `cg outline` on one exits 2 saying so, and `cg show
  F@name` says why it cannot resolve; read them with `cg show F:LINE`.
- **`.tree` and other files of no mapped language** — `cg find` still works,
  hits just come back with `-` for the enclosing symbol.
- **A path that does not exist** — fails with `error: no such path`, exit 2, in
  every subcommand. Neither back end does this on its own: ast-grep exits 0 and
  ripgrep still prints an empty JSON summary, so `cg` checks the path up front.
- **A `\|` in a `cg find` pattern** — a literal pipe, not alternation. Produces
  "no matches" from a valid pattern; `cg` hints at it on an empty result.
- **`cg show F@name` reports "symbol not found"** — it lists the known names; the
  symbol is likely a local variable, which is not a top-level definition. Use
  `cg find` instead.
- **Never invoke ast-grep as `sg`** — on some Linux systems `sg` is
  shadow-utils' switch-group command, a different program.

## Reporting a `cg` problem

Every bug, surprise, rough edge or missing capability hit while using `cg` is
filed in the same turn: as a **new task with the `bug` label on the Backlog.md
board** when the checkout has one (`backlog/`, local planning), otherwise as a
GitHub issue on the repository. Not as an entry in `known-issues.md`. That file is now the
historical record of issues 1-52 only; add nothing new to it.

```bash
cd "$(realpath ~/.claude/skills/code-grep)/../.." && backlog task create \
  "cg show F@name returns the prototype, not the definition" \
  --type bug -l bug --priority Medium \
  -d "What was observed, with a copy-pasteable repro (command, output, exit code), the cg version and the file it was seen on. Severity and why it matters." \
  --ac "the repro gives the right result" --ac "a regression test covers it" --plain
```

The description is rendered Markdown: one paragraph per line, not
hard-wrapped. Search the board first (`backlog search "<words>" --plain`) and
extend a task that already covers the problem instead of filing a second one.
When the fix lands, set the task Done with a final summary naming the commit.
Falling back to `grep`/`sed` because `cg` misbehaved is fine, but only after
the task is filed.
