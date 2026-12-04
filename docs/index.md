# code-grep

`cg` is a command-line tool for reading and searching code by structure. It wraps `ast-grep` and `ripgrep` and prints every location as `line:col`, the pair a language server takes as a position.

```{toctree}
:hidden:
:maxdepth: 2
:caption: Guide

getting-started
languages
plugins
lsp
profile
```

```{toctree}
:hidden:
:maxdepth: 2
:caption: Reference

reference/index
reference/outline
reference/show
reference/find
reference/ast
reference/errors
```

## What it does

:::{list-table}
:header-rows: 1
:widths: 28 72

* - Command
  - Purpose
* - `cg outline`
  - Table of contents for a file, with members, or the top level of a directory.
* - `cg show`
  - Print the definition enclosing a line, or a named definition.
* - `cg find`
  - Text search where each hit names the definition it sits in.
* - `cg ast`
  - Search by code shape through ast-grep.
* - `cg errors`
  - Turn build, test and lint output into `severity file:line:col code message` lines.
:::

Start with {doc}`getting-started`.
