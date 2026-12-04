# cg outline

```text
Usage: cg outline [OPTIONS] PATHS...
```

Table of contents for a file (with members) or a directory (top level only). Start here instead of reading a file top to bottom, then `cg show FILE@name` the one definition you need.

## Arguments

:::{list-table}
:header-rows: 1
:widths: 28 72

* - Argument
  - Meaning
* - `PATHS`
  - Files or directories to outline. Required.
:::

## Options

:::{list-table}
:header-rows: 1
:widths: 28 72

* - Option
  - Meaning
* - `--lang`, `-l`
  - Force a language instead of inferring it.
* - `--kind`, `-k`
  - Keep only these symbol kinds (repeatable): `function`, `class`, `method`, `field`, `type`, `variable`, `module`, `import`, `constant`, `other`.
* - `--json`
  - Emit JSON.
:::

## Examples

```sh
cg outline src/codegrep/show.py
cg outline src/ --kind class
```

Each row carries the identifier's `line:col`, which is a valid language server position. See {doc}`../lsp`.
