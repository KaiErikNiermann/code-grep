# ast-grep: a templated C++ member declaration is outlined as a constructor, and one returning a pointer is missing

Upstream: ast-grep (https://github.com/ast-grep/ast-grep), the `cpp-member-constructor` rule in [`crates/outline/src/default_rules/cpp.yml` lines 89-103 at 9065b02439](https://github.com/ast-grep/ast-grep/blob/9065b02439d9b80aaa726ab41fcaa2f3854c66b3/crates/outline/src/default_rules/cpp.yml#L89-L103). No issue found (searched "outline constructor template" on 2026-11-24).

Seen on: the 0.51.0 and 0.51.3 release binaries; main at 9065b02439 has the rule unchanged.

## What happens

The rule calls every `declaration` in a class body whose declarator is a `function_declarator` a constructor:

```yaml
id: cpp-member-constructor
...
symbolType: constructor
rule:
  kind: declaration
  has:
    field: declarator
    kind: function_declarator
```

A non-templated method declaration is a `field_declaration`, so only constructors meet that. But a templated member declaration is a `declaration` inside a `template_declaration`, so it is a "constructor" too; with a pointer or reference return type its declarator is a `pointer_declarator`, which no member rule matches, and it is missing.

```sh
printf 'class A {\n  template <typename T> void f(T);\n  template <typename T> T* p();\n  A();\n};\n' > t.hpp
ast-grep outline t.hpp
# t.hpp
# 1: class A {
#      constructor: f, A
# (no p; the same on 0.51.3)
```

## Local patch

`_cpp_member` in `src/codegrep/astgrep.py` re-kinds a "constructor" not named for its class as a method, and `cg-cpp-template-pointer-member-method` in `src/codegrep/outline_rules.yml` lists the pointer and reference ones. Drop both once the default rule checks the name against the class, or skips declarations inside a `template_declaration` that are not named for the class.

## Suggested fix upstream

Constrain `cpp-member-constructor` to a declarator named like the enclosing class (or a destructor), and add a method rule for `template_declaration > declaration` with any depth of pointer or reference declarators.
