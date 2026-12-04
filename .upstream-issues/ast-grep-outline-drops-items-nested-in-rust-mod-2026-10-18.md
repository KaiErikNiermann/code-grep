# ast-grep: `outline` drops every `impl`, `trait` and nested `mod` inside a Rust `mod`

Upstream: ast-grep (https://github.com/ast-grep/ast-grep), `crates/outline/src/default_rules/rust.yml` (`rust-mod-member-*`) and the two-level traversal in `crates/outline/src/combined_extractor.rs`. Reported as part of [#2957](https://github.com/ast-grep/ast-grep/issues/2957) ("a nested declaration produces no element and its members are attributed to the enclosing one"), which lists Rust `mod a { mod b { fn f() {} } }` among its repros. It was closed as completed on 2026-10-12 with no linked PR, and no commit has touched `crates/outline` since 74f869c726 (2026-10-13, an unrelated serde change).

Seen on: 0.45.3 (Arch `ast-grep-bin`) and the 0.51.0 release binary (2026-10-15, `app-x86_64-unknown-linux-gnu.zip`); main at 14934d690a (2026-10-15) has the same `rust.yml`.

## What happens

The `rust-mod` item rule has member rules only for functions, structs and enums. A member rule cannot itself be a parent (`Error: Member rule ... cannot use member rule ... as a parent`), so there is no way to add an `impl` inside a `mod` with its methods through `--outline-rules`. The impl is left out entirely and anything asking "what encloses line N" gets the whole module.

```sh
cat > nested.rs <<'RS'
mod printing {
    impl ToTokens for ItemFn {
        fn to_tokens(&self) {}
    }
    trait Helper { fn help(&self) {} }
    fn free() {}
    mod deeper { fn deep() {} }
}
RS
ast-grep outline nested.rs
# 0.51.0:
# nested.rs
#  1: mod printing
#       function: free
```

On 0.45.3, `deep` was also listed as a member of `printing` (attributed to the wrong module); on 0.51.0 it is gone. Neither lists `ToTokens for ItemFn`, `Helper` or `deeper`. syn's `src/item.rs` keeps all of its `ToTokens` impls in such a module: 559 lines that outline as one symbol.

## Local patch

`_with_module_bodies` / `_expand_modules` in `src/codegrep/astgrep.py` (commit `f14fbd7`): each inline module body is outlined again over `--stdin` as if it were a file, with every byte outside the bodies replaced by a space (newlines kept) so offsets and lines still point into the real file, and modules nested in those are expanded the same way, one run per nesting level. The result replaces the module's members. Drop it once a module's members include its impls, traits and nested modules with their own members.

## Suggested fix upstream

Let an item rule's match be re-entered for items inside a container body: for `rust-mod`, run the item rules (not only `rust-mod-member-*`) over the `declaration_list` and report them as the module's members, recursively. That is what the local patch does by re-parsing, and it would also cover #2957's other shapes (C++ nested namespaces, Python nested classes). A test with `mod a { impl T for X { fn f() {} } mod b { fn g() {} } }` expecting `a > [X > [f], b > [g]]` would hold it.
