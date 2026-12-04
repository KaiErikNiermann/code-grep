# ast-grep: an outline rule naming a custom language that is not loaded fails with "data did not match any variant of untagged enum SgLang"

Upstream: ast-grep (https://github.com/ast-grep/ast-grep), the `--outline-rules` loader and the `customLanguages` handling in `sgconfig.yml`. No issue filed.

Seen on: 0.51.0 (Arch `ast-grep-bin`) and 0.51.3, the latest release at the time (release binary `app-x86_64-unknown-linux-gnu.zip`). Not checked on the default branch.

## What happens

Since 0.51 a `customLanguages` entry in `sgconfig.yml` is skipped unless `--custom-languages allow` (or `trust`) is passed, with one warning on stderr. Two consequences:

- An outline rule file whose rules say `language: <custom>` then makes the whole `outline` call fail, for every file, with an error that does not mention custom languages.
- Without the flag, a file with the custom extension is skipped: `outline` prints `nothing found` and exits normally, so it reads as an empty file.

```sh
# sgconfig.yml: customLanguages: {compix: {libraryPath: /abs/compix.so, extensions: [cx], expandoChar: _}}
# rules.yml:    one rule with `language: compix`
ast-grep outline --config sgconfig.yml --outline-rules rules.yml prog.cx
# Warning: custom languages are ignored because native libraries can execute malicious code. ...
# Error: Cannot parse outline rules rules.yml
# Caused by:
#     data did not match any variant of untagged enum SgLang

ast-grep outline --config sgconfig.yml prog.cx
# Warning: custom languages are ignored ...
# nothing found

ast-grep outline --config sgconfig.yml --custom-languages allow --outline-rules rules.yml prog.cx   # works
```

Also: `symbolType: import` and `role: import` are rejected (`expected one of file, module, ..., item, member`), so a custom language's imports cannot be marked through outline rules.

## Local patch

`codegrep.plugins.ast_grep_config` passes `--custom-languages allow` and the compix outline rules only when the grammar library built from cg's own vendored sources is available, and otherwise leaves both out, so the other languages' outlines keep working.

## Suggested fix upstream

Name the ignored custom language in the rule-parsing error (for example "language `compix` is a custom language and was not loaded; pass `--custom-languages allow`"), and print the warning once per skipped file extension that was seen rather than only at startup.
