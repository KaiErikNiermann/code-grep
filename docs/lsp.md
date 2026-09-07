# When to reach for the LSP

Across 1,366 sessions and 42,297 tool calls, the LSP tool was used **once**.
`grep` was used 15,357 times. That gap is not a judgement about which tool is
better — it is a friction artefact, and it has a specific cause.

## Why the LSP goes unused

The LSP tool requires an exact position:

```
LSP(operation="findReferences", filePath="src/a.py", line=42, character=9)
```

Getting `line` and `character` requires *already having searched*. So the LSP
can never be the first move, and by the time a grep has run, the grep has
usually answered enough of the question that the LSP call never happens.

**`cg` closes that gap.** Every location it prints is `line:col` in exactly the
1-indexed form the LSP tool takes, and `cg outline` deliberately reports the
column of the *identifier*, not of the node start, so the position lands on the
symbol and resolves:

```sh
$ cg outline src/codegrep/show.py
  56:5     fn     parse_target  [56-63]
           ^^^^
           filePath=src/codegrep/show.py, line=56, character=5
```

That is a complete LSP call site with no further searching.

## The division of labour

Text and AST search find things **by shape**. The LSP resolves things **by
meaning** — it is the only tool here that knows what a name binds to.

| Question | Tool | Why |
|---|---|---|
| Where is this string / comment / config key? | `cg find` | Text is text |
| Every call to X, ignoring formatting | `cg ast 'X($$$)'` | Shape, not spelling |
| What's in this file? | `cg outline` | Parse, don't pattern-match |
| **Where is this symbol defined?** | `goToDefinition` | Follows imports and aliases |
| **Who calls this? (safe to delete?)** | `findReferences` | Resolves; grep guesses |
| **What type is this?** | `hover` | Inferred types are not in the source text |
| **What implements this interface?** | `goToImplementation` | Requires the type graph |
| **What's the call chain into this?** | `incomingCalls` | Transitive, not textual |

### The rule of thumb

> If the answer depends on **what a name refers to**, use the LSP.
> If it depends on **what the text or the tree looks like**, use `cg`.

Grep cannot distinguish `self.parse` on a `Parser` from `self.parse` on a
`Config`. `findReferences` can. That difference matters most exactly when the
stakes are highest — before deleting or renaming something.

## Available servers on this machine

| Language | Server | Status |
|---|---|---|
| Python | `pyright-langserver` | installed |
| TypeScript / JS | `typescript-language-server` | installed |
| C / C++ | `clangd` | installed |
| Rust | `rust-analyzer` | installed (nightly toolchain) |

Rust was added with `rustup component add rust-analyzer`. The rustup shim at
`/usr/lib/rustup/bin/rust-analyzer` is already on PATH, so no PATH change is
needed — the component just has to exist for the *active* toolchain. Verify with
`rust-analyzer analysis-stats <crate>`, which exercises full type inference; the
`--version` string alone does not prove the component resolves.

**Rust semantic ops do not currently work through the LSP tool** (measured
2026-09-07, not assumed). The tool spawns rust-analyzer as a child of `claude`,
but the server never loads a workspace: RSS stays flat at ~54 MB where a loaded
one is ~600 MB. `documentSymbol` answers, because it is largely syntactic;
`hover`, `goToDefinition` and `findReferences` return nothing.

This is a client-side gap, not an install problem. The same binary, driven over
stdio with a normal `initialize` (rootUri + workspaceFolders) -> `initialized`
-> `didOpen` -> `hover`, loads to 599 MB and answers correctly. Restarting the
session does not help: killing the server respawns an identically unloaded one,
and it fails inside and outside the project root alike.

**The dangerous part:** those operations return *empty rather than erroring*, so
a `findReferences` on a symbol with real call sites reads as "unused". Observed
concretely: the tool reported no references for `strip_ansi` while `cg find`
showed a live call site. Until this is fixed, use `cg ast` for Rust
(`cg ast '$X.unwrap()' --lang rust`) and never treat an empty `findReferences`
as proof a symbol is unused without cross-checking `cg find`.

A quick liveness check for any language:
`ps -eo rss,comm | awk '$2=="rust-analyzer"'` — a three-figure MB number means
loaded, ~50 MB means it is not.

## Cost

An LSP call starts a language server and indexes the project on first use —
seconds for a small repo, tens of seconds for a large one. Subsequent calls in
the same session are fast.

So: **`cg` first to narrow, LSP to resolve.** Running `findReferences` on a
symbol you have not yet located wastes the index warm-up on the wrong file.

## Worked sequence

Task: *is `_find_symbol` safe to change?*

```sh
cg outline src/codegrep/show.py --kind function   # 1. locate it -> 88:5
cg show src/codegrep/show.py@_find_symbol         # 2. read exactly it
```
```
LSP(operation="findReferences", filePath="src/codegrep/show.py",
    line=88, character=5)                          # 3. every real caller
```

Three calls, no re-reads, no guessed line windows, and step 3 needed no search
of its own because step 1 already printed the position.
