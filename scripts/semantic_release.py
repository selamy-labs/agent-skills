#!/usr/bin/env python3
"""Plan a conventional-commit semantic release for this repository."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# Add repository root to sys.path so tools can be imported
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.release_gate import evaluate_check_runs, verify_exact_commit_gate

__all__ = [
    "Commit",
    "DEFAULT_DOCS_PR_BRANCH",
    "PINNED_INSTALL_DOC_PATHS",
    "evaluate_check_runs",
    "verify_exact_commit_gate",
    "bump_for",
    "next_version",
    "open_docs_update_pr",
    "release_notes",
    "update_pinned_install_doc_text",
    "update_pinned_install_docs",
]

VERSION_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
HEADER_RE = re.compile(r"^(?P<type>[a-z]+)(?:\([^)]+\))?(?P<breaking>!)?:")

INITIAL_VERSION = (0, 1, 0)
PINNED_INSTALL_DOC_PATHS: tuple[str, ...] = ("README.md", "docs/INSTALL.md")
DEFAULT_DOCS_PR_BRANCH = "chore/pin-install-docs"
BOT_GIT_NAME = "github-actions[bot]"
BOT_GIT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"

_COMMON_INSTALL_PIN_PATTERNS: tuple[tuple[re.Pattern[str], bool], ...] = (
    (re.compile(r"(selamy-labs/agent-skills[#@])v(\d+\.\d+\.\d+)"), True),
    (re.compile(r"(https://github\.com/selamy-labs/agent-skills/tree/)v(\d+\.\d+\.\d+)"), True),
    (re.compile(r"(codex plugin marketplace add selamy-labs/agent-skills\s+--ref\s+)v(\d+\.\d+\.\d+)"), True),
    (re.compile(r"(selamy-agent-skills-)(\d+\.\d+\.\d+)(?=[./\s`\"']|$)"), False),
)
_README_PROSE_PIN_PATTERNS: tuple[tuple[re.Pattern[str], bool], ...] = (
    (re.compile(r"(Pin workloads to a release tag \(`)v(\d+\.\d+\.\d+)(`)"), True),
    (re.compile(r"(pins release tag `)v(\d+\.\d+\.\d+)(`)"), True),
    (re.compile(r"(replace `)v(\d+\.\d+\.\d+)(` with another release tag)"), True),
)
_INSTALL_DOC_REF_PATTERNS: tuple[tuple[re.Pattern[str], bool], ...] = (
    (re.compile(r'("ref"\s*:\s*")v(\d+\.\d+\.\d+)(")'), True),
)


@dataclass(frozen=True)
class Commit:
    sha: str
    subject: str
    body: str


def run_git(args: list[str]) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def parse_version(tag: str) -> tuple[int, int, int] | None:
    match = VERSION_RE.match(tag)
    if not match:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return (major, minor, patch)


def latest_semver_tag() -> tuple[str, tuple[int, int, int]] | None:
    tags = run_git(["tag", "--list", "v[0-9]*.[0-9]*.[0-9]*"]).splitlines()
    parsed = [(tag, parse_version(tag)) for tag in tags]
    semver_tags = [(tag, version) for tag, version in parsed if version is not None]
    if not semver_tags:
        return None
    return max(semver_tags, key=lambda item: item[1])


def commits_since(tag: str | None) -> list[Commit]:
    revision = f"{tag}..HEAD" if tag else "HEAD"
    raw = run_git(["log", "--format=%H%x1f%s%x1f%b%x1e", revision])
    commits: list[Commit] = []
    for record in raw.split("\x1e"):
        record = record.strip()
        if not record:
            continue
        sha, subject, body = (record.split("\x1f", 2) + [""])[:3]
        commits.append(Commit(sha=sha, subject=subject, body=body.strip()))
    return commits


def _commit_bump_type(commit: Commit) -> tuple[bool, str | None]:
    header = HEADER_RE.match(commit.subject)
    breaking = "BREAKING CHANGE" in commit.body or (header is not None and bool(header.group("breaking")))
    if breaking:
        return (True, "major")
    commit_type = header.group("type") if header else ""
    if commit_type == "feat":
        return (False, "minor")
    if commit_type in {"fix", "perf", "refactor"}:
        return (False, "patch")
    return (False, None)


def bump_for(commits: list[Commit], has_existing_tag: bool) -> str | None:
    if not commits:
        return None
    if not has_existing_tag:
        return "initial"

    bump = None
    for commit in commits:
        is_major, c_bump = _commit_bump_type(commit)
        if is_major:
            return "major"
        if c_bump == "minor":
            bump = "minor"
        elif c_bump == "patch" and bump != "minor":
            bump = "patch"
    return bump


def next_version(current: tuple[int, int, int] | None, bump: str | None) -> tuple[int, int, int] | None:
    if bump is None:
        return None
    if bump == "initial" or current is None:
        return INITIAL_VERSION

    major, minor, patch = current
    if bump == "major":
        return (major + 1, 0, 0)
    if bump == "minor":
        return (major, minor + 1, 0)
    return (major, minor, patch + 1)


def release_notes(commits: list[Commit]) -> str:
    lines = ["## Changes", ""]
    for commit in commits:
        lines.append(f"- {commit.subject} ({commit.sha[:7]})")
    lines.append("")
    return "\n".join(lines)


def write_github_output(values: dict[str, str]) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not output_path:
        for key, value in values.items():
            print(f"{key}={value}")
        return

    with Path(output_path).open("a", encoding="utf-8") as output:
        for key, value in values.items():
            if "\n" in value:
                delimiter = f"EOF_{key}"
                output.write(f"{key}<<{delimiter}\n{value}\n{delimiter}\n")
            else:
                output.write(f"{key}={value}\n")


def _verify_release_ci(sha: str) -> bool:
    passed, reasons = verify_exact_commit_gate(
        sha,
        token=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"),
        repo=os.environ.get("GITHUB_REPOSITORY"),
    )
    if not passed:
        print(f"Release gate rejected commit {sha}:", file=sys.stderr)
        for reason in reasons:
            print(f"  - {reason}", file=sys.stderr)
        return False
    return True


def _doc_patterns_for(rel_path: str) -> tuple[tuple[re.Pattern[str], bool], ...]:
    if rel_path == "README.md":
        return _COMMON_INSTALL_PIN_PATTERNS + _README_PROSE_PIN_PATTERNS
    if rel_path == "docs/INSTALL.md":
        return _COMMON_INSTALL_PIN_PATTERNS + _INSTALL_DOC_REF_PATTERNS
    return _COMMON_INSTALL_PIN_PATTERNS


def _replace_pin_pattern(text: str, pattern: re.Pattern[str], has_v_prefix: bool, version: str) -> str:
    prefix = "v" if has_v_prefix else ""
    if pattern.groups == 3:
        return pattern.sub(rf"\g<1>{prefix}{version}\g<3>", text)
    return pattern.sub(rf"\g<1>{prefix}{version}", text)


def update_pinned_install_doc_text(rel_path: str, text: str, tag: str) -> str:
    """Rewrite pinned install release references in a doc to ``tag`` without touching unrelated versions."""
    if parse_version(tag) is None:
        raise ValueError(f"Expected semver release tag vX.Y.Z, got {tag!r}")
    version = tag.removeprefix("v")
    updated = text
    for pattern, has_v_prefix in _doc_patterns_for(rel_path):
        updated = _replace_pin_pattern(updated, pattern, has_v_prefix, version)
    return updated


def _extract_pinned_versions_from_text(rel_path: str, text: str) -> set[tuple[int, int, int]]:
    versions: set[tuple[int, int, int]] = set()
    for pattern, _ in _doc_patterns_for(rel_path):
        for match in pattern.finditer(text):
            parsed = parse_version(f"v{match.group(2)}")
            if parsed is not None:
                versions.add(parsed)
    return versions


def _extract_pinned_versions(repo_root: Path) -> set[tuple[int, int, int]]:
    versions: set[tuple[int, int, int]] = set()
    for rel_path in PINNED_INSTALL_DOC_PATHS:
        doc_path = repo_root / rel_path
        if doc_path.is_file():
            versions.update(_extract_pinned_versions_from_text(rel_path, doc_path.read_text(encoding="utf-8")))
    return versions


def update_pinned_install_docs(repo_root: Path, tag: str) -> list[Path]:
    """Update pinned release tags in README.md and docs/INSTALL.md in place."""
    if parse_version(tag) is None:
        raise ValueError(f"Expected semver release tag vX.Y.Z, got {tag!r}")
    changed: list[Path] = []
    for rel_path in PINNED_INSTALL_DOC_PATHS:
        doc_path = repo_root / rel_path
        original = doc_path.read_text(encoding="utf-8")
        updated = update_pinned_install_doc_text(rel_path, original, tag)
        if updated != original:
            doc_path.write_text(updated, encoding="utf-8")
            changed.append(doc_path)
    return changed


def _run_cmd(args: list[str], *, cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=check)


def _upsert_docs_pr(repo_root: Path, *, tag: str, base_branch: str, branch: str) -> None:
    title = f"chore(docs): pin install commands to {tag}"
    body = (
        f"Automated update of pinned install release tags in `README.md` and `docs/INSTALL.md` for release `{tag}`.\n\n"
        "Untagged commits on `main` keep `0.0.0-dev` in `plugin.json`, `apm.yml`, and "
        "`.claude-plugin/marketplace.json`.\n"
    )
    existing = _run_cmd(
        ["gh", "pr", "list", "--base", base_branch, "--head", branch, "--state", "open", "--json", "number"],
        cwd=repo_root,
    )
    prs = json.loads(existing.stdout or "[]")
    if prs:
        pr_number = str(prs[0]["number"])
        _run_cmd(["gh", "pr", "edit", pr_number, "--title", title, "--body", body], cwd=repo_root)
        return
    _run_cmd(
        ["gh", "pr", "create", "--base", base_branch, "--head", branch, "--title", title, "--body", body],
        cwd=repo_root,
    )


def open_docs_update_pr(
    tag: str,
    *,
    repo_root: Path | None = None,
    base_branch: str = "main",
    branch: str = DEFAULT_DOCS_PR_BRANCH,
) -> int:
    """Create or update a pull request pinning README.md and docs/INSTALL.md to ``tag``."""
    target_version = parse_version(tag)
    if target_version is None:
        raise ValueError(f"Expected semver release tag vX.Y.Z, got {tag!r}")

    root = repo_root or Path(__file__).resolve().parents[1]
    _run_cmd(["git", "fetch", "origin", base_branch], cwd=root)
    _run_cmd(["git", "checkout", "-B", branch, f"origin/{base_branch}"], cwd=root)

    existing_versions = _extract_pinned_versions(root)
    if len(existing_versions) == 1 and next(iter(existing_versions)) >= target_version:
        print(f"pinned install docs already at or ahead of {tag}; skipping PR", file=sys.stderr)
        return 0

    changed = update_pinned_install_docs(root, tag)
    if not changed:
        print(f"pinned install docs already match {tag}; skipping PR", file=sys.stderr)
        return 0

    _run_cmd(["git", "config", "user.name", BOT_GIT_NAME], cwd=root)
    _run_cmd(["git", "config", "user.email", BOT_GIT_EMAIL], cwd=root)
    _run_cmd(["git", "add", "--", *PINNED_INSTALL_DOC_PATHS], cwd=root)
    diff_check = _run_cmd(["git", "diff", "--cached", "--quiet"], cwd=root, check=False)
    if diff_check.returncode == 0:
        return 0

    _run_cmd(["git", "commit", "-m", f"chore(docs): pin install commands to {tag}"], cwd=root)
    _run_cmd(["git", "push", "--force", "origin", f"HEAD:refs/heads/{branch}"], cwd=root)
    _upsert_docs_pr(root, tag=tag, base_branch=base_branch, branch=branch)
    print(f"updated docs PR on {branch} for {tag}", file=sys.stderr)
    return 0


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--notes-file", default="release-notes.md")
    parser.add_argument(
        "--verify-ci", action="store_true", help="Fail closed if required CI checks on sha are not green"
    )
    parser.add_argument("--sha", default=os.environ.get("GITHUB_SHA", "HEAD"))
    parser.add_argument("--update-docs", metavar="TAG", default=None, help="Update pinned install docs to TAG in place")
    parser.add_argument(
        "--open-docs-pr", metavar="TAG", default=None, help="Open or update the docs pin PR against main for TAG"
    )
    parser.add_argument("--repo-root", type=Path, default=None, help="Repository root for doc update commands")
    return parser


def _plan_release(args: argparse.Namespace) -> int:
    if args.verify_ci and not _verify_release_ci(args.sha):
        return 1

    latest = latest_semver_tag()
    latest_tag = latest[0] if latest else None
    latest_version = latest[1] if latest else None
    commits = commits_since(latest_tag)
    bump = bump_for(commits, has_existing_tag=latest is not None)
    planned_version = next_version(latest_version, bump)

    if planned_version is None:
        write_github_output(
            {
                "release_needed": "false",
                "latest_tag": latest_tag or "",
                "next_tag": "",
                "bump": "",
            }
        )
        return 0

    next_tag = f"v{planned_version[0]}.{planned_version[1]}.{planned_version[2]}"
    notes = release_notes(commits)
    Path(args.notes_file).write_text(notes, encoding="utf-8")
    write_github_output(
        {
            "release_needed": "true",
            "latest_tag": latest_tag or "",
            "next_tag": next_tag,
            "bump": bump or "",
            "notes_file": args.notes_file,
        }
    )
    print(f"planned {next_tag} ({bump}) from {len(commits)} commit(s)", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)

    if args.update_docs is not None:
        root = args.repo_root or Path(__file__).resolve().parents[1]
        changed = update_pinned_install_docs(root, args.update_docs)
        print(f"updated {len(changed)} install doc file(s) to {args.update_docs}", file=sys.stderr)
        return 0

    if args.open_docs_pr is not None:
        return open_docs_update_pr(args.open_docs_pr, repo_root=args.repo_root)

    return _plan_release(args)


if __name__ == "__main__":
    raise SystemExit(main())
