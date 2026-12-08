# cg errors

```text
Usage: cg errors [OPTIONS] [FILE]
```

Normalise build, test and lint output into `severity file:line:col code message`. It replaces the `2>&1 | grep '^error'` reflex, which drops rustc's location (it sits on the following `-->` line) and cannot handle two toolchains in one log. It reads stdin by default.

## Exit status

- 1 when it reports at least one error.
- 0 when it reports only warnings and notes, or nothing.
- 2 on a usage error.

So `cargo build 2>&1 | cg errors && deploy` deploys only a clean build.

## Arguments

:::{list-table}
:header-rows: 1
:widths: 28 72

* - Argument
  - Meaning
* - `FILE`
  - Log file to parse. Default: stdin.
:::

## Options

:::{list-table}
:header-rows: 1
:widths: 34 66

* - Option
  - Meaning
* - `--tool`, `-t`
  - Force one parser: `cargo`, `cc`, `eslint`, `lean`, `ocaml`, `pyrefly`, `pyright`, `pytest`, `ruff`, `tsc`, `xenon`.
* - `--warnings`, `--no-warnings`
  - Include warnings. Default: included.
* - `--context`
  - Also print the enclosing definition of each location.
* - `--json`
  - Emit JSON.
:::

## Examples

```sh
cargo build 2>&1 | cg errors
pnpm tsc 2>&1 | cg errors --no-warnings
```
