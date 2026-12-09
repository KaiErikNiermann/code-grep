set shell := ["bash", "-eu", "-o", "pipefail", "-c"]
set dotenv-load

# EIO_BACKEND=posix avoids an intermittent semgrep-core failure where a low
# RLIMIT_MEMLOCK makes it fail with `Cannot allocate memory
# io_uring_queue_init` and return an empty result list, which reads as clean.
export EIO_BACKEND := "posix"

# List the recipes
default:
    @just --list

# --- Development setup ---

# Install the package and dev tools into the Poetry venv
setup:
    poetry install

# Install `cg` globally, editable, so it tracks this tree
install-global:
    pipx install --force --editable .

# Link the code-grep skill into Claude Code's skills directory (override: CLAUDE_SKILLS_DIR)
install-skill skills_dir=env("CLAUDE_SKILLS_DIR", home_directory() / ".claude/skills"):
    mkdir -p {{ quote(skills_dir) }}
    ln -sfn {{ quote(justfile_directory() / "skills/code-grep") }} {{ quote(skills_dir / "code-grep") }}

# --- Checks ---

# Ruff lint over src, tests, scripts and the docs' Python
lint:
    poetry run ruff check src tests scripts docs

# Format with ruff (rewrites files)
fmt:
    poetry run ruff format src tests scripts docs

# Fail when anything is not ruff-formatted
fmt-check:
    poetry run ruff format --check src tests scripts docs

# Pyrefly (the fast pass) then Pyright strict (the checker of record)
types:
    poetry run pyrefly check
    poetry run pyright

# Cyclomatic complexity: nothing above grade B in src, scripts and tests
complexity:
    poetry run xenon --max-absolute B --max-modules B --max-average A --exclude "tests/fixtures/*" src/codegrep scripts tests

# The project's own semgrep rules (.semgrep/) over the code
semgrep:
    poetry run semgrep --metrics=off --quiet --error --config .semgrep/codegrep.yml src tests scripts --exclude tests/fixtures

# The planted ruleid/ok cases of the project's semgrep rules
test-semgrep-rules:
    poetry run semgrep --metrics=off --test --config .semgrep/codegrep.yml .semgrep/codegrep.py

# Duplicated code past the threshold in .jscpd.json
dupes:
    jscpd

# The lock file matches pyproject.toml
lock-check:
    poetry check --lock

# The test suite (arguments reach pytest as given, quoting kept)
[positional-arguments]
test *args:
    poetry run pytest "$@"

# Everything the pre-push hook runs
check: lint fmt-check types complexity test-semgrep-rules semgrep dupes lock-check test

# --- Docs ---

# Build the Sphinx site into docs/_build/html, failing on any warning
docs:
    poetry run sphinx-build -W --keep-going -b html docs docs/_build/html

# Serve the built docs on http://127.0.0.1:8000 (run `just docs` first)
docs-serve port="8000":
    poetry run python -m http.server {{ port }} --bind 127.0.0.1 --directory docs/_build/html

# --- Backlog board ---
#
# Optional, for maintainers: tasks live in backlog/ (gitignored: local planning, not shared). The
# board is served by a build of Backlog.md (https://github.com/MrLesk/Backlog.md) on port 6425, so it
# can run beside other projects' boards on the default 6420. Set BACKLOG_BOARD_DIR to its checkout,
# in the environment or in a gitignored .env next to this file.

# Checkout of Backlog.md whose dist/backlog serves the board (set BACKLOG_BOARD_DIR)
board_dir := env("BACKLOG_BOARD_DIR", "")

# Build the board fork (needs bun 1.4.4); run again after pulling or editing the fork
board-build:
    test -n {{ quote(board_dir) }} || { echo "set BACKLOG_BOARD_DIR to a Backlog.md checkout" >&2; exit 1; }
    cd {{ quote(board_dir) }} && bun install --frozen-lockfile --ignore-scripts && bun scripts/build.ts

# Open this project's Backlog board (LAN host + printed ?token= URL; `just board 6425 127.0.0.1` stays local)
board port="6425" host=env("BACKLOG_BOARD_HOST", ""):
    #!/usr/bin/env bash
    set -euo pipefail
    # On a non-loopback address the server refuses every request without a session token: open the
    # `?token=` URL it prints once per browser (it sets a cookie), or send `Authorization: Bearer
    # <token>`. The token is random per start; BACKLOG_BROWSER_TOKEN (16+ characters) keeps it across
    # restarts. Anyone who holds it can edit tasks, so treat the URL as a password.
    test -n {{ quote(board_dir) }} || { echo "set BACKLOG_BOARD_DIR to a Backlog.md checkout" >&2; exit 1; }
    test -x {{ board_dir }}/dist/backlog || { echo "no build in {{ board_dir }}: run just board-build (or set BACKLOG_BOARD_DIR)" >&2; exit 1; }
    test -f backlog/config.yml || { echo "no backlog/ here: run {{ board_dir }}/dist/backlog init" >&2; exit 1; }
    host={{ quote(host) }}
    if [ -z "$host" ]; then
        # The source address of the default route, i.e. this machine's LAN address.
        host=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "src") { print $(i + 1); exit }}' || true)
        host=${host:-127.0.0.1}
    fi
    echo "board on http://$host:{{ port }} (open the ?token= URL printed below unless the host is 127.0.0.1)" >&2
    exec {{ board_dir }}/dist/backlog browser --port {{ port }} --host "$host" --no-open

# --- Diagnostics ---

# Check outline invariants on a random sample of real files under ROOT
sweep root per_ext="30" seed="7":
    poetry run python scripts/outline_sweep.py "{{ root }}" "{{ per_ext }}" "{{ seed }}"

# Check show/find/ast queries and outlines under neutral edits (CRLF, BOM, ...) on real files under ROOT
fuzz root per_ext="30" seed="7":
    poetry run python -m scripts.query_fuzz "{{ root }}" "{{ per_ext }}" "{{ seed }}"

# Outline a tree into a dump, compare two dumps, or re-outline what changed (see scripts/outline_diff.py)
[positional-arguments]
outline-diff *args:
    poetry run python -m scripts.outline_diff "$@"

# The full static-analysis gauntlet (rcp) over this repository
[positional-arguments]
gauntlet *flags:
    rcp . "$@"
