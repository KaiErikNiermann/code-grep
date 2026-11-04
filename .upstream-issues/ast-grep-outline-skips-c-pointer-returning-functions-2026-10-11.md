# ast-grep: `outline` never lists a C or C++ function that returns a pointer or reference

Upstream: ast-grep (https://github.com/ast-grep/ast-grep), [`crates/outline/src/default_rules/c.yml`](https://github.com/ast-grep/ast-grep/blob/4118186ecc/crates/outline/src/default_rules/c.yml) (`c-function`) and `cpp.yml` (`cpp-function`). No existing issue found (searched "outline pointer"). The last change to these rules, [3b5a5eb2b7](https://github.com/ast-grep/ast-grep/commit/3b5a5eb2b7) "fix(outline): capture C/C++ declarator identifier names (#2946)", 2026-10-04, did not cover it.

Seen on: 0.45.3 (Arch package) and the 0.50.0 release binary (2026-10-09, `app-x86_64-unknown-linux-gnu.zip`); the rule is unchanged on main at 4118186ecc (2026-10-07).

## What happens

Both rules require `function_definition` > `declarator: function_declarator`. A pointer or reference return type wraps the `function_declarator` in a `pointer_declarator` / `reference_declarator`, so the rule does not match and the function is silently left out. For `struct s *r(void)` the outline lists the `struct s` instead.

```sh
printf 'int *p(void) { return 0; }\nint q(void) { return 0; }\nstruct s *r(void) { return 0; }\nint **t(void) { return 0; }\n' > ptr.c
ast-grep outline ptr.c
# ptr.c
# 2: int q(void) { return 0; }
# 3: struct s
printf 'int *p() { return 0; }\nint &rr(int &x) { return x; }\nint q() { return 0; }\n' > ptr.cpp
ast-grep outline ptr.cpp
# ptr.cpp
# 3: int q() { return 0; }
```

In CPython extension code nearly every function returns `PyObject *`; psutil's C sources outline to 206 functions with the default rules and 366 with the supplemental rules below.

Separate, smaller gap in the same file: `cpp.yml` has no rule for a method *defined* inside a class body (`class K { int m() { return 0; } };`), only for declarations (`field_declaration`).

## Local patch

`src/codegrep/outline_rules.yml`, passed to every `ast-grep outline` call with `--outline-rules` (commit `cb0baa3`). It adds `cg-c-pointer-function` and `cg-cpp-pointer-function`, matching one or two pointer/reference wrappers. Drop it once the default rules match through the wrappers; a duplicate match would then list each pointer-returning function twice.

## Suggested fix upstream

Let the declarator chain be traversed instead of requiring a direct child, e.g. in `c-function`:

```yaml
rule:
  kind: function_definition
  has:
    field: declarator
    any:
      - kind: function_declarator
        has: {field: declarator, pattern: $NAME}
      - kind: pointer_declarator
        has:
          stopBy: {not: {any: [{kind: pointer_declarator}, {kind: function_declarator}]}}
          kind: function_declarator
          has: {field: declarator, pattern: $NAME}
```

Checked on 0.45.3 with `--no-default-outline-rules --outline-rules`: it lists `p`, `q`, `r`, `t` for `int *p(void (*cb)(int))`, `int q(void)`, `struct s *r(void)`, `int **t(void)`, and does not pick up the parameter's `(*cb)` declarator. Add `reference_declarator` for C++ (its inner declarator is an unnamed child, not a `declarator` field). A test with `T *f`, `T **f` and `T &f` alongside the existing ones in `crates/outline/tests/c_family_outline_rules.rs` would hold it.

## Update 2026-10-12: two more shapes, and the inline-method gap patched

Rechecked on main at ea5546303f (2026-10-11) and the 0.50.0 release: `c-function`, `cpp-function` and `cpp-member-method` are unchanged.

Two more declarator shapes are mis-handled by the same rules:

```sh
printf 'static int ***triple(void) { return 0; }\nint (*get_handler(int k))(int) { return 0; }\n' > more.c
ast-grep outline --json=compact more.c | python3 -c 'import json,sys; print([i["name"] for r in json.load(sys.stdin) for i in r["items"]])'
# ['(*get_handler(int k))']
```

- Three or more pointer levels (`T ***f`) are missed. The first local patch matched only one or two levels.
- A function that returns a function pointer does match `c-function`, because its outermost declarator is a `function_declarator`. But that declarator's `declarator` field is a `parenthesized_declarator`, so `pattern: $NAME` captures `(*get_handler(int k))` as the name. Looking up `get_handler` by name then fails.

The inline-method gap noted above, repro:

```sh
printf 'struct C {\n  int plain() { return 1; }\n  int *ptr() { return 0; }\n};\n' > s.cpp
ast-grep outline s.cpp
# s.cpp
# 1: struct C {
```

The local patch now covers all three. `outline_rules.yml` matches any depth of pointer/reference wrappers (`stopBy: {kind: function_declarator}`) and adds `cg-cpp-inline-method` (role `member`, `parentRuleIds: [cpp-class, cpp-struct]`, `kind: function_definition`). `_parse_symbol` in `src/codegrep/astgrep.py` takes the identifier out of a parenthesized name. That last one cannot be done with a supplemental rule, since the default rule claims the node first. Upstream, `c-function`/`cpp-function` could require `has: {field: declarator, kind: identifier}` (or `field_identifier`/`qualified_identifier` for C++), and a separate rule could reach the identifier through `parenthesized_declarator`.

## Update 2026-11-04: in-class method declarations, and function-pointer fields

Rechecked on 0.51.1; `cpp.yml` unchanged on main at e83806463b.

```sh
printf 'struct A {\n  void *f();\n  int &g();\n  int h();\n  int (*cb)(int);\n};\n' > m.hpp
ast-grep outline m.hpp
```

0.51.1 lists `h` and `(*cb)` as methods, and `f` and `g` as fields. `cpp-member-method` requires a declaration's declarator to be a `function_declarator`, so a pointer or reference return type makes `cpp-member-field` claim the method as a field. And `cpp-member-method`'s `$NAME` accepts a `parenthesized_declarator`, so a function-pointer field is a method named `(*cb)`. `void *operator new(size_t);` declared in a class matches neither rule and is missing.

Local patch: `_cpp_members` / `_cpp_member` in `src/codegrep/astgrep.py` re-kind a field whose name is followed by `(` in its declaration as a method, and a method named in parentheses as a field named by its last identifier (`(S::* eat)` is `eat`); `cg-cpp-pointer-member-method` in `src/codegrep/outline_rules.yml` lists the pointer-returning methods no default matches.

Suggested fix upstream: let `cpp-member-method` reach the `function_declarator` through `pointer_declarator`/`reference_declarator` (as for `cpp-function` above), require its `$NAME` not be a `parenthesized_declarator`, and add `not: {has: {field: declarator, stopBy: end, kind: function_declarator}}` to `cpp-member-field`.
