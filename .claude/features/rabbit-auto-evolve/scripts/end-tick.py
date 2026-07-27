#!/usr/bin/env python3
"""end-tick.py — delete the .rabbit-auto-evolve-running marker.

Usage:
  end-tick.py

Per rabbit-auto-evolve spec.md Inv 20 (added in v0.7.2 for issue #373),
EVERY tick exit path MUST invoke `end-tick.py` as its last action:

  - Normal completion (12-phase walk done, `ScheduleWakeup` called).
  - Phase 0 halt (`.rabbit-auto-evolve-stop-requested` observed).
  - Safety-violation abort (`.rabbit-auto-evolve-aborted` written).
  - Error abort (unexpected exception in any phase).

`end-tick.py` deletes `<repo_root>/.rabbit-auto-evolve-running` (mirror of
the shared phase-walk's write, Inv 42). Idempotent: missing marker is a clean
no-op (exit 0). Without this, the running marker leaks across sessions and the
user has to `rm -f` it manually — which scope-guard correctly denies.

Owner-scoped teardown (#1222). By DEFAULT the delete is OWNER-AWARE so a
heartbeat tick that fires while a prior tick's dispatch is still in flight
(croncreate session-reuse) can never clobber the in-flight tick's guard. The
running marker records the DURABLE owner PID the writer stamps
(`pid=<n> ts=<iso> session`, resolved by `start-loop.py._durable_owner_pid`).
This script resolves the current owner the SAME way — importing that helper so
writer and reaper agree — and:

  - deletes the marker when its recorded `pid=<n>` matches the current owner
    (own marker);
  - LEAVES a FOREIGN marker intact when its recorded PID does not match the
    current owner (a different live tick's guard is preserved);
  - deletes a PID-less / malformed marker (unknown-self safety — never leak);
  - is a clean no-op when the marker is absent.

`--force` opts into UNCONDITIONAL teardown (deletes any present marker
regardless of owner), used by the `off` full teardown which reverses the loop
entirely.

Per spec.md Inv 17 the marker write/delete is wrapped in a script so
scope-guard does not see the literal `.rabbit-auto-evolve-*` path in the
Bash command string.

`<repo_root>` defaults to `os.getcwd()`; overridable via the
`RABBIT_AUTO_EVOLVE_REPO_ROOT` env var for tests.

Exit 0 on success (including the marker-absent and foreign-marker-preserved
cases); non-zero on unexpected delete error.

Version: 1.1.0
Owner: rabbit-workflow team (rabbit-auto-evolve)
Deprecation criterion: when Claude Code or rabbit gains a native always-on
autonomous-agent mode that supersedes this skill.
"""

import argparse
import importlib.util
import os
import sys

MARKER = ".rabbit-auto-evolve-running"


def _repo_root() -> str:
    return os.environ.get("RABBIT_AUTO_EVOLVE_REPO_ROOT") or os.getcwd()


def _current_owner_pid():
    """Resolve the current durable owner PID the SAME way the marker WRITER
    records it, by importing `_durable_owner_pid` from the sibling
    start-loop.py (hyphenated filename → importlib by file location). Returns
    the owner PID or None when none can be determined."""
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location(
        "start_loop", os.path.join(here, "start-loop.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._durable_owner_pid()


def _marker_pid(content: str):
    """Parse the recorded `pid=<n>` token from the marker content, or None
    when no valid PID token is present (PID-less / malformed marker)."""
    for token in content.split():
        if token.startswith("pid="):
            try:
                return int(token[len("pid="):])
            except ValueError:
                return None
    return None


def _should_delete(content: str) -> bool:
    """Owner-aware delete decision for a PRESENT marker (force is handled by
    the caller). Delete when the marker is own or unknown-self (PID-less /
    malformed); leave a foreign marker intact."""
    recorded = _marker_pid(content)
    if recorded is None:
        # PID-less / malformed marker → unknown-self, delete (never leak).
        return True
    return recorded == _current_owner_pid()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Delete the .rabbit-auto-evolve-running marker "
                    "(owner-aware by default; --force for unconditional teardown)."
    )
    parser.add_argument(
        "--force", action="store_true",
        help="delete the marker unconditionally regardless of recorded owner "
             "(used by the `off` full teardown).",
    )
    args = parser.parse_args()
    path = os.path.join(_repo_root(), MARKER)
    try:
        if not os.path.exists(path):
            return
        if not args.force:
            with open(path) as f:
                content = f.read()
            if not _should_delete(content):
                # Foreign live marker — leave it intact, exit 0.
                return
        os.remove(path)
    except OSError as e:
        sys.stderr.write(f"end-tick: delete failed: {e}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
