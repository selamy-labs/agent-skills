"""Tests for tools/skill_semver.py and PR/commit description-vs-wording checks."""

from __future__ import annotations

import subprocess
from pathlib import Path

from scripts import validate_pr_title
from tools.skill_semver import (
    classify_git_skill_changes,
    classify_skill_changes,
    commit_bump,
    extract_skill_description,
    max_bump_for_commits,
    validate_skill_semver_bump,
)


def _skill(name: str, desc: str, body: str = "# Heading\nOriginal body.\n") -> str:
    return f"---\nname: {name}\ndescription: {desc}\n---\n{body}"


def test_extract_skill_description_tolerates_legacy_unquoted_yaml() -> None:
    unquoted = _skill("test-design", "Review tests: how to structure them.")
    quoted = _skill("test-design", '"Review tests: how to structure them."')
    trailing_quote = _skill("declarative-first", 'Test is "where is the source?"')
    assert extract_skill_description(unquoted) == "Review tests: how to structure them."
    assert extract_skill_description(quoted) == "Review tests: how to structure them."
    assert extract_skill_description(trailing_quote) == 'Test is "where is the source?"'
    assert extract_skill_description("no frontmatter") == ""


def test_classify_distinguishes_description_change_from_wording_and_quoting() -> None:
    base = {
        "a": _skill("a", "Trigger when auditing Foo."),
        "b": _skill("b", "Unquoted: colon text."),
        "c": _skill("c", "Old trigger text."),
        "d": _skill("d", "To be removed."),
    }
    head = {
        "a": _skill("a", "Trigger when auditing Foo.", "# Heading\nClarified wording fix.\n"),
        "b": _skill("b", '"Unquoted: colon text."'),
        "c": _skill("c", "New trigger text for agents."),
        "e": _skill("e", "Brand new skill."),
    }
    summary = classify_skill_changes(base, head)
    assert summary.removed == ("d",)
    assert summary.added == ("e",)
    assert summary.description_changed == ("c",)
    assert summary.wording_only == ("a", "b")
    assert summary.required_bump == "major"

    wording_only = classify_skill_changes(
        {"a": base["a"], "b": base["b"]},
        {"a": head["a"], "b": head["b"]},
    )
    assert wording_only.description_changed == ()
    assert wording_only.wording_only == ("a", "b")
    assert wording_only.required_bump == "patch"

    desc_only = classify_skill_changes({"c": base["c"]}, {"c": head["c"]})
    assert desc_only.description_changed == ("c",)
    assert desc_only.required_bump == "minor"

    no_change = classify_skill_changes({"a": base["a"]}, {"a": base["a"]})
    assert no_change.required_bump is None


def test_commit_bump_and_validation() -> None:
    assert commit_bump("fix: wording tweak") == "patch"
    assert commit_bump("perf(skills): trim prompt") == "patch"
    assert commit_bump("feat: add new skill") == "minor"
    assert commit_bump("feat!: remove old skill") == "major"
    assert commit_bump("fix: change cli", "BREAKING CHANGE: flag removed") == "major"
    assert commit_bump("docs: update readme") is None
    assert max_bump_for_commits([("docs: a", ""), ("fix: b", ""), ("feat: c", "")]) == "minor"

    desc_change = classify_skill_changes(
        {"a": _skill("a", "Old description.")},
        {"a": _skill("a", "New description.")},
    )
    assert any("description" in e for e in validate_skill_semver_bump(desc_change, "patch"))
    assert any("description" in e for e in validate_skill_semver_bump(desc_change, None))
    assert validate_skill_semver_bump(desc_change, "minor") == []
    assert validate_skill_semver_bump(desc_change, "major") == []

    wording_fix = classify_skill_changes(
        {"a": _skill("a", "Same description.", "old body\n")},
        {"a": _skill("a", "Same description.", "clearer body\n")},
    )
    assert validate_skill_semver_bump(wording_fix, "patch") == []
    assert validate_skill_semver_bump(wording_fix, "minor") == []

    removal = classify_skill_changes({"a": _skill("a", "Desc.")}, {})
    assert any("major" in e for e in validate_skill_semver_bump(removal, "minor"))
    assert validate_skill_semver_bump(removal, "major") == []

    addition = classify_skill_changes({}, {"a": _skill("a", "Desc.")})
    assert any("minor" in e for e in validate_skill_semver_bump(addition, "patch"))
    assert validate_skill_semver_bump(addition, "minor") == []


def test_validate_pr_title_with_real_git_diff(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test Bot"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "bot@example.com"], cwd=tmp_path, check=True)

    skill_path = tmp_path / "skills" / "sample-skill" / "SKILL.md"
    skill_path.parent.mkdir(parents=True)
    skill_path.write_text(_skill("sample-skill", "Original trigger.", "# Body\nLine 1.\n"), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feat: add sample-skill"], cwd=tmp_path, check=True)
    subprocess.run(["git", "tag", "v0.1.0"], cwd=tmp_path, check=True)

    # 1. Wording-only fix -> fix: passes!
    skill_path.write_text(_skill("sample-skill", "Original trigger.", "# Body\nClearer line 1.\n"), encoding="utf-8")
    subprocess.run(["git", "commit", "-q", "-am", "fix: clarify sample wording"], cwd=tmp_path, check=True)
    assert classify_git_skill_changes(tmp_path, "v0.1.0", "HEAD").wording_only == ("sample-skill",)
    wording_errs = validate_pr_title.validate_with_diff(
        "fix: clarify sample wording", repo_root=tmp_path, base_ref="v0.1.0"
    )
    assert wording_errs == []

    # 2. Changed description -> fix: FAILS, feat: PASSES!
    skill_path.write_text(
        _skill("sample-skill", "Broader trigger for extra tasks.", "# Body\nClearer line 1.\n"),
        encoding="utf-8",
    )
    subprocess.run(["git", "commit", "-q", "-am", "fix: tweak description"], cwd=tmp_path, check=True)
    errs = validate_pr_title.validate_with_diff("fix: tweak description", repo_root=tmp_path, base_ref="v0.1.0")
    assert any("description" in e for e in errs)
    feat_errs = validate_pr_title.validate_with_diff(
        "feat: broaden sample trigger", repo_root=tmp_path, base_ref="v0.1.0"
    )
    assert feat_errs == []

    # 3. Unknown explicit --base-ref fails closed
    errs_bad_ref = validate_pr_title.validate_with_diff(
        "fix: ok", repo_root=tmp_path, base_ref="refs/heads/does-not-exist"
    )
    assert any("unable to resolve --base-ref" in e for e in errs_bad_ref)

    # 4. Shallow PR checkout with GITHUB_BASE_REF set and unresolvable base fails closed
    shallow = tmp_path / "shallow"
    shallow.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "pr"], cwd=shallow, check=True)
    subprocess.run(["git", "config", "user.name", "Test Bot"], cwd=shallow, check=True)
    subprocess.run(["git", "config", "user.email", "bot@example.com"], cwd=shallow, check=True)
    (shallow / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=shallow, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "fix: shallow"], cwd=shallow, check=True)
    import os

    old_base = os.environ.get("GITHUB_BASE_REF")
    os.environ["GITHUB_BASE_REF"] = "main"
    try:
        shallow_errs = validate_pr_title.validate_with_diff("fix: shallow", repo_root=shallow)
    finally:
        if old_base is None:
            os.environ.pop("GITHUB_BASE_REF", None)
        else:
            os.environ["GITHUB_BASE_REF"] = old_base
    assert any("unable to resolve PR base branch" in e for e in shallow_errs)


def test_git_mv_skill_rename_requires_major_bump(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test Bot"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "bot@example.invalid"], cwd=tmp_path, check=True)

    old_dir = tmp_path / "skills" / "alpha-old"
    old_dir.mkdir(parents=True)
    body = "# Alpha\n" + "Detailed reusable instructions.\n" * 20
    (old_dir / "SKILL.md").write_text(_skill("alpha-old", "Stable trigger.", body), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feat: add alpha-old"], cwd=tmp_path, check=True)
    subprocess.run(["git", "tag", "v0.1.0"], cwd=tmp_path, check=True)

    new_dir = tmp_path / "skills" / "alpha-new"
    subprocess.run(["git", "mv", str(old_dir), str(new_dir)], cwd=tmp_path, check=True)
    (new_dir / "SKILL.md").write_text(_skill("alpha-new", "Stable trigger.", body), encoding="utf-8")
    subprocess.run(["git", "commit", "-q", "-am", "feat: rename alpha-old"], cwd=tmp_path, check=True)

    summary = classify_git_skill_changes(tmp_path, "v0.1.0", "HEAD")
    feat_errs = validate_pr_title.validate_with_diff("feat: rename alpha-old", repo_root=tmp_path, base_ref="v0.1.0")
    major_errs = validate_pr_title.validate_with_diff("feat!: rename alpha-old", repo_root=tmp_path, base_ref="v0.1.0")

    assert summary.removed == ("alpha-old",)
    assert summary.added == ("alpha-new",)
    assert any("major" in e for e in feat_errs)
    assert major_errs == []
