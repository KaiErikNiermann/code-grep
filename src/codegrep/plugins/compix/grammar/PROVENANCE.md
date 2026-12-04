Generated parser and external scanner of tree-sitter-compix (MIT), commit 765e38b2d3b3468adc0d688ea715446d4c79713c (`tree-sitter generate` 0.25.10, ABI 14).

`parser.c` and `tree_sitter/` are generated; `scanner.c` is hand-written. To update, regenerate in the tree-sitter-compix repository and copy `src/parser.c`, `src/scanner.c` and `src/tree_sitter/` here. `codegrep.plugins.compix` compiles them into a shared library on first use.
