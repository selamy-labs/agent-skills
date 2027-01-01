"""Tests for automated pinned install doc updates in scripts/semantic_release.py."""

from __future__ import annotations

import json
import os
import random
import stat
import subprocess
from pathlib import Path

import pytest

from scripts import semantic_release as release
from scripts import validate_pr_title
from tools.validate_marketplace import validate_pinned_install_docs

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("rel_path", "source_line", "target_tag", "expected_line"),
    [
        (
            "README.md",
            "- **Claude Code:** `/plugin install selamy-agent-skills --marketplace selamy-labs/agent-skills#v0.83.1`",
            "v0.84.0",
            "- **Claude Code:** `/plugin install selamy-agent-skills --marketplace selamy-labs/agent-skills#v0.84.0`",
        ),
        (
            "README.md",
            "- **Codex CLI:** `codex plugin marketplace add selamy-labs/agent-skills --ref v0.83.1`",
            "v0.84.0",
            "- **Codex CLI:** `codex plugin marketplace add selamy-labs/agent-skills --ref v0.84.0`",
        ),
        (
            "README.md",
            "- **Antigravity:** `agy plugin install ./selamy-agent-skills-0.83.1`",
            "v0.84.0",
            "- **Antigravity:** `agy plugin install ./selamy-agent-skills-0.84.0`",
        ),
        (
            "README.md",
            "- **Gemini CLI:** `gemini skills install ./selamy-agent-skills-0.83.1/skills --scope user`",
            "v0.84.0",
            "- **Gemini CLI:** `gemini skills install ./selamy-agent-skills-0.84.0/skills --scope user`",
        ),
        (
            "README.md",
            "npx skills add selamy-labs/agent-skills#v0.83.1 --list",
            "v0.84.0",
            "npx skills add selamy-labs/agent-skills#v0.84.0 --list",
        ),
        (
            "README.md",
            "Pin workloads to a release tag (`v0.83.1`, or another `vX.Y.Z` tag)",
            "v0.84.0",
            "Pin workloads to a release tag (`v0.84.0`, or another `vX.Y.Z` tag)",
        ),
        (
            "README.md",
            "Every command above pins release tag `v0.83.1` (`selamy-labs/agent-skills#v0.83.1`)\n"
            "for reproducible installs; replace `v0.83.1` with another release tag when",
            "v0.84.0",
            "Every command above pins release tag `v0.84.0` (`selamy-labs/agent-skills#v0.84.0`)\n"
            "for reproducible installs; replace `v0.84.0` with another release tag when",
        ),
        (
            "docs/INSTALL.md",
            "sha256sum -c selamy-agent-skills-0.83.1.zip.sha256\n"
            "sha256sum -c selamy-agent-skills-0.83.1.contents-list.sha256\n"
            "unzip selamy-agent-skills-0.83.1.zip",
            "v0.84.0",
            "sha256sum -c selamy-agent-skills-0.84.0.zip.sha256\n"
            "sha256sum -c selamy-agent-skills-0.84.0.contents-list.sha256\n"
            "unzip selamy-agent-skills-0.84.0.zip",
        ),
        (
            "docs/INSTALL.md",
            '        "ref": "v0.83.1"',
            "v0.84.0",
            '        "ref": "v0.84.0"',
        ),
        (
            "docs/INSTALL.md",
            "Each GitHub release uses pinned Microsoft APM (`v1.0.2`)\n"
            "workloads requiring legacy bundled MCP servers should pin a pre-`v0.83.0`\n"
            "removal in **`v1.0.0`**",
            "v0.84.0",
            "Each GitHub release uses pinned Microsoft APM (`v1.0.2`)\n"
            "workloads requiring legacy bundled MCP servers should pin a pre-`v0.83.0`\n"
            "removal in **`v1.0.0`**",
        ),
    ],
)
def test_update_pinned_install_doc_text_rewrites_only_install_pins(
    rel_path: str,
    source_line: str,
    target_tag: str,
    expected_line: str,
) -> None:
    # Act
    updated = release.update_pinned_install_doc_text(rel_path, source_line, target_tag)

    # Assert
    assert updated == expected_line


@pytest.mark.parametrize("bad_tag", ["0.84.0", "v0.84", "main", "v1.0.0-rc1", ""])
def test_update_pinned_install_doc_text_rejects_non_semver_tag(bad_tag: str) -> None:
    # Act & Assert
    with pytest.raises(ValueError, match="Expected semver release tag"):
        release.update_pinned_install_doc_text("README.md", "", bad_tag)


def test_update_pinned_install_docs_property_idempotent_and_validator_clean(tmp_path: Path) -> None:
    # Arrange
    readme_src = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    install_src = (REPO_ROOT / "docs" / "INSTALL.md").read_text(encoding="utf-8")
    rng = random.Random(20270101)
    (tmp_path / "docs").mkdir()

    # Act & Assert
    for _ in range(30):
        tag_a = f"v{rng.randint(0, 3)}.{rng.randint(0, 99)}.{rng.randint(0, 99)}"
        tag_b = f"v{rng.randint(0, 3)}.{rng.randint(0, 99)}.{rng.randint(0, 99)}"

        readme_a = release.update_pinned_install_doc_text("README.md", readme_src, tag_a)
        install_a = release.update_pinned_install_doc_text("docs/INSTALL.md", install_src, tag_a)

        assert release.update_pinned_install_doc_text("README.md", readme_a, tag_a) == readme_a
        assert release.update_pinned_install_doc_text("docs/INSTALL.md", install_a, tag_a) == install_a

        readme_b = release.update_pinned_install_doc_text("README.md", readme_a, tag_b)
        assert release.update_pinned_install_doc_text("README.md", readme_b, tag_a) == readme_a

        assert "pinned Microsoft APM (`v1.0.2`)" in readme_a
        assert "pre-`v0.83.0`" in install_a
        assert "**`v1.0.0`**" in install_a

        (tmp_path / "README.md").write_text(readme_a, encoding="utf-8")
        (tmp_path / "docs" / "INSTALL.md").write_text(install_a, encoding="utf-8")
        assert validate_pinned_install_docs(tmp_path, release_tags=[tag_a]) == []


def _write_fake_gh(bin_dir: Path, log_path: Path, existing_prs: list[dict[str, int]]) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    gh_path = bin_dir / "gh"
    gh_path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"log_path = {str(log_path)!r}\n"
        f"existing = {json.dumps(existing_prs)}\n"
        "args = sys.argv[1:]\n"
        "with open(log_path, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(args) + '\\n')\n"
        "if args[:2] == ['pr', 'list']:\n"
        "    print(json.dumps(existing))\n",
        encoding="utf-8",
    )
    gh_path.chmod(gh_path.stat().st_mode | stat.S_IXUSR)


def _seed_release_repo(tmp_path: Path, initial_doc_tag: str = "v0.83.1") -> tuple[Path, Path]:
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    subprocess.run(["git", "clone", "-q", str(remote), str(work)], check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "main"], cwd=work, check=True)
    subprocess.run(["git", "config", "user.name", "Seed"], cwd=work, check=True)
    subprocess.run(["git", "config", "user.email", "seed@example.com"], cwd=work, check=True)

    (work / "docs").mkdir()
    (work / "README.md").write_text(
        release.update_pinned_install_doc_text(
            "README.md",
            (REPO_ROOT / "README.md").read_text(encoding="utf-8"),
            initial_doc_tag,
        ),
        encoding="utf-8",
    )
    (work / "docs" / "INSTALL.md").write_text(
        release.update_pinned_install_doc_text(
            "docs/INSTALL.md",
            (REPO_ROOT / "docs" / "INSTALL.md").read_text(encoding="utf-8"),
            initial_doc_tag,
        ),
        encoding="utf-8",
    )
    (work / "plugin.json").write_text('{"version": "0.0.0-dev"}\n', encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=work, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "chore: initial"], cwd=work, check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "main"], cwd=work, check=True)

    # Simulate the detached stamped release commit present at step 6 of release.yaml
    subprocess.run(["git", "checkout", "-q", "--detach", "HEAD"], cwd=work, check=True)
    (work / "plugin.json").write_text('{"version": "0.83.3"}\n', encoding="utf-8")
    subprocess.run(["git", "add", "plugin.json"], cwd=work, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "chore(release): stamp v0.83.3"], cwd=work, check=True)
    return remote, work


def test_open_docs_update_pr_creates_clean_pr_from_origin_main(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    remote, work = _seed_release_repo(tmp_path, initial_doc_tag="v0.83.1")
    gh_log = tmp_path / "gh.jsonl"
    fake_bin = tmp_path / "bin"
    _write_fake_gh(fake_bin, gh_log, existing_prs=[])
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")

    # Act
    rc = release.open_docs_update_pr("v0.83.3", repo_root=work)

    # Assert
    assert rc == 0
    calls = [json.loads(line) for line in gh_log.read_text(encoding="utf-8").splitlines()]
    assert calls[0][:2] == ["pr", "list"]
    assert calls[1][:2] == ["pr", "create"]

    # Verify pushed branch has ONLY README.md and docs/INSTALL.md changed and keeps plugin.json at 0.0.0-dev
    branch_plugin = subprocess.check_output(
        ["git", f"--git-dir={remote}", "show", f"{release.DEFAULT_DOCS_PR_BRANCH}:plugin.json"],
        text=True,
    )
    assert '"0.0.0-dev"' in branch_plugin
    changed_files = subprocess.check_output(
        ["git", f"--git-dir={remote}", "diff", "--name-only", f"main..{release.DEFAULT_DOCS_PR_BRANCH}"],
        text=True,
    ).splitlines()
    assert sorted(changed_files) == ["README.md", "docs/INSTALL.md"]

    # Verify commit message passes PR title validation and does NOT trigger another semantic release
    commit_subject = subprocess.check_output(
        ["git", f"--git-dir={remote}", "log", "-1", "--format=%s", release.DEFAULT_DOCS_PR_BRANCH],
        text=True,
    ).strip()
    assert commit_subject == "chore(docs): pin install commands to v0.83.3"
    assert validate_pr_title.validate(commit_subject) == []
    assert release.bump_for([release.Commit("abc1234", commit_subject, "")], has_existing_tag=True) is None


def test_open_docs_update_pr_edits_existing_open_pr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    _, work = _seed_release_repo(tmp_path, initial_doc_tag="v0.83.1")
    gh_log = tmp_path / "gh.jsonl"
    fake_bin = tmp_path / "bin"
    _write_fake_gh(fake_bin, gh_log, existing_prs=[{"number": 210}])
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")

    # Act
    rc = release.open_docs_update_pr("v0.83.3", repo_root=work)

    # Assert
    assert rc == 0
    calls = [json.loads(line) for line in gh_log.read_text(encoding="utf-8").splitlines()]
    assert calls[0][:2] == ["pr", "list"]
    assert calls[1][:3] == ["pr", "edit", "210"]


def test_open_docs_update_pr_skips_when_main_is_already_at_or_ahead_of_tag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    _, work = _seed_release_repo(tmp_path, initial_doc_tag="v0.83.3")
    gh_log = tmp_path / "gh.jsonl"
    fake_bin = tmp_path / "bin"
    _write_fake_gh(fake_bin, gh_log, existing_prs=[])
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")

    # Act
    rc = release.open_docs_update_pr("v0.83.2", repo_root=work)

    # Assert
    assert rc == 0
    assert not gh_log.exists()
