# cg ast

```text
Usage: cg ast [OPTIONS] PATTERN [PATHS]...
```

Structural search by code shape, via ast-grep. Use it when the target is a shape rather than a name: every call to a function regardless of formatting, every `except` that swallows, every `unwrap()`. `$VAR` captures one node, `$$$` captures many.

## Arguments

:::{list-table}
:header-rows: 1
:widths: 28 72

* - Argument
  - Meaning
* - `PATTERN`
  - ast-grep pattern, for example `conn.execute($$$)`. Required.
* - `PATHS`
  - Paths to search. Default: `.`.
:::

## Options

:::{list-table}
:header-rows: 1
:widths: 28 72

* - Option
  - Meaning
* - `--lang`, `-l`
  - Language, inferred from the paths if omitted.
* - `--quiet`, `-q`
  - Locations only, no matched text.
* - `--json`
  - Emit JSON.
:::

## Examples

```sh
cg ast 'except: $$$' --lang python
```

OCaml and GDScript are refused, because ast-grep has no grammar for them. Lean (`--lang lean`) is searched one command at a time where the grammar cannot parse a whole file. See {doc}`../languages`.
