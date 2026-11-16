Generated parser and external scanner of tree-sitter-compix (MIT), commit d7aa1c864f7a53775469620f1c7936fd902308cb (`tree-sitter generate` 0.25.10, ABI 14).

`parser.c` and `tree_sitter/` are generated; `scanner.c` is hand-written. To update, regenerate in the tree-sitter-compix repository and copy `src/parser.c`, `src/scanner.c` and `src/tree_sitter/` here. `codegrep.compix` compiles them into a shared library on first use.
