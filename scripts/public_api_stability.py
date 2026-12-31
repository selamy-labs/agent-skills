#!/usr/bin/env python3
"""Guard public skill names and descriptions against under-versioned changes."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
try:
    from tools.skill_semver import (
        BUMP_RANK,
        SkillChangeSummary,
        classify_git_skill_changes,
        max_bump_for_commits,
        validate_skill_semver_bump,
    )
except ModuleNotFoundError:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.skill_semver import (
        BUMP_RANK,
        SkillChangeSummary,
        classify_git_skill_changes,
        max_bump_for_commits,
        validate_skill_semver_bump,
    )

VERSION_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
HEADER_RE = re.compile(r"^[a-z]+(?:\([^)]+\))?!:")


def run_git(args: list[str], *, check: bool = True) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=False,
        text=True,
        capture_output=True,
    )
    if check and result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def parse_version(tag: str) -> tuple[int, int, int] | None:
    match = VERSION_RE.match(tag)
    if not match:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return (major, minor, patch)


def latest_semver_tag() -> str | None:
    tags = run_git(["tag", "--list", "v[0-9]*.[0-9]*.[0-9]*"]).splitlines()
    parsed = [(tag, parse_version(tag)) for tag in tags]
    semver_tags = [(tag, version) for tag, version in parsed if version is not None]
    if not semver_tags:
        return None
    return max(semver_tags, key=lambda item: item[1])[0]


def skill_names_at(ref: str) -> set[str]:
    raw = run_git(["ls-tree", "-r", "--name-only", ref, "skills"], check=False)
    names: set[str] = set()
    for path in raw.splitlines():
        parts = Path(path).parts
        if len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md":
            names.add(parts[1])
    return names


def _commits_since(base: str) -> list[tuple[str, str]]:
    raw = run_git(["log", "--format=%s%x1f%b%x1e", f"{base}..HEAD"])
    commits: list[tuple[str, str]] = []
    for record in raw.split("\x1e"):
        if not record.strip():
            continue
        subject, _, body = record.partition("\x1f")
        commits.append((subject.strip(), body.strip()))
    return commits


def has_breaking_marker(base: str) -> bool:
    for subject, body in _commits_since(base):
        if HEADER_RE.match(subject) or "BREAKING CHANGE" in body:
            return True
    return False


def has_minor_or_major_marker(base: str) -> bool:
    bump = max_bump_for_commits(_commits_since(base))
    return BUMP_RANK[bump] >= BUMP_RANK["minor"]


def changed_skill_descriptions(base: str, head: str = "HEAD") -> list[str]:
    """Return sorted skill names whose parsed frontmatter description changed between base and head."""
    summary = classify_git_skill_changes(ROOT, base, head)
    return list(summary.description_changed)


def effective_bump_since(base: str) -> str | None:
    """Compute the highest bump in base..HEAD using breaking and minor/major helpers."""
    if has_breaking_marker(base):
        return "major"
    if has_minor_or_major_marker(base):
        return "minor"
    return max_bump_for_commits(_commits_since(base))


def main() -> int:
    base = latest_semver_tag()
    if base is None:
        print("public API stability check skipped: no semver tag yet")
        return 0

    before = skill_names_at(base)
    after = skill_names_at("HEAD")
    removed = tuple(sorted(before - after))
    added = tuple(sorted(after - before))
    desc_changed = tuple(changed_skill_descriptions(base))

    summary = SkillChangeSummary(
        removed=removed,
        added=added,
        description_changed=desc_changed,
        wording_only=(),
    )

    if not summary.removed and not summary.description_changed and not summary.added:
        print("public API stability check passed")
        return 0

    actual_bump = effective_bump_since(base)
    errors = validate_skill_semver_bump(summary, actual_bump)
    if not errors:
        print(
            "public API stability check passed "
            f"(removed={list(removed)}, added={list(added)}, description_changed={list(desc_changed)})"
        )
        return 0

    print("Public API stability check failed:", file=sys.stderr)
    for err in errors:
        print(f"- {err}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
