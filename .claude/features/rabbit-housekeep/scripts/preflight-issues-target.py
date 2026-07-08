#!/usr/bin/env python3
"""preflight-issues-target.py — target-repo preflight gate for the no-touch /
issues-only mode (issue #1213).

The additive no-touch / issues-only mode (`--issues-only` / `--no-touch`) runs
the same verify-or-flag analysis as the default edit-in-place mode but edits
NOTHING: every actionable finding is filed as a GitHub issue in a resolved
target repo. Before ANY scanning, this script resolves and validates that
target repo and emits the machine-first decision the SKILL gates on.

The resolution is a computed, mode-aware branch, so it is script-tier
(spec-rules §4). It reuses `resolve-project-remote.py` (a sibling script) to
turn the consuming project's `origin` remote into an `owner/repo` slug rather
than reinventing that logic. Resolution ORDER:

  1. Specified repo — if one or more `--repo <slug>` are given, validate each
     is reachable/fileable; `proceed` (all valid) or `abort` (any invalid,
     reason naming the bad slug).
  2. Default — else resolve the consuming project's `origin` remote via
     resolve-project-remote.py. A reachable resolved slug yields `proceed`
     (the caller sets RABBIT_ISSUE_REPO to it); an unresolvable origin (not a
     git repo, no origin, unrecognized URL) yields `ask-user`; a
     resolved-but-unreachable/unfileable slug yields `abort`.

Subcommand:

  resolve [--repo <slug> ...] [--project-dir <path>]
    Print a JSON decision object on stdout:
      {
        "resolved": ["owner/repo", ...],
        "action": "proceed" | "ask-user" | "abort",
        "reason": "<message>"
      }
    On `proceed` the `resolved` slug(s) are what the caller sets
    RABBIT_ISSUE_REPO to before filing.

Reachability probe: `_repo_reachable(slug)` shells
`gh repo view <slug> --json nameWithOwner`. It is INJECTABLE for tests via the
RABBIT_PREFLIGHT_FAKE_REACHABLE env var: when that var is present its value is
a comma-separated allowlist of reachable slugs (a blank value means nothing is
reachable), and no network call is made.

Exit:
  0 success (decision printed)
  2 invocation error (no subcommand, bad args)

Version: 0.1.0
Owner: rabbit-workflow team
Deprecation criterion: when housekeeping (and its issues-only audit mode) is
    provided natively by the rabbit CLI as a first-class measured-reduction
    subcommand.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
RESOLVE_REMOTE = os.path.join(SCRIPT_DIR, "resolve-project-remote.py")


def _repo_reachable(slug: str) -> bool:
    """True if the gh repo <slug> is reachable/fileable.

    Injectable for tests: when RABBIT_PREFLIGHT_FAKE_REACHABLE is present, its
    value is a comma-separated allowlist of reachable slugs and no network call
    is made (a blank value means nothing is reachable).
    """
    fake = os.environ.get("RABBIT_PREFLIGHT_FAKE_REACHABLE")
    if fake is not None:
        allow = {s.strip() for s in fake.split(",") if s.strip()}
        return slug in allow
    proc = subprocess.run(
        ["gh", "repo", "view", slug, "--json", "nameWithOwner"],
        capture_output=True, text=True,
    )
    return proc.returncode == 0


def _resolve_default(project_dir: str) -> str | None:
    """Resolve the project's origin remote to an owner/repo slug, or None.

    Reuses resolve-project-remote.py (exits 0 + prints slug on success, 1 on an
    unresolvable origin — not a git repo, no origin, unrecognized URL)."""
    proc = subprocess.run(
        ["python3", RESOLVE_REMOTE, "--root", project_dir],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        return None
    slug = proc.stdout.strip()
    return slug or None


def _resolve(repos: list[str], project_dir: str) -> dict:
    """Return the preflight decision dict."""
    if repos:
        bad = [s for s in repos if not _repo_reachable(s)]
        if bad:
            return {
                "resolved": [],
                "action": "abort",
                "reason": f"specified target repo not reachable/fileable: "
                          f"{bad[0]}",
            }
        return {
            "resolved": list(repos),
            "action": "proceed",
            "reason": "all specified target repos are reachable/fileable",
        }

    slug = _resolve_default(project_dir)
    if slug is None:
        return {
            "resolved": [],
            "action": "ask-user",
            "reason": f"could not resolve an origin remote for {project_dir!r} "
                      "(not a git repo, no origin, or unrecognized URL); ask "
                      "the user to specify a target repo",
        }
    if not _repo_reachable(slug):
        return {
            "resolved": [slug],
            "action": "abort",
            "reason": f"resolved target repo not reachable/fileable: {slug}",
        }
    return {
        "resolved": [slug],
        "action": "proceed",
        "reason": f"resolved default target repo from origin: {slug}",
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="preflight-issues-target.py")
    sub = parser.add_subparsers(dest="cmd")
    p_resolve = sub.add_parser("resolve")
    p_resolve.add_argument("--repo", action="append", default=[])
    p_resolve.add_argument("--project-dir", default=os.getcwd())
    args = parser.parse_args(argv)

    if args.cmd != "resolve":
        parser.error("a subcommand is required (resolve)")

    print(json.dumps(_resolve(args.repo, args.project_dir), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
