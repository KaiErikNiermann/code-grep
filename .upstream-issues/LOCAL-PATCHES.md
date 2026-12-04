# Local patches for upstream issues

| Patch | Upstream | Record |
| --- | --- | --- |
| `src/codegrep/outline_rules.yml` via `--outline-rules` in `src/codegrep/astgrep.py` | ast-grep, no issue filed | `ast-grep-outline-skips-c-pointer-returning-functions-2026-10-11.md` |
| `\r\n` -> `\n` before `Text.from_ansi` in `parse_all`, `src/codegrep/diagnostics.py` | rich [#4090](https://github.com/Textualize/rich/issues/4090) | `rich-from-ansi-blanks-crlf-lines-2026-10-12.md` |
| `cg-cpp-inline-method` and any-depth pointer rules in `src/codegrep/outline_rules.yml`; `_PAREN_DECLARATOR_NAME` in `src/codegrep/astgrep.py` | ast-grep, no issue filed | `ast-grep-outline-skips-c-pointer-returning-functions-2026-10-11.md` |
| `_with_module_bodies` / `_expand_modules` in `src/codegrep/astgrep.py` | ast-grep [#2957](https://github.com/ast-grep/ast-grep/issues/2957) (closed, not fixed in 0.51.0) | `ast-grep-outline-drops-items-nested-in-rust-mod-2026-10-18.md` |
| `tree-sitter (>=0.25.2,<0.26)` pin in `pyproject.toml` | py-tree-sitter [#472](https://github.com/tree-sitter/py-tree-sitter/issues/472), [#505](https://github.com/tree-sitter/py-tree-sitter/issues/505) (fixed on master, unreleased) | `py-tree-sitter-point-use-after-free-segfault-2026-11-03.md` |
| `cg-c-prototype` / `cg-cpp-prototype` in `src/codegrep/outline_rules.yml`; `_c_family_items` in `src/codegrep/astgrep.py` | ast-grep, no issue filed | `ast-grep-outline-c-prototypes-missing-and-type-references-listed-2026-11-04.md` |
| `cg-JS_ID-destructured`, `cg-JS_ID-var`, `cg-JS_ID-var-function` in `src/codegrep/outline_rules_js.yml`; `_js_family_items` / `_split_patterns` / `_bare_let` / `_js_kind` in `src/codegrep/astgrep.py` | ast-grep, no issue filed | `ast-grep-outline-ts-destructuring-missing-or-named-for-pattern-2026-11-04.md` |
| `cg-C_ID-typedef*` in `src/codegrep/outline_rules_c.yml` (C and C++); `cg-c-function-pointer-variable`, `cg-cpp-using-alias`, `cg-cpp-member-alias` in `src/codegrep/outline_rules.yml`; `_c_item` / `_specifiers_in_variables` in `src/codegrep/astgrep.py` | ast-grep, no issue filed | `ast-grep-outline-c-prototypes-missing-and-type-references-listed-2026-11-04.md` |
| `cg-cpp-pointer-member-method` in `src/codegrep/outline_rules.yml`; `_cpp_members` / `_cpp_member` in `src/codegrep/astgrep.py` | ast-grep, no issue filed | `ast-grep-outline-skips-c-pointer-returning-functions-2026-10-11.md` |
| `_LINKAGE_BEFORE_TYPEDEF` in `src/codegrep/astgrep.py` | tree-sitter-c, no issue filed | `tree-sitter-c-extern-c-typedef-misparsed-2026-11-04.md` |
| `plugins.ast_grep_config()` / `plugins.outline_rules()` in `src/codegrep/plugins/__init__.py` (the flag and the rules are passed only for plugins whose `unavailable_reason()` is None) | ast-grep, no issue filed | `ast-grep-outline-rules-for-ignored-custom-language-fail-opaquely-2026-11-16.md` |
| `src/codegrep/outline_rules_{lua,elixir,scala,haskell}.yml` via `_OUTLINE_RULES`; `_merged_equations` in `src/codegrep/astgrep.py` | ast-grep, no issue filed | `ast-grep-outline-has-no-rules-for-lua-elixir-scala-haskell-2026-11-24.md` |
| `check_paths` readability in `src/codegrep/paths.py`; `_warn_unreadable` / `_readable_files` / `_run_proc` in `src/codegrep/astgrep.py` | ast-grep, no issue filed | `ast-grep-skips-unreadable-files-silently-2026-11-24.md` |
| `_cpp_member` constructor re-kind in `src/codegrep/astgrep.py`; `cg-cpp-template-pointer-member-method` in `src/codegrep/outline_rules.yml` | ast-grep, no issue filed | `ast-grep-outline-cpp-templated-member-declaration-is-a-constructor-2026-11-24.md` |
