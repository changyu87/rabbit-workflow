#!/usr/bin/env python3
"""test-issues-only-mode.py — E2E for the no-touch / issues-only mode
(issue #1213).

Drives scripts/preflight-issues-target.py as a subprocess. The script owns the
script-tier PREFLIGHT gate that runs FIRST in the additive no-touch /
issues-only mode: it resolves and validates the target repo issues are filed
into and emits a machine-first `proceed` / `ask-user` / `abort` decision the
SKILL gates on BEFORE any scanning. The reachability probe is stubbed via the
RABBIT_PREFLIGHT_FAKE_REACHABLE env var (a comma-separated allowlist of
reachable slugs), so the decision is testable WITHOUT live `gh` network calls.

  p0: script exists and is executable.
  p1: a specified `--repo` slug that validates -> action: proceed, slug in
      resolved.
  p2: an invalid specified `--repo` slug -> action: abort naming the bad slug.
  p3: a project dir whose origin resolves to a reachable slug -> action:
      proceed with the slug in resolved.
  p4: a project dir with no resolvable origin -> action: ask-user.
  p5: a resolved-but-unreachable slug -> action: abort.
  p6: bad invocation (no subcommand) exits 2.

  k0: SKILL.md documents the --issues-only / --no-touch flag in **Inputs**.
  k1: SKILL.md documents the zero-working-tree-changes guarantee.
  k2: SKILL.md documents the preflight-first gate invoking
      preflight-issues-target.py.
  k3: SKILL.md documents the abort path (exit cleanly, no scan/edit/file).

Non-interactive. Exits non-zero on failure.

Version: 0.1.0
Owner: rabbit-workflow team
Deprecation criterion: when rabbit-housekeep is retired.
"""
import json
import os
import re
import subprocess
import sys
import tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
FEATURE_DIR = os.path.normpath(os.path.join(TEST_DIR, ".."))
SCRIPT = os.path.join(FEATURE_DIR, "scripts", "preflight-issues-target.py")
SKILL_MD = os.path.join(
    FEATURE_DIR, "skills", "rabbit-housekeep", "SKILL.md"
)

PASS = 0
FAIL = 0


def ok(name, msg):
    global PASS
    print(f"  PASS {name}: {msg}")
    PASS += 1


def fail(name, msg):
    global FAIL
    print(f"  FAIL {name}: {msg}", file=sys.stderr)
    FAIL += 1


def resolve(args, reachable=None):
    """Run `preflight-issues-target.py resolve <args>`.

    `reachable` (list of slugs) is injected via RABBIT_PREFLIGHT_FAKE_REACHABLE
    so the reachability probe never hits the network. Passing an empty list
    means NOTHING is reachable (the env var is present but blank).
    """
    env = dict(os.environ)
    if reachable is not None:
        env["RABBIT_PREFLIGHT_FAKE_REACHABLE"] = ",".join(reachable)
    return subprocess.run(
        ["python3", SCRIPT, "resolve", *args],
        capture_output=True, text=True, env=env,
    )


def make_git_project(base, remote_url=None):
    """git init a project dir; optionally add an origin remote."""
    subprocess.run(["git", "init", "-q", base], check=True)
    if remote_url is not None:
        subprocess.run(
            ["git", "-C", base, "remote", "add", "origin", remote_url],
            check=True,
        )


# p0
if not (os.path.isfile(SCRIPT) and os.access(SCRIPT, os.X_OK)):
    fail("p0", f"missing or non-executable: {SCRIPT}")
    print(f"Results: {PASS} passed, {FAIL} failed")
    sys.exit(1)
ok("p0", "preflight-issues-target.py exists and is executable")

# p1: specified --repo slug that validates -> proceed
r = resolve(["--repo", "acme/widgets"], reachable=["acme/widgets"])
out = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else {}
if r.returncode == 0 and out.get("action") == "proceed" and \
        "acme/widgets" in out.get("resolved", []):
    ok("p1", "specified reachable --repo -> proceed with slug in resolved")
else:
    fail("p1", f"expected proceed; rc={r.returncode} out={r.stdout} err={r.stderr}")

# p2: invalid specified slug -> abort naming the bad slug
r = resolve(["--repo", "acme/missing"], reachable=[])
out = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else {}
if r.returncode == 0 and out.get("action") == "abort" and \
        "acme/missing" in (out.get("reason") or ""):
    ok("p2", "invalid specified --repo -> abort naming the bad slug")
else:
    fail("p2", f"expected abort naming slug; rc={r.returncode} out={r.stdout}")

# p3: project origin resolves to a reachable slug -> proceed
with tempfile.TemporaryDirectory() as tmp:
    proj = os.path.join(tmp, "proj")
    os.makedirs(proj)
    make_git_project(proj, "https://github.com/acme/widgets.git")
    r = resolve(["--project-dir", proj], reachable=["acme/widgets"])
    out = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else {}
    if r.returncode == 0 and out.get("action") == "proceed" and \
            "acme/widgets" in out.get("resolved", []):
        ok("p3", "default-resolved reachable origin -> proceed with slug")
    else:
        fail("p3", f"expected proceed; rc={r.returncode} out={r.stdout} err={r.stderr}")

# p4: project dir with no resolvable origin -> ask-user
with tempfile.TemporaryDirectory() as tmp:
    proj = os.path.join(tmp, "proj")
    os.makedirs(proj)
    make_git_project(proj, remote_url=None)  # no origin
    r = resolve(["--project-dir", proj], reachable=[])
    out = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else {}
    if r.returncode == 0 and out.get("action") == "ask-user":
        ok("p4", "no resolvable origin -> ask-user")
    else:
        fail("p4", f"expected ask-user; rc={r.returncode} out={r.stdout} err={r.stderr}")

# p5: resolved-but-unreachable slug -> abort
with tempfile.TemporaryDirectory() as tmp:
    proj = os.path.join(tmp, "proj")
    os.makedirs(proj)
    make_git_project(proj, "https://github.com/acme/widgets.git")
    r = resolve(["--project-dir", proj], reachable=[])  # nothing reachable
    out = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else {}
    if r.returncode == 0 and out.get("action") == "abort":
        ok("p5", "resolved-but-unreachable slug -> abort")
    else:
        fail("p5", f"expected abort; rc={r.returncode} out={r.stdout} err={r.stderr}")

# p6: bad invocation exits 2
r = subprocess.run(
    ["python3", SCRIPT], capture_output=True, text=True,
)
if r.returncode == 2:
    ok("p6", "bad invocation (no subcommand) exits 2")
else:
    fail("p6", f"expected exit 2; rc={r.returncode}")

# SKILL.md documentation assertions
if not os.path.isfile(SKILL_MD):
    fail("k0", f"missing: {SKILL_MD}")
else:
    with open(SKILL_MD, encoding="utf-8") as f:
        skill_text = f.read()

    # k0: --issues-only / --no-touch flag documented in Inputs
    inputs_m = re.search(
        r"(?ms)^##\s+Inputs\b(.*?)(?=^\#\#\s)", skill_text
    )
    inputs_body = inputs_m.group(1) if inputs_m else ""
    if "--issues-only" in inputs_body and "--no-touch" in inputs_body:
        ok("k0", "SKILL.md Inputs documents --issues-only / --no-touch flag")
    else:
        fail("k0", "SKILL.md Inputs section must document the --issues-only / "
                   "--no-touch flag")

    # k1: zero-working-tree-changes guarantee
    zero_changes = re.search(
        r"(?:zero|no)\b[^.\n]{0,60}(?:working[- ]tree|edits?|working[- ]tree "
        r"changes?)",
        skill_text, re.IGNORECASE,
    )
    if zero_changes:
        ok("k1", "SKILL.md documents the zero-working-tree-changes guarantee")
    else:
        fail("k1", "SKILL.md must document that the no-touch mode makes ZERO "
                   "working-tree changes")

    # k2: preflight-first gate invoking preflight-issues-target.py
    invokes_preflight = "preflight-issues-target.py" in skill_text
    first_step = re.search(
        r"(?:FIRST|first)\b[^.\n]{0,80}(?:preflight|before any scan)",
        skill_text, re.IGNORECASE,
    )
    if invokes_preflight and first_step:
        ok("k2", "SKILL.md documents preflight-first gate invoking "
                 "preflight-issues-target.py")
    else:
        fail("k2", "SKILL.md must document the preflight as the FIRST step "
                   "invoking preflight-issues-target.py "
                   f"(invokes={invokes_preflight}, first={bool(first_step)})")

    # k3: abort path — exit cleanly, no scan/edit/file
    abort_path = re.search(
        r"(?:abort)\b[^.\n]{0,120}(?:no\s+scan|without\s+scan|no\s+edit|"
        r"file\s+nothing|filing\s+nothing|without\s+.*filing)",
        skill_text, re.IGNORECASE | re.DOTALL,
    )
    if abort_path:
        ok("k3", "SKILL.md documents the abort path (no scan/edit/file)")
    else:
        fail("k3", "SKILL.md must document the abort path exits cleanly with "
                   "no scan, no edit, no filing")

print()
print(f"Results: {PASS} passed, {FAIL} failed")
sys.exit(0 if FAIL == 0 else 1)
