# semgrep: exact and narrow pins hold mcp and wcmatch at versions with published advisories

Upstream: semgrep (https://github.com/semgrep/semgrep), [`cli/pyproject.toml` lines 66 and 84 at f769b01a94](https://github.com/semgrep/semgrep/blob/f769b01a94fbe8cb4f71bc71a6590f37c0596b0a/cli/pyproject.toml#L66-L84): `"mcp==1.29.0"` and `"wcmatch~=8.3"`. No issue searched for yet.

Seen on: semgrep 1.188.0 (the newest release on PyPI on 2026-12-04) and the default branch `develop` at f769b01a94, which have the same pins. 1.188.0 moved `opentelemetry-api` to `~=1.45.2`, which cleared that package's advisories here; 1.186.0 pinned it below 1.38.

## What happens

A project that installs semgrep as a dev dependency cannot resolve mcp or wcmatch to a version without advisories:

```
$ poetry add --group dev 'semgrep@^1.188.0'
$ poetry show mcp wcmatch | grep -E '^ (name|version)'
 name         : mcp
 version      : 1.29.0
 name         : wcmatch
 version      : 8.5.2
$ osv-scanner scan source --lockfile poetry.lock --format json   # osv-scanner v2, exit 1
# package, version and advisory ids from .results[].packages[]:
mcp 1.29.0 GHSA-5h93-6whr-6q8j GHSA-84m7-p3x7-pcfv GHSA-qx49-fqc8-xw99 GHSA-rwrf-2pqf-9j8j GHSA-w4fh-qvv9-3v23
wcmatch 8.5.2 GHSA-53pm-wgxf-c6qf
```

GHSA-53pm-wgxf-c6qf is a polynomial-time ReDoS when matching untrusted names against multi-star patterns.

pip-audit names the fixes: mcp 1.30.0 (or 2.2.0) and wcmatch 11.2.

## Effect here

None found in use. code-grep runs semgrep only on its own repository (its rules and their test cases), never semgrep's MCP server or its HTTP transports, so the mcp advisories (HTTP client and server transports, OAuth) are not reached. Where semgrep uses wcmatch was not traced; it probably matches path globs, and the only globs and paths it sees here are this repository's own. Both are dev-only: neither is in code-grep's runtime dependencies or its wheel.

## Local patch

None. Poetry has no way to override another package's exact `==` pin, so the advisories stay until semgrep relaxes the pins.

## Suggested fix upstream

Relax to `mcp>=1.30.0,<2` (or move to 2.x) and `wcmatch>=11.2`, after checking the wcmatch 9-11 changelogs for glob-semantics changes that would alter which files semgrep includes.
