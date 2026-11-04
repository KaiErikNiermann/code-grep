# ast-grep: TypeScript/JavaScript `outline` drops destructured bindings, or lists the whole pattern as one constant, and calls a typed `let` a constant

Upstream: ast-grep (https://github.com/ast-grep/ast-grep), [`crates/outline/src/default_rules/typescript.yml`](https://github.com/ast-grep/ast-grep/blob/e83806463b/crates/outline/src/default_rules/typescript.yml) (`ts-top-level-const`, `ts-top-level-const-typed`, `ts-export-const`) and `javascript.yml`. No existing issue found (searched "outline destructuring").

Seen on: 0.51.0 (installed) and 0.51.1 (PyPI `ast-grep-cli`, released 2026-11-02); `typescript.yml` and `javascript.yml` are byte-identical on main at e83806463b (2026-11-02).

## What happens

```sh
printf 'let { a, b } = o;\nlet { u }: P = o;\nlet typed: number = 1;\nexport const { ex } = o;\n' > d.ts
ast-grep outline --json=compact d.ts | python3 -c 'import json,sys; [print(i["range"]["start"]["line"]+1, i["symbolType"], repr(i["name"])) for r in json.load(sys.stdin) for i in r["items"]]'
# 2 constant '{ u }'
# 3 constant 'typed'
# 4 constant '{ ex }'
```

- No rule matches a destructuring declaration's bindings, so `let { a, b } = o;` is missing. In a Svelte 5 component this is how props are declared (`let { title, count = 0 } = $props();`), so the component's interface is not in the outline. Across 314 local `.svelte` files, 242 bindings were missing.
- `ts-top-level-const-typed` is a pattern rule (`const $NAME: $TYPE = $VALUE;` with `selector: variable_declarator`) and does not check the keyword, so a typed `let` is listed as a `constant` (line 3). `$NAME` also matches a destructuring pattern, so a typed destructuring is one constant named `{ u }` (line 2). `ts-export-const` (`export const $NAME = $VALUE;`) does the same for an exported one (line 4).
- The default rule claims the node first, and an item nested in another item is not listed, so a supplemental per-binding rule cannot list these bindings itself.

## Local patch

- `cg-ts-destructured`, `cg-tsx-destructured` and `cg-js-destructured`, now written once as `cg-JS_ID-destructured` in `src/codegrep/outline_rules_js.yml`: one item per top-level binding (shorthand, renamed, defaulted, nested, array, rest).
- `_js_family_items`, `_split_patterns`, `_bare_let` and `_js_kind` in `src/codegrep/astgrep.py` (named `_with_destructured` and `_binding_kind` when first written): an item named for a pattern is re-outlined from stdin with only `let <pattern>` left (type and value blanked, offsets kept), so no default rule claims it, and each binding is kinded by its own `const`/`let`/`var` keyword.

Update, same day: `_js_family_items` / `_js_kind` in `src/codegrep/astgrep.py` now kind every `constant`/`variable` item by its declaration's own keyword (at the item's start, right before a first declarator, or from the `lexical_declaration` range an `ast-grep scan` gives for a later declarator), so a typed `let` is a variable. They also re-kind `ts-type`/`ts-export-type` items from `struct` to `type`: those two rules call a type alias a `struct`, which upstream could fix by giving them `symbolType: typeParameter` or adding a type-alias kind.

Also seen: no TypeScript or JavaScript rule matches a `var` declaration (`var v = 1;` outlines to nothing on 0.51.1). Patched by `cg-JS_ID-var` and `cg-JS_ID-var-function` in `src/codegrep/outline_rules_js.yml`, which `astgrep.py` expands once per JavaScript-family language; the destructuring rules moved there too, and now say `isExported` only inside an `export_statement` (they said `true` for every binding). Upstream could add `variable_declaration` beside `lexical_declaration` in the `*-top-level-let` rules.

## Suggested fix upstream

- Add a binding rule like `cg-ts-destructured` to the defaults: `any` of `shorthand_property_identifier_pattern`, or an `identifier` inside an `array_pattern`, a `rest_pattern`, a `pair_pattern`'s `value` or an `object_assignment_pattern`'s `left`, inside a `lexical_declaration`/`variable_declaration` at the top of the `program` or in an `export_statement`, with a `stopBy` at function bodies and parameters.
- Constrain `$NAME` in `ts-top-level-const-typed` and `ts-export-const` to `kind: identifier` (`constraints: {NAME: {kind: identifier}}`), and require `regex: '^const\b'` on the `lexical_declaration` in `ts-top-level-const-typed`, as `ts-top-level-const` already does.
