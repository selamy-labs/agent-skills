"""Classify SKILL.md changes and verify commit/PR semver bump levels.

Skill semantic versioning rules:
- major: skill removed or renamed, or script inputs/CLI changed incompatibly
- minor: new skill, new ability, or changed frontmatter ``description:``
  (changing a description changes when agents trigger and use the skill)
- patch: wording fixes in the skill body, bug fixes, or quote-only YAML
  escaping changes that leave the parsed ``description`` text unchanged
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import yaml

from tools.naming import SKILL_RE

HEADER_RE = re.compile(r"^(?P<type>[a-z]+)(?:\([^)]+\))?(?P<breaking>!)?:")
BUMP_RANK: dict[str | None, int] = {
    None: 0,
    "patch": 1,
    "minor": 2,
    "major": 3,
}


@dataclass(frozen=True)
class SkillChangeSummary:
    removed: tuple[str, ...]
    added: tuple[str, ...]
    description_changed: tuple[str, ...]
    wording_only: tuple[str, ...]

    @property
    def required_bump(self) -> str | None:
        if self.removed:
            return "major"
        if self.added or self.description_changed:
            return "minor"
        if self.wording_only:
            return "patch"
        return None


def _strip_matching_outer_quotes(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        return s[1:-1]
    return s


def _fallback_extract_description(frontmatter: str) -> str:
    for line in frontmatter.splitlines():
        if ":" not in line or line.startswith(" "):
            continue
        key, value = line.split(":", 1)
        if key.strip() == "description":
            return " ".join(_strip_matching_outer_quotes(value).split())
    return ""


def extract_skill_description(text: str) -> str:
    """Return normalized frontmatter description text, tolerating legacy unquoted base tags."""
    match = SKILL_RE.match(text)
    if not match:
        return ""
    frontmatter = match.group("frontmatter")
    try:
        parsed = yaml.safe_load(frontmatter)
    except yaml.YAMLError:
        return _fallback_extract_description(frontmatter)
    if isinstance(parsed, dict) and isinstance(parsed.get("description"), str):
        return " ".join(parsed["description"].split())
    return _fallback_extract_description(frontmatter)


def classify_skill_changes(
    base_skills: dict[str, str],
    head_skills: dict[str, str],
) -> SkillChangeSummary:
    """Distinguish removals, additions, description changes, and body/wording-only edits."""
    base_names = set(base_skills)
    head_names = set(head_skills)
    removed = tuple(sorted(base_names - head_names))
    added = tuple(sorted(head_names - base_names))
    description_changed: list[str] = []
    wording_only: list[str] = []

    for name in sorted(base_names & head_names):
        before = base_skills[name]
        after = head_skills[name]
        if before == after:
            continue
        if extract_skill_description(before) != extract_skill_description(after):
            description_changed.append(name)
        else:
            wording_only.append(name)

    return SkillChangeSummary(
        removed=removed,
        added=added,
        description_changed=tuple(description_changed),
        wording_only=tuple(wording_only),
    )


def commit_bump(subject: str, body: str = "") -> str | None:
    """Determine the semantic version bump implied by one conventional commit."""
    header = HEADER_RE.match(subject.strip())
    if "BREAKING CHANGE" in body or (header is not None and bool(header.group("breaking"))):
        return "major"
    commit_type = header.group("type") if header else ""
    if commit_type == "feat":
        return "minor"
    if commit_type in {"fix", "perf", "refactor"}:
        return "patch"
    return None


def max_bump_for_commits(commits: Iterable[tuple[str, str]]) -> str | None:
    """Return the highest semantic version bump across an iterable of (subject, body) pairs."""
    highest: str | None = None
    for subject, body in commits:
        bump = commit_bump(subject, body)
        if BUMP_RANK[bump] > BUMP_RANK[highest]:
            highest = bump
    return highest


def validate_skill_semver_bump(summary: SkillChangeSummary, actual_bump: str | None) -> list[str]:
    """Validate that actual_bump satisfies the minimum bump required by SKILL.md changes."""
    errors: list[str] = []
    actual_rank = BUMP_RANK[actual_bump]
    if summary.removed and actual_rank < BUMP_RANK["major"]:
        errors.append(
            "Skill removal or rename requires a major release (`!` or `BREAKING CHANGE`): " + ", ".join(summary.removed)
        )
    if summary.description_changed and actual_rank < BUMP_RANK["minor"]:
        errors.append(
            "Changed skill frontmatter `description:` alters when agents trigger the skill and requires "
            "at least a minor release (`feat:` or breaking), not a wording/patch commit: "
            + ", ".join(summary.description_changed)
        )
    if summary.added and actual_rank < BUMP_RANK["minor"]:
        errors.append(
            "Adding a new skill requires at least a minor release (`feat:` or breaking): " + ", ".join(summary.added)
        )
    return errors


def _run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)


def classify_git_skill_changes(repo_root: Path, base_ref: str, head_ref: str = "HEAD") -> SkillChangeSummary:
    """Classify SKILL.md changes between base_ref and head_ref using git diff without rename collapsing."""
    diff = _run_git(["diff", "--no-renames", "--name-only", base_ref, head_ref, "--", "skills"], cwd=repo_root)
    if diff.returncode != 0:
        raise RuntimeError(diff.stderr.strip() or diff.stdout.strip() or f"git diff failed for {base_ref}..{head_ref}")

    base_skills: dict[str, str] = {}
    head_skills: dict[str, str] = {}
    for relpath in diff.stdout.splitlines():
        parts = Path(relpath).parts
        if len(parts) != 3 or parts[0] != "skills" or parts[2] != "SKILL.md":
            continue
        name = parts[1]
        b_blob = _run_git(["show", f"{base_ref}:{relpath}"], cwd=repo_root)
        if b_blob.returncode == 0:
            base_skills[name] = b_blob.stdout
        h_blob = _run_git(["show", f"{head_ref}:{relpath}"], cwd=repo_root)
        if h_blob.returncode == 0:
            head_skills[name] = h_blob.stdout
    return classify_skill_changes(base_skills, head_skills)
