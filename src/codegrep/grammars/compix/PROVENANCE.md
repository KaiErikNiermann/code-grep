Generated parser and external scanner of tree-sitter-compix (MIT), commit b874293cc84e58e94a83c2367f5b62893c2692f9 (`tree-sitter generate` 0.25.10, ABI 14).

`parser.c` and `tree_sitter/` are generated; `scanner.c` is hand-written. To update, regenerate in the tree-sitter-compix repository and copy `src/parser.c`, `src/scanner.c` and `src/tree_sitter/` here. `codegrep.compix` compiles them into a shared library on first use.
