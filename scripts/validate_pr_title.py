#!/usr/bin/env python3
"""Validate squash-merge PR titles and ensure bump matches SKILL.md changes."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
try:
    from tools.skill_semver import classify_git_skill_changes, commit_bump, validate_skill_semver_bump
except ModuleNotFoundError:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.skill_semver import classify_git_skill_changes, commit_bump, validate_skill_semver_bump

TITLE_RE = re.compile(r"^(?P<type>[a-z]+)(?:\([^)]+\))?(?P<breaking>!)?: .+")
ALLOWED_TYPES = {
    "build",
    "chore",
    "ci",
    "docs",
    "feat",
    "fix",
    "perf",
    "refactor",
    "style",
    "test",
}


def validate(title: str, body: str = "") -> list[str]:
    errors: list[str] = []
    match = TITLE_RE.match(title.strip())
    if not match:
        errors.append("PR title must be a lowercase conventional commit, e.g. 'fix: correct release plan'")
    elif match.group("type") not in ALLOWED_TYPES:
        errors.append(f"unsupported conventional commit type: {match.group('type')}")

    if re.search(r"(?im)^breaking change:", body):
        errors.append("breaking-change footer must be uppercase 'BREAKING CHANGE:'")
    return errors


def _try_resolve_candidate(repo_root: Path, candidate: str, head_ref: str) -> str | None:
    mb = subprocess.run(
        ["git", "merge-base", candidate, head_ref],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if mb.returncode == 0 and mb.stdout.strip():
        return mb.stdout.strip()
    rev = subprocess.run(
        ["git", "rev-parse", "--verify", f"{candidate}^{{commit}}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return rev.stdout.strip() if rev.returncode == 0 and rev.stdout.strip() else None


def _resolve_base_commit(repo_root: Path, base_ref: str | None, head_ref: str) -> str | None:
    if base_ref:
        candidates = [base_ref]
    else:
        gh_base = os.environ.get("GITHUB_BASE_REF", "").strip()
        candidates = [f"origin/{gh_base}", gh_base, "HEAD^1"] if gh_base else []

    for candidate in candidates:
        resolved = _try_resolve_candidate(repo_root, candidate, head_ref)
        if resolved:
            return resolved
    return None


def validate_with_diff(
    title: str,
    body: str = "",
    *,
    repo_root: Path = ROOT,
    base_ref: str | None = None,
    head_ref: str = "HEAD",
) -> list[str]:
    """Validate PR title syntax and check bump level against SKILL.md changes when base is available."""
    errors = validate(title, body)
    if errors:
        return errors

    resolved_base = _resolve_base_commit(repo_root, base_ref, head_ref)
    if resolved_base is None:
        gh_base = os.environ.get("GITHUB_BASE_REF", "").strip()
        if base_ref is not None:
            return [f"unable to resolve --base-ref {base_ref!r}"]
        if gh_base:
            return [
                f"unable to resolve PR base branch {gh_base!r} for SKILL.md semver check "
                "(ensure workflow checks out with fetch-depth: 0)"
            ]
        return []

    summary = classify_git_skill_changes(repo_root, resolved_base, head_ref)
    actual_bump = commit_bump(title, body)
    return validate_skill_semver_bump(summary, actual_bump)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--title", required=True)
    parser.add_argument("--body", default="")
    parser.add_argument("--base-ref", default=None)
    parser.add_argument("--head-ref", default="HEAD")
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    args = parser.parse_args(argv)

    errors = validate_with_diff(
        args.title,
        args.body,
        repo_root=args.repo_root,
        base_ref=args.base_ref,
        head_ref=args.head_ref,
    )
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
