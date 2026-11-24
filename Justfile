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

# --- Diagnostics ---

# Check outline invariants on a random sample of real files under ROOT
sweep root per_ext="30" seed="7":
    poetry run python scripts/outline_sweep.py "{{ root }}" "{{ per_ext }}" "{{ seed }}"

# The full static-analysis gauntlet (rcp) over this repository
gauntlet *flags:
    rcp . {{ flags }}
