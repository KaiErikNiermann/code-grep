# ast-grep: `outline` lists nothing for Lua, Elixir, Scala and Haskell files

Upstream: ast-grep (https://github.com/ast-grep/ast-grep), `crates/outline/src/default_rules/`. No issue found (searched "outline lua", "outline haskell" on 2026-11-24).

Seen on: the 0.51.0 and 0.51.3 release binaries (`app-x86_64-unknown-linux-gnu.zip`, 0.51.3 is the latest release on 2026-11-24). main at [9065b02439](https://github.com/ast-grep/ast-grep/tree/9065b02439d9b80aaa726ab41fcaa2f3854c66b3/crates/outline/src/default_rules) has default rules for c, cpp, csharp, go, java, javascript, kotlin, markdown, php, python, ruby, rust, swift and typescript only.

## What happens

All four grammars are built in (`run --lang lua` works), but `outline` has no rules for them, so every file outlines to an empty item list with exit 0: the same answer as a file with no definitions.

```sh
printf 'function greet()\nend\n' > g.lua
printf 'greet :: Int\ngreet = 1\n' > g.hs
printf 'object G {\n  def greet(): Unit = ()\n}\n' > g.scala
printf 'defmodule G do\n  def greet, do: :ok\nend\n' > g.ex
ast-grep outline --json=stream g.lua g.hs g.scala g.ex
# every record has "items": []
```

## Local patch

`src/codegrep/outline_rules_{lua,elixir,scala,haskell}.yml`, passed with `--outline-rules` (`_OUTLINE_RULES` in `src/codegrep/astgrep.py`), plus `_merged_equations` there, which folds a Haskell signature and its equations into one item. Drop the rule files a release ships defaults for, after checking the defaults list the same shapes (the files' own comments list them; `tests/test_tasks.py` TASK-1 holds them).

## Suggested fix upstream

Default rules for the four, which cg's files could seed: Lua `function_declaration` (any name form) and function-valued assignments; Elixir `call` nodes whose target is `defmodule`/`defprotocol`/`defimpl` (items) and the `def` family (members, named past a `when` guard); Scala class/object/trait/enum/type/def/val with members; Haskell function, signature, bind, data/newtype, type synonym, class and instance. Haskell also needs one item per binding rather than one per equation, which a rule cannot express today.
