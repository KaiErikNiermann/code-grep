# Getting started

## Prerequisites

- Python 3.13 or later.
- [ast-grep](https://ast-grep.github.io/) on `PATH`. `cg outline`, `cg show` and `cg ast` use it for parsing.
- [ripgrep](https://github.com/BurntSushi/ripgrep) on `PATH`. `cg find` uses it for matching.
- Optional: a C compiler (`cc`) and ast-grep 0.51 or later. They are needed only for compix (`.cx`) files, whose grammar `cg` compiles into `~/.cache/codegrep/` on first use. Without a compiler every other language still works.

A missing binary stops the command with the install command rather than falling back to a weaker method.

## Install

From a clone of the repository:

```sh
poetry install
poetry run cg --help
```

To put `cg` on `PATH`, editable, so it tracks the clone:

```sh
pipx install --editable .
```

A plain `pipx install .` copies the package, and the installed `cg` then keeps running whatever was current at install time. `cg --version` prints the directory the running code was loaded from, so a stale copy shows up there.

## First commands

List what a file defines, then read one definition:

```sh
cg outline src/codegrep/show.py
cg show src/codegrep/show.py@resolve
```

Read the definition that contains a line:

```sh
cg show src/codegrep/cli.py:88
```

Search for text and see which definition each hit is inside. Patterns are Rust regex, so alternation is `a|b`:

```sh
cg find 'Target|Excerpt' src/
cg find 'TargetError' --lang python
```

Search by shape instead of by name:

```sh
cg ast 'except: $$$' --lang python
```

Normalise compiler output. `cg errors` exits 1 when it reports at least one error:

```sh
cargo build 2>&1 | cg errors
pnpm tsc 2>&1 | cg errors --no-warnings
```

## Output

Every location is `line:col`, 1-indexed. {doc}`lsp` explains how to pass it to a language server. Add `--json` to `outline`, `show`, `find`, `ast` and `errors` for machine-readable output. A path that does not exist is an error (exit 2) in every command.

## Building these docs

```sh
poetry install --with docs
just docs
```

The site is written to `docs/_build/html`.
