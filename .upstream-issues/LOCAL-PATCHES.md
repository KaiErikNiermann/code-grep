# Local patches for upstream issues

| Patch | Upstream | Record |
| --- | --- | --- |
| `src/codegrep/outline_rules.yml` via `--outline-rules` in `src/codegrep/astgrep.py` | ast-grep, no issue filed | `ast-grep-outline-skips-c-pointer-returning-functions-2026-10-11.md` |
| `\r\n` -> `\n` before `Text.from_ansi` in `parse_all`, `src/codegrep/diagnostics.py` | rich [#4090](https://github.com/Textualize/rich/issues/4090) | `rich-from-ansi-blanks-crlf-lines-2026-10-12.md` |
| `cg-cpp-inline-method` and any-depth pointer rules in `src/codegrep/outline_rules.yml`; `_PAREN_DECLARATOR_NAME` in `src/codegrep/astgrep.py` | ast-grep, no issue filed | `ast-grep-outline-skips-c-pointer-returning-functions-2026-10-11.md` |
