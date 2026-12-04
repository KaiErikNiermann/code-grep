# Command reference

```text
Usage: cg [OPTIONS] COMMAND [ARGS]...
```

Structure-aware code reading: outline, node-bounded reads, symbol-annotated search.

## Global options

:::{list-table}
:header-rows: 1
:widths: 28 72

* - Option
  - Meaning
* - `--version`
  - Show the version and exit.
* - `--verbose`, `-v`
  - Debug logging to stderr.
* - `--help`
  - Show the help and exit.
:::

## Commands

- {doc}`outline`: table of contents for a file (with members) or a directory (top level only).
- {doc}`show`: print the definition enclosing a location, not a guessed line window.
- {doc}`find`: text search whose results say which definition each match is inside.
- {doc}`ast`: structural search by code shape, via ast-grep.
- {doc}`errors`: normalise build, test and lint output into `severity file:line:col code message`.

`cg COMMAND --help` prints the same synopsis as these pages.
