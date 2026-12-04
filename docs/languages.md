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

## Other languages

compix (`.cx`) and redscript (`.script`, `.reds`) are handled by modules inside `cg` today. They are being moved behind a plugin interface so that a language can be added without changing `cg` itself. This page will describe it once it is released.
