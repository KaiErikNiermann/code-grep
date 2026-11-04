# ast-grep: C/C++ `outline` lists no prototypes, lists every `struct T` reference as a struct, and calls `char *f(void);` a variable

Upstream: ast-grep (https://github.com/ast-grep/ast-grep), [`crates/outline/src/default_rules/c.yml`](https://github.com/ast-grep/ast-grep/blob/e83806463b/crates/outline/src/default_rules/c.yml) (`c-struct`, `c-union`, `c-enum`, `c-global-variable`) and [`cpp.yml`](https://github.com/ast-grep/ast-grep/blob/e83806463b/crates/outline/src/default_rules/cpp.yml) (`cpp-struct`, `cpp-enum`). No existing issue found (searched "outline C prototype", "outline struct_specifier").

Seen on: 0.51.0 (installed) and 0.51.1 (PyPI `ast-grep-cli`, released 2026-11-02); `c.yml` and `cpp.yml` are byte-identical on main at e83806463b (2026-11-02).

## What happens

Three separate gaps in the bundled C and C++ outline rules, all visible in one header:

```sh
printf 'struct point { int x; };\nstruct fwd;\ntypedef struct point point_t;\n\nint point_dist(const struct point *a, const struct point *b);\nconst char *name_of(struct point p);\n' > p.h
ast-grep outline --json=compact p.h | python3 -c 'import json,sys; [print(i["range"]["start"]["line"]+1, i["range"]["start"]["column"], i["symbolType"], i["name"]) for r in json.load(sys.stdin) for i in r["items"]]'
# 1 0 struct point
# 2 0 struct fwd
# 3 8 struct point
# 5 21 struct point
# 5 44 struct point
# 6 0 variable name_of
```

- There is no rule for a function declaration (a `declaration` whose declarator is a `function_declarator`), only for `function_definition`, so `point_dist` is missing. In CPython's 306 installed headers this leaves out 3,243 prototypes.
- `c-struct`, `c-union`, `c-enum` (and `cpp-struct`, `cpp-enum`) match any named specifier, including a type *reference*: the struct type of a parameter (line 5, twice), of a typedef (line 3) or of a variable. These go away when the reference sits inside another item, which is why a prototype rule hides line 5's two, but a typedef has no item. CPython's headers have 218 such struct and 5 enum references, libstdc++'s `bits/` 66 and 2.
- `c-global-variable` excludes a declaration whose declarator is directly a `function_declarator`, but its `has: {stopBy: end, kind: identifier}` still finds the name through a `pointer_declarator`, so every pointer-returning prototype (`PyObject *f(void);`) is listed as a variable. 375 in CPython's headers. Because the default rule claims the node first, a supplemental prototype rule cannot win it back.

## Local patch

- `cg-c-prototype` and `cg-cpp-prototype` in `src/codegrep/outline_rules.yml`, passed with `--outline-rules`.
- `_c_family_items` in `src/codegrep/astgrep.py`: drops a body-less `struct_specifier`/`union_specifier`/`enum_specifier`/`class_specifier` item unless the next non-blank byte after it is `;` (a forward declaration such as `struct opaque;`), and re-kinds a C `declaration` item of type `variable` to `function` when its name is followed by `(` in the signature.

Drop the Python side once the default rules stop matching references and stop calling prototypes variables; drop the yml rules once a default prototype rule exists, or each prototype would be listed twice.

## Suggested fix upstream

- Add `c-prototype`/`cpp-prototype`: `kind: declaration`, not inside a `compound_statement`, with a `declarator` that is a `function_declarator` named by an identifier (C++: any declarator but a `parenthesized_declarator`), or a `pointer_declarator`/`reference_declarator` with such a `function_declarator` under it (`stopBy: {kind: function_declarator}`). `int (*fp)(int);` stays out, since its `function_declarator` is named by a `parenthesized_declarator`.
- Require a body in the specifier rules (`has: {field: body}`), plus a separate rule for a forward declaration: a top-level `declaration` whose only named child is the specifier.
- In `c-global-variable`, exclude a declarator with a `function_declarator` at any depth (`not: {has: {field: declarator, stopBy: end, kind: function_declarator}}`), not only a direct one.
