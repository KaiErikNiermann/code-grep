# cg find

```text
Usage: cg find [OPTIONS] PATTERN [PATHS]...
```

Text search whose results say which definition each match is inside. `grep -n` gives a line number that then costs a second read to place; here every hit names its enclosing function, and its `line:col` is a valid language server position.

The engine is ripgrep, so patterns are Rust regex (ERE-flavoured), not grep's BRE: alternation is `a|b`, and `a\|b` matches a literal pipe.

## Arguments

:::{list-table}
:header-rows: 1
:widths: 28 72

* - Argument
  - Meaning
* - `PATTERN`
  - Rust-regex pattern, ERE-flavoured. Use `--fixed` for a literal. Required.
* - `PATHS`
  - Paths to search. Default: `.`.
:::

## Options

:::{list-table}
:header-rows: 1
:widths: 45 55

* - Option
  - Meaning
* - `--lang`, `--type`, `-l`, `-t`
  - Restrict to one language's files.
* - `--glob`, `-g`
  - Extra ripgrep glob (repeatable).
* - `--after-context`, `-A`
  - Show N lines after each match.
* - `--before-context`, `-B`
  - Show N lines before each match.
* - `--context`, `-C`
  - Show N lines around each match. Default: 0.
* - `--ignore-case`, `-i`
  - Case-insensitive.
* - `--fixed`, `--fixed-strings`, `-F`
  - Literal string, not a regex.
* - `--word`, `--word-regexp`, `-W`, `-w`
  - Match whole words only.
* - `--max-count`, `-m`
  - Cap matches per file.
* - `--hidden`
  - Search hidden files too.
* - `--bare`
  - Skip symbol annotation (faster).
* - `--quiet`, `-q`
  - Locations only, no matched text.
* - `--json`
  - Emit JSON.
:::

## Examples

```sh
cg find 'TargetError' --lang python
cg find 'Target|Excerpt' src/
```
