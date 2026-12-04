# cg show

```text
Usage: cg show [OPTIONS] TARGET
```

Print the definition enclosing a location, not a guessed line window. `cg show api.py:88` prints the whole function containing line 88, from its first line to its last. `cg show api.py@Handler.serve` goes straight to a named definition without a line number.

## Arguments

:::{list-table}
:header-rows: 1
:widths: 28 72

* - Argument
  - Meaning
* - `TARGET`
  - `FILE`, `FILE:LINE`, or `FILE@SYMBOL`. Required.
:::

## Options

:::{list-table}
:header-rows: 1
:widths: 28 72

* - Option
  - Meaning
* - `--context`, `-C`
  - Extra lines around the node. Default: 0.
* - `--window`, `-w`
  - Fallback window when no definition encloses the line. Default: 40.
* - `--numbers`, `--no-numbers`
  - Show line numbers. Default: shown.
* - `--lang`, `-l`
  - Force a language instead of inferring it.
* - `--json`
  - Emit JSON.
:::

## Examples

```sh
cg show src/codegrep/show.py@resolve
cg show src/codegrep/cli.py:88
```
