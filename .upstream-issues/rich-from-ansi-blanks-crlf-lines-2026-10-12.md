# rich: `Text.from_ansi` blanks every line that ends in CRLF

Upstream: rich (https://github.com/Textualize/rich), [`rich/ansi.py`](https://github.com/Textualize/rich/blob/9d8f9a372c/rich/ansi.py#L152) `AnsiDecoder.decode_line`. Existing issue: [#4090](https://github.com/Textualize/rich/issues/4090) "Text.from_ansi leaves empty lines when input string has CRLF line endings" (open, 2026-04-22). Open fixes: [#4091](https://github.com/Textualize/rich/pull/4091) and [#4143](https://github.com/Textualize/rich/pull/4143). Closed attempts: #4099, #4113, #4145.

Seen on: 15.0.0 (the project's lock, and the latest PyPI release, in a throwaway `uvx --with rich` venv); the code is unchanged on main at 9d8f9a372c (2026-06-23).

## What happens

`decode` splits its input on `\n`, then `decode_line` keeps only what follows the last `\r` on each line, so a lone `\r` progress-bar redraw keeps only its final state. A CRLF line is `text\r` after the split, and what follows its `\r` is nothing:

```sh
uvx --with rich python -I -c 'from rich.text import Text; print(repr(Text.from_ansi("a.py:1:2: F821 x\r\nb\r\n").plain))'
# '\n\n'
```

`cg errors` uses `Text.from_ansi` to strip colour codes before its parsers run (fix for known issue 8), so a log with Windows line endings, or one captured from a TTY, came back as "no diagnostics", exit 0.

## Local patch

`parse_all` in `src/codegrep/diagnostics.py` replaces `\r\n` with `\n` before calling `Text.from_ansi`. A lone `\r` is left alone, so a progress-bar redraw still collapses to its last state. The test is `TestIssue8TerminalNoise` in `tests/test_known_issues.py`. The patch can stay after an upstream fix, since it costs nothing.

## Suggested fix upstream

Strip one trailing `\r` before the `rsplit` in `decode_line` (`line = line.removesuffix("\r").rsplit("\r", 1)[-1]`), which is what #4091 does.
