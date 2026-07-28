#!/usr/bin/env python3
"""Inv 65 (issue #1224): feature-touch enforces spec authoring via
rabbit-spec-update.

In a rabbit-feature-touch, spec authoring is INTENDED to be main-session-inline
via the rabbit-spec-update Skill (Step 3), which edits the spec AND writes a
fresh `.rabbit/impl-suggestion-<feature>.json`. Nothing structurally prevents
the orchestrator from RAW-editing a feature's `docs/spec.md` directly: the
scope-guard spec-artifact carve-out cannot see the caller. Observed in
practice: an orchestrator invoked rabbit-spec-update once (first feature) then
hand-edited spec.md for the remaining features of a multi-feature wave, so
those features reached TDD dispatch with a STALE or ABSENT impl-suggestion —
the design step and the machine-first handoff silently skipped.

Two halves close the gap:

  * ENFORCING (deterministic, spec-rules §1 = locatable failure): the companion
    `feature-touch.py verify-impl-suggestion <feature>` subcommand asserts, for
    a single scoped feature, that `.rabbit/impl-suggestion-<feature>.json`
    exists AND is not older than the feature's resolved spec (a raw edit makes
    the spec newer than any stale/absent impl-suggestion). It fails loudly and
    locatably (naming the feature and both paths) so the dispatcher can run it
    per feature before Step-5 dispatch.

  * PROCEDURAL: the rabbit-feature-touch SKILL.md carries a Red-Flags entry
    warning that the main session must invoke Skill(rabbit-spec-update) once
    PER feature and must never hand-edit a feature docs/spec.md by replaying the
    loaded procedure for subsequent features in a multi-feature wave. Step 5
    invokes the `verify-impl-suggestion` precondition per feature before
    dispatch.

E2E checks (real subprocess invocations of the companion + real SKILL.md text):

  * fresh impl-suggestion newer than the spec -> exit 0.
  * absent impl-suggestion -> exit 1, error names the feature + expected path.
  * stale impl-suggestion (spec newer than impl) -> exit 1, raw-edit detected.
  * per-feature: in a two-feature wave the fresh feature passes while the
    stale/absent feature fails (coverage is per-feature, not just the first).
  * no-arg / bad invocation -> exit 2 with usage.
  * SKILL.md Step 5 (source + deployed) invokes verify-impl-suggestion.
  * SKILL.md Red Flags (source + deployed) carry the raw-spec-edit procedural
    entry (invoke the Skill once PER feature; never hand-edit spec.md).

Version: 0.1.0
Owner: rabbit-workflow team
Deprecation criterion: when feature-touch orchestration is natively handled
by the rabbit CLI or by Claude Code's native workflow mechanism.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
SKILL_DIR = REPO_ROOT / ".claude/features/rabbit-feature/skills/rabbit-feature-touch"
COMPANION = SKILL_DIR / "scripts/feature-touch.py"
SOURCE_SKILL = SKILL_DIR / "SKILL.md"
DEPLOYED_SKILL = REPO_ROOT / ".claude/skills/rabbit-feature-touch/SKILL.md"


def _run(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(COMPANION), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )


def _init_repo(root: Path) -> None:
    """Anchor the companion's repo-root walk (it looks for a `.git` entry) at
    `root` so `.rabbit/impl-suggestion-*.json` resolves under the temp tree."""
    if not (root / ".git").exists():
        subprocess.run(["git", "init", "-q", str(root)], check=True)


def _make_feature(root: Path, name: str) -> Path:
    """Create a standalone feature dir with a flat docs/spec.md. Returns the
    spec path."""
    _init_repo(root)
    docs = root / ".claude/features" / name / "docs"
    docs.mkdir(parents=True)
    spec = docs / "spec.md"
    spec.write_text(f"# {name} spec\n", encoding="utf-8")
    return spec


def _write_impl(root: Path, name: str) -> Path:
    impl_dir = root / ".rabbit"
    impl_dir.mkdir(parents=True, exist_ok=True)
    impl = impl_dir / f"impl-suggestion-{name}.json"
    impl.write_text("{}\n", encoding="utf-8")
    return impl


def _set_older(target: Path, reference: Path, delta: int = 10) -> None:
    """Make `target` mtime `delta` seconds OLDER than `reference`."""
    ref = reference.stat().st_mtime
    os.utime(target, (ref - delta, ref - delta))


def _set_newer(target: Path, reference: Path, delta: int = 10) -> None:
    """Make `target` mtime `delta` seconds NEWER than `reference`."""
    ref = reference.stat().st_mtime
    os.utime(target, (ref + delta, ref + delta))


# ---------------------------------------------------------------------------
# ENFORCING half — the verify-impl-suggestion subcommand.
# ---------------------------------------------------------------------------
def test_fresh_impl_newer_than_spec_passes() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        spec = _make_feature(root, "demo")
        impl = _write_impl(root, "demo")
        _set_newer(impl, spec)
        r = _run(root, "verify-impl-suggestion", "demo")
        assert r.returncode == 0, (
            f"fresh impl (newer than spec) must pass; rc={r.returncode} "
            f"stderr={r.stderr}"
        )


def test_absent_impl_fails_loudly_and_locatably() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        _make_feature(root, "demo")  # spec exists, no impl-suggestion written
        r = _run(root, "verify-impl-suggestion", "demo")
        assert r.returncode != 0, "absent impl-suggestion must fail"
        blob = r.stderr + r.stdout
        assert "demo" in blob, f"error must name the feature; got {blob!r}"
        assert "impl-suggestion-demo.json" in blob, (
            f"error must name the expected impl-suggestion path; got {blob!r}"
        )


def test_stale_impl_fails_raw_edit_detected() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        spec = _make_feature(root, "demo")
        impl = _write_impl(root, "demo")
        # Raw edit: spec modified AFTER the (stale) impl-suggestion was written.
        _set_older(impl, spec)
        r = _run(root, "verify-impl-suggestion", "demo")
        assert r.returncode != 0, (
            "a spec newer than its impl-suggestion (raw edit) must fail"
        )
        blob = r.stderr + r.stdout
        assert "spec.md" in blob, (
            f"error must name the spec path; got {blob!r}"
        )
        assert "impl-suggestion-demo.json" in blob, (
            f"error must name the impl-suggestion path; got {blob!r}"
        )


def test_per_feature_coverage_in_multi_feature_wave() -> None:
    """A two-feature wave: the fresh feature passes while the raw-edited
    feature fails — coverage is per-feature, not just the first."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        # Feature A: legit flow (impl fresh).
        spec_a = _make_feature(root, "alpha")
        impl_a = _write_impl(root, "alpha")
        _set_newer(impl_a, spec_a)
        # Feature B: raw edit (impl absent).
        _make_feature(root, "bravo")

        ra = _run(root, "verify-impl-suggestion", "alpha")
        rb = _run(root, "verify-impl-suggestion", "bravo")
        assert ra.returncode == 0, (
            f"legit feature must pass; stderr={ra.stderr}"
        )
        assert rb.returncode != 0, (
            "raw-edited later-wave feature must fail its own check"
        )


def test_no_arg_usage_exit_2() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        r = _run(root, "verify-impl-suggestion")
        assert r.returncode == 2, (
            f"missing feature arg must exit 2; rc={r.returncode}"
        )


def test_top_level_usage_lists_verify_subcommand() -> None:
    """The companion's no-arg usage advertises the new subcommand."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        r = _run(root)
        assert r.returncode == 2, f"no-arg must exit 2; rc={r.returncode}"
        assert "verify-impl-suggestion" in (r.stderr + r.stdout), (
            "top-level usage must list verify-impl-suggestion"
        )


# ---------------------------------------------------------------------------
# PROCEDURAL half — SKILL.md Step 5 invocation + Red Flags entry.
# ---------------------------------------------------------------------------
def _step5(text: str) -> str:
    m = re.search(
        r"^###\s+Step\s+5\s+[-—]\s+.+?\s*$(.*?)(?=^###\s|^##\s|\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert m, "SKILL.md is missing a 'Step 5' section"
    return m.group(1)


def _red_flags(text: str) -> str:
    m = re.search(
        r"^##\s+Red Flags.*?$(.*?)(?=^##\s|\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert m, "SKILL.md is missing a 'Red Flags' section"
    return m.group(1)


def test_skill_step5_invokes_verify_impl_suggestion() -> None:
    for path, label in ((SOURCE_SKILL, "source"), (DEPLOYED_SKILL, "deployed")):
        assert path.exists(), f"missing SKILL.md: {path}"
        body = _step5(path.read_text(encoding="utf-8"))
        assert "verify-impl-suggestion" in body, (
            f"Step 5 ({label}) must invoke the verify-impl-suggestion "
            "precondition per feature before dispatch (Inv 65)"
        )


def test_skill_red_flags_forbid_raw_spec_edit() -> None:
    for path, label in ((SOURCE_SKILL, "source"), (DEPLOYED_SKILL, "deployed")):
        assert path.exists(), f"missing SKILL.md: {path}"
        rf = _red_flags(path.read_text(encoding="utf-8"))
        low = rf.lower()
        assert "rabbit-spec-update" in low, (
            f"Red Flags ({label}) must name rabbit-spec-update as the sanctioned "
            "spec-authoring path"
        )
        assert "per feature" in low, (
            f"Red Flags ({label}) must instruct invoking the Skill once PER "
            "feature in a multi-feature wave"
        )
        assert "spec.md" in low, (
            f"Red Flags ({label}) must name the spec.md hand-edit that is "
            "forbidden"
        )


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    fail = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except AssertionError as e:
            print(f"FAIL {t.__name__}: {e}", file=sys.stderr)
            fail += 1
        except Exception as e:  # noqa: BLE001
            print(f"ERROR {t.__name__}: {e}", file=sys.stderr)
            fail += 1
    sys.exit(0 if fail == 0 else 1)
