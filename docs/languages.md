# Languages

`cg` infers the language from the file extension. `--lang` forces one, for `outline`, `show`, `find` and `ast`.

## Outlined through ast-grep

Python, Rust, TypeScript and TSX, JavaScript, Go, C and C++ (including HLSL), Java, Ruby, Kotlin, Swift, PHP and C#.

Lua, Elixir, Scala and Haskell have no outline rules in ast-grep, so `cg` ships its own (`src/codegrep/outline_rules_*.yml`).

## Outlined through tree-sitter

Where ast-grep has no grammar, or no outline rules, `cg` uses the tree-sitter grammars installed as Python dependencies:

- OCaml (`.ml`, `.mli`) and GDScript (`.gd`). `cg ast` refuses both, because ast-grep has no grammar for them.
- CSS. `cg ast` works on CSS.
- Svelte components, whose `<script>` blocks are outlined as TypeScript or JavaScript.

## Known but not outlined

YAML, JSON and HTML are accepted by `--lang`, but `cg outline` on one says so and exits 2.

## Plugin languages

These come from language plugins, which can be turned off (see [Plugins](plugins.md)):

- compix (`.cx`), through a tree-sitter grammar that `cg` vendors and compiles with a C compiler into its cache (`$XDG_CACHE_HOME/codegrep/`, default `~/.cache/codegrep/`) on first use. It needs ast-grep 0.51 or later. Without a C compiler, `.cx` files report why they cannot be read and every other language still works.
- Lean 4 (`.lean`), through the vendored [tree-sitter-lean4](https://github.com/exercism/tree-sitter-lean4) grammar, compiled the same way. The grammar loses the rest of a file after a construct it does not know, so `cg` splits a file into its commands and parses each on its own: declarations nest under their namespaces, a declaration's span takes in its doc comment and attributes, `cg show F@Geometry.area.go` takes a full dotted name, and an anonymous instance is named by its type. `cg ast --lang lean` searches each command that does not parse by itself, so a pattern still matches after one. `cg errors` reads `lean` and `lake build` output.
- redscript (`.script`, `.reds`), read as Swift after a line-for-line rewrite that tree-sitter-swift parses without losing definitions.
