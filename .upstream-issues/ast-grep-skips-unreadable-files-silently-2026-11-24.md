# ast-grep: an unreadable file is skipped without a word by `run`, and `outline` still exits 0

Upstream: ast-grep (https://github.com/ast-grep/ast-grep). No issue found (searched "permission denied" on 2026-11-24). Where in the source the read error is dropped was not located: unverified.

Seen on: the 0.51.0 and 0.51.3 release binaries (0.51.3 is the latest release on 2026-11-24). main not built.

## What happens

```sh
printf 'def f():\n    pass\n' > a.py && chmod 000 a.py
ast-grep run --pattern pass --lang python -- a.py; echo "exit=$?"
# (nothing on stdout or stderr)
# exit=1            <- the same status as "no match"
ast-grep outline a.py; echo "exit=$?"
# ERROR: Cannot extract outline from a.py: Cannot read file a.py: Permission denied (os error 13)
# nothing found
# exit=0
rg pass a.py; echo "exit=$?"
# rg: a.py: Permission denied (os error 13)
# exit=2
```

The same holds for an unreadable file inside a directory being searched: `run` reports the readable files' matches and nothing about the one it skipped. A caller cannot tell "no match" from "could not look".

## Local patch

In `src/codegrep/paths.py`, `check_paths` refuses a path named on the command line that cannot be read (exit 2). In `src/codegrep/astgrep.py`, `_warn_unreadable`/`_readable_files` name the unreadable files under a directory given to `cg ast` (and skip them in cg's own tree-sitter readers), and `_run_proc` turns `outline`'s `ERROR:` stderr lines into warnings. Drop the directory walk once `run` reports unreadable files and exits 2 for them, as rg does.

## Suggested fix upstream

Print a `Permission denied` line for each file that cannot be read, in `run`, `scan` and `outline`, and exit 2 when any was skipped (rg's convention), or at least non-zero for `outline`.
