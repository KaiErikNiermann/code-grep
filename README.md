# code-grep (`cg`)

Structure-aware code reading. A thin, tested wrapper over `ast-grep` and `ripgrep`.

Documentation: https://kaierikniermann.github.io/code-grep/

## Why ? 

The main motivation behind this tool is that its basically just a hardened abstraction with a singular focus on just *working consistently* as well as possible for its precise purpose. I noticed that pure `ast-grep` often struggles in a whole range of different edge cases and often yields sub-par quality or inconsistent outputs so this tool is as stated above a wrapper around `ast-grep` (and `ripgrep`) combined with a wide range of various patches + heavily fuzzed to be consistent even for heavily jank but valid code. 

The down-side is that the patch-work is a bit cursed so the code quality isn't the best but the tool does attempt to at least enable structure-aware code reading across every feasible query with as few breakages as possible, the general interface is mostly stable commits are more or less just patches found through more fuzzing or run into with actual usage.   

## Install

Requires Python 3.13 or later, and on PATH `ast-grep` (0.51 or later for compix) and `ripgrep`. A C compiler (`cc`, `gcc` or `clang`) is optional: it is needed only to read compix and Lean files.

```sh
pipx install .            # a copy of the current tree
pipx install --editable . # or: the global `cg` tracks this checkout
cg --help
```

A plain `pipx install .` copies the package, and the global `cg` then silently
keeps running whatever was current at install time. `cg --version` prints the
directory the running code was loaded from, so a stale copy shows up there.

compix (`.cx`) and Lean 4 (`.lean`) are read through grammars that cg vendors and compiles into `$XDG_CACHE_HOME/codegrep/` (default `~/.cache/codegrep/`) on first use; without a C compiler, every other language still works. Lean files are split into commands and parsed one command at a time, so one construct the grammar does not know does not hide the rest of the file. compix, Lean and redscript (`.script`, `.reds`) come from language plugins, which can be turned off and added to: see [docs/plugins.md](docs/plugins.md).

OCaml (`.ml`, `.mli`), GDScript (`.gd`), CSS and Svelte components are outlined with the tree-sitter grammars installed as Python dependencies, since ast-grep has no grammar (OCaml, GDScript) or no outline rules (CSS) for them; `cg ast` works on CSS and refuses OCaml and GDScript.

Lua, Elixir, Scala and Haskell are outlined through cg's own ast-grep outline rules (`src/codegrep/outline_rules_*.yml`), since ast-grep has none for them. YAML, JSON and HTML are known to `--lang` but not outlined; `cg outline` on one says so and exits 2.

### Claude Code skill

`skills/code-grep/` is a Claude Code skill that teaches an agent when to reach for `cg`. `just install-skill` links it into `~/.claude/skills/` (or `$CLAUDE_SKILLS_DIR`).

## The five commands

| Command | Replaces | Why |
|---|---|---|
| `cg outline FILE` | `grep -n '^def \|^class '` | Real parser, every language, no per-language pattern |
| `cg show F:42` | `sed -n '30,70p' F` | Prints the *whole enclosing definition*, exactly |
| `cg find PAT` | `grep -rn --include=*.py` | Each hit names the definition it lives in |
| `cg ast PAT` | — | Search by code shape, not text |
| `cg errors` | `2>&1 \| grep '^error'` | Real parsers; keeps rustc's `-->` location |

Every location is printed as `line:col`, which is exactly the `line`/`character`
pair the LSP tool wants — so `findReferences` or `hover` follows with no extra
search. See [docs/lsp.md](docs/lsp.md).

## Examples

```sh
cg outline src/codegrep/show.py          # table of contents, with members
cg outline src/ --kind class             # every class in the tree
cg show src/codegrep/show.py@resolve     # one definition, by name
cg show src/codegrep/cli.py:88           # the definition containing line 88
cg find 'TargetError' --lang python      # hits annotated with enclosing fn
cg find 'Target|Excerpt' src/            # alternation is `a|b` -- Rust regex, not BRE
cg ast 'except: $$$' --lang python       # bare excepts, structurally
cargo build 2>&1 | cg errors             # normalised diagnostics; exit 1 if any error
pnpm tsc 2>&1 | cg errors --no-warnings
```

## Design rules

- **Nothing structural is handrolled.** File structure, node spans and member
  nesting all come from `ast-grep outline`; matching comes from `ripgrep`. This
  package converts, joins and formats — that is all.
- **Fail loud.** A missing binary raises with the install command, not a silent
  fallback to a worse method, and a path that does not exist is an error
  (`error: no such path`, exit 2) in *every* subcommand rather than an empty
  result — both back ends fail quietly there, ast-grep by exiting 0 and ripgrep
  by still printing an empty JSON summary.
- **`cg find` patterns are Rust regex, ERE-flavoured** — it is ripgrep
  underneath. Alternation is `a|b`; `a\|b` matches a literal pipe. A grep habit
  produces a well-formed pattern that matches nothing, so an empty result whose
  pattern carries a BRE-only escape prints a hint saying so.
- **Token economy is a feature.** Results group by file, locations are
  `line:col`, and a whole-file dump over 400 lines is refused in favour of an
  outline.

## Development

```sh
poetry install --with docs
git config core.hooksPath .githooks   # the pre-push hook runs `just check`
just check                            # lint, format, types, complexity, semgrep, duplication, tests
just docs                             # the Sphinx site in docs/, built with -W
```

`just` with no arguments lists every recipe. The gate also needs `jscpd` (an npm package) on PATH for the duplication check.

## License

MIT, see [LICENSE](LICENSE). Vendored third-party code keeps its own license: the compix grammar in `src/codegrep/plugins/compix/grammar/` is generated from tree-sitter-compix (MIT), the Lean grammar in `src/codegrep/plugins/lean/grammar/` from tree-sitter-lean4 (MIT), and the docs' command palette bundle `docs/_static/vendor/ninja-keys.bundled.js` is ninja-keys (MIT) with lit (BSD-3-Clause, license headers kept in the file).
