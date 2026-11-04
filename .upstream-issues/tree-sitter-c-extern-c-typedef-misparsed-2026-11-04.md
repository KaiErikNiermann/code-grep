# tree-sitter-c: `extern "C" typedef ...;` reads `typedef` as a type name

Upstream: tree-sitter-c (https://github.com/tree-sitter/tree-sitter-c), [`grammar.js`](https://github.com/tree-sitter/tree-sitter-c/blob/b780e47fc7/grammar.js#L294-L302) `linkage_specification`, inherited by tree-sitter-cpp. No existing issue found (searched "extern typedef linkage" in tree-sitter-c, "linkage_specification typedef" in tree-sitter-cpp).

Seen on: tree-sitter-cpp 0.23.4 (PyPI, the latest release, 2024-11-11) with py-tree-sitter 0.25.2, and through ast-grep 0.51.0 and 0.51.1's bundled C++ grammar; `linkage_specification` is unchanged on tree-sitter-c main at b780e47fc7 (2026-04-22).

## What happens

`extern "C"` before a single declaration (not a `{ ... }` list) is a linkage specification whose body is that declaration, and a typedef is one. The grammar's `linkage_specification` body is `choice($.function_definition, $.declaration, $.declaration_list)`, with no `type_definition`, so the parser reads `typedef` as an identifier type and the rest as a declarator:

```python
import tree_sitter_cpp
from tree_sitter import Language, Parser
p = Parser(Language(tree_sitter_cpp.language()))
print(p.parse(b'extern "C" typedef int myint;\n').root_node)
# (translation_unit (linkage_specification value: (string_literal (string_content))
#   body: (declaration type: (type_identifier) (ERROR (identifier)) declarator: (identifier))))
```

With a function-pointer typedef (`extern "C" typedef BOOL (WINAPI *t_X)(void);`, as Tracy's profiler writes it), `BOOL(...)` becomes a function declarator and an outline lists a function named `(WINAPI *t_X)`.

## Local patch

`_LINKAGE_BEFORE_TYPEDEF` in `src/codegrep/astgrep.py` blanks `extern "C"` (or `"C++"`) to its width when `typedef` follows, before the file is re-parsed from stdin, so it parses as a plain typedef at the same offsets.

## Suggested fix upstream

Add `$.type_definition` to the `body` choice of `linkage_specification` in tree-sitter-c's `grammar.js`, with a corpus test for `extern "C" typedef int t;` and a function-pointer typedef.
