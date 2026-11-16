Generated parser and external scanner of tree-sitter-compix (MIT), commit 3fbd48be219a809a048fe01da66653182c5fa2f7 (`tree-sitter generate` 0.25.10, ABI 14).

`parser.c` and `tree_sitter/` are generated; `scanner.c` is hand-written. To update, regenerate in the tree-sitter-compix repository and copy `src/parser.c`, `src/scanner.c` and `src/tree_sitter/` here. `codegrep.compix` compiles them into a shared library on first use.
