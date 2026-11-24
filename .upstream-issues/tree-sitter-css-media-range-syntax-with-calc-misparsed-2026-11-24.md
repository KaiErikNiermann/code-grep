# tree-sitter-css: a media or container query in range syntax with `calc()` is parsed as an ERROR and a rule set

Upstream: tree-sitter-css (https://github.com/tree-sitter/tree-sitter-css). No issue filed; a search for "range media" and "media query" found only #28 (closed, unrelated).

Seen on: 0.25.0 (PyPI `tree-sitter-css`, the latest release) and the default branch at `dda5cfc5722c429eaba1c910ca32c2c0c5bb1a3f` (2025-09-28, the 0.25.0 tag). The grammar's `_query` (grammar.js, "Media queries") has `keyword_query`, `feature_query` (`(name: value)`), `binary_query` (`and`/`or`), `unary_query`, `selector_query` and `parenthesized_query`, and no rule for the Media Queries Level 4 range form `(a <= width <= b)`.

## What happens

```css
@media (calc(400px + 1px) <= width <= calc(1000px + 1px)) {
  .a { color: red; }
}
```

parses as `ERROR (identifier "calc", ERROR "px")`, then a `rule_set` whose `selectors` are `+ 1px) <= width <= calc(1000px`, then another `ERROR` and a `media_statement`. A range query without `calc()` (`@media (width >= 40rem)`) recovers into a `media_statement` with the right extent.

Repro with py-tree-sitter:

```python
import tree_sitter_css
from tree_sitter import Language, Parser
src = b"@media (calc(400px + 1px) <= width <= calc(1000px + 1px)) {\n  .a { color: red; }\n}\n"
print(Parser(Language(tree_sitter_css.language())).parse(src).root_node)
```

In `cg outline` the at-rule then shows as a rule named `+ 1px) <= width <= calc(1000px + 1px)) { .a`. Over 2,740 `.css` files from a mix of web projects, GTK themes and test suites (173,302 outlined items) this showed in 3 items, all in Svelte's CSS test samples (`media-query`, `container-query`).

## Local patch

None. The damage is confined to the misparsed at-rule's own name and extent; the rest of the file outlines correctly.

## Suggested fix upstream

Add a `range_query` to `_query`: `seq('(', $._value, choice('<', '<=', '>', '>=', '='), $._value, optional(seq(choice('<', '<=', '>', '>='), $._value)), ')')` (Media Queries Level 4, section 2.4.3 "Evaluating Media Features in a Range Context", https://www.w3.org/TR/mediaqueries-4/#mq-range-context), and let `_value` include a `call_expression` there so `calc()` is accepted.
