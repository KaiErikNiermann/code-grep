"""Judge a child tool's exit status, so a failure is never read as an empty answer.

rg and ast-grep exit 1 for "no matches", which is not an error. Any other status
is a failure even when the tool printed something first: rg exits 2 with some
hits when a path was unreadable, and a crash mid-stream leaves half a JSON
stream. Judging failure by empty stdout instead (`returncode != 0 and not
stdout`) let such a partial result pass as complete (known issue 11).
"""

from __future__ import annotations

import logging
import subprocess
from typing import Final

log = logging.getLogger(__name__)

# rg and ast-grep: 0 found something, 1 found nothing.
FOUND_OR_NOT: Final = frozenset({0, 1})


def check_exit(
    proc: subprocess.CompletedProcess[str],
    what: str,
    *,
    partial: bool,
    ok: frozenset[int] = FOUND_OR_NOT,
) -> None:
    """Raise when `proc` failed with nothing usable; warn when it failed after output.

    `partial` says whether the caller got any result out of the run; with one,
    the result is kept and the warning says it may be incomplete.
    """
    if proc.returncode in ok:
        return
    said = proc.stderr.strip()
    if not partial:
        raise RuntimeError(f"{what} failed (exit {proc.returncode}): {said}")
    log.warning("%s exited %d, so the result may be incomplete: %s", what, proc.returncode, said)
