set shell := ["bash", "-eu", "-o", "pipefail", "-c"]

# EIO_BACKEND=posix is load-bearing for semgrep on this machine: without it
# semgrep-core fails intermittently with `Cannot allocate memory
# io_uring_queue_init` and returns an empty result list, which reads as clean.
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

# --- Checks ---

# Ruff lint over src, tests and scripts
lint:
    poetry run ruff check src tests scripts

# Format with ruff (rewrites files)
fmt:
    poetry run ruff format src tests scripts

# Fail when anything is not ruff-formatted
fmt-check:
    poetry run ruff format --check src tests scripts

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

# The test suite
test *args:
    poetry run pytest {{ args }}

# Everything the pre-push hook runs
check: lint fmt-check types complexity test-semgrep-rules semgrep dupes lock-check test

# --- Backlog board ---
#
# Tasks live in backlog/ (gitignored: local planning, not shared). The board is a fork of Backlog.md
# that adds a Graph view; it serves this project on port 6425 so it can run beside other projects'
# boards on the default 6420.

# Checkout of the Backlog.md fork that adds a Graph view to the web board (override: BACKLOG_BOARD_DIR)
board_dir := env("BACKLOG_BOARD_DIR", justfile_directory() / "../Backlog.md")

# Build the board fork (needs bun 1.4.4); run again after pulling or editing the fork
board-build:
    cd {{ board_dir }} && bun install --frozen-lockfile --ignore-scripts && bun scripts/build.ts

# Open this project's Backlog board (LAN host + printed ?token= URL; `just board 6425 127.0.0.1` stays local)
board port="6425" host=env("BACKLOG_BOARD_HOST", ""):
    #!/usr/bin/env bash
    set -euo pipefail
    # On a non-loopback address the server refuses every request without a session token: open the
    # `?token=` URL it prints once per browser (it sets a cookie), or send `Authorization: Bearer
    # <token>`. The token is random per start; BACKLOG_BROWSER_TOKEN (16+ characters) keeps it across
    # restarts. Anyone who holds it can edit tasks, so treat the URL as a password.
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

# The full static-analysis gauntlet (rcp) over this repository
gauntlet *flags:
    rcp . {{ flags }}
