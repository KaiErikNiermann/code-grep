# Known issues

Found while using `cg` in anger. Each entry records what was observed, how to
reproduce it, and why it matters — not a proposed fix.

Struck-through headings are fixed; the body is kept as the record of what was
observed, and each entry ends with what the fix was.

---

## ~~1. `cg find` does not validate its path, so a typo reads as "no matches"~~

**Fixed** in `61a81a2`. Path validation moved out of `astgrep` into
`codegrep.paths` — it is a property of every back end, not of ast-grep — and
`search.raw_hits` now calls it, so `cg find` fails with `error: no such path`
and exit 2 like every other subcommand. The ripgrep failure check was also
judging errors by whether stdout was empty, which under `--json` it never is;
it now judges by whether any match was parsed.

**Severity: high.** This is the failure mode the skill doc itself calls out as
the one that "can cause real damage", and `find` is the subcommand that has it.

`find` is the only subcommand that accepts a nonexistent path and reports an
empty result. Every other one errors with exit 2:

```console
$ cg find 'Substrate' src/nope.ts        # file does not exist
no matches
$ echo $?
1

$ cg find 'x' src/nope/                  # directory does not exist
no matches
$ echo $?
1

$ cg ast '$X.foo()' src/nope/ --lang typescript
error: no such path: src/nope/
$ echo $?
2

$ cg show src/nope.ts@bar
error: no such file: src/nope.ts
$ echo $?
2

$ cg outline src/nope.ts
error: no such path: src/nope.ts
$ echo $?
2
```

The realistic shape is not an obviously fake path — it is a plausible typo in a
real tree:

```console
$ cg find 'listClaimsDetector' src/substrate/detector/    # real dir is detectors/
no matches
```

That is indistinguishable from "this symbol is not used here", which is the
conclusion someone is usually reaching for when they scope a search to a
directory. `README`/skill guidance says *"A path that does not exist — fails
with `error: no such path`, exit 2. ast-grep itself exits 0 there, so never read
an empty result as 'no matches' without checking the path."* — so the
documented contract is that this cannot happen, and for `find` it does.

Exit 1 vs exit 2 does distinguish the two cases for a caller that checks, but
"no matches" is also exit 1, so the exit code alone cannot separate "searched,
found nothing" from "never searched".

Observed with `cg 0.1.0`.

---

## ~~2. `cg find` regex flavour is undocumented, and a grep habit fails silently~~

**Fixed** in `688abd6` (behaviour) and `317be41` (docs). README, SKILL.md and
`cg find --help` now name the flavour and show both forms. Since the pattern is
well-formed there is still nothing to flag at match time — so on an *empty*
result the pattern is scanned for escapes that only mean something in BRE
(`\|`, `\(`, `\+`, `\?`, `\{`) and a hint naming the ERE equivalent goes to
stderr, where it cannot corrupt a piped or `--json` result.

`find` is presented as the replacement for `grep -rn`, so a caller carries grep
habits into it. It is ripgrep underneath — Rust regex, ERE-flavoured — where
`\|` is a literal pipe rather than alternation:

```console
$ cg find 'Substrate\|makeListQuery' src/entrypoints/background.ts
no matches

$ cg find 'Substrate|makeListQuery' src/entrypoints/background.ts
  19:10  -  import { Substrate } from "@/substrate/service";
  ...
  18 match(es) in 1 file(s)
```

The first form is a well-formed pattern that legitimately matches nothing, so
there is nothing for the tool to warn about — but the decision table says "Find
text, know where it lives → `cg find PAT`, not `grep -rn PAT`" without ever
naming the flavour, and BRE-style alternation is the single most common thing a
grep user brings across. It compounds issue 1: both mistakes produce the same
"no matches" line.

Observed with `cg 0.1.0`.

---

## What worked well, for contrast

Recording these so the issues above are not read as a general verdict:

- `cmd 2>&1 | cg errors --no-warnings` on `tsc --noEmit` output — prints
  `no diagnostics` on a clean run and `file:line:col` otherwise. Replaced every
  ad-hoc grep over compiler output in the session.
- `cg show F@name` and `cg show F:N` — bounded correctly every time, including
  on a 1700-line generated-ish script where a `sed` window would have been a
  guess.
- `cg outline DIR --kind function` — one call replaced reading five files.
- `cg find` annotating each hit with its enclosing symbol — repeatedly removed
  the need to open the file at all.
