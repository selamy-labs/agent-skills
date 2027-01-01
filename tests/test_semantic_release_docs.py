"""Tests for pinned install doc updates in scripts/semantic_release.py."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from scripts import semantic_release as release
from tools.validate_marketplace import check_pinned_install_docs_lag, validate_pinned_install_docs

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
        assert validate_pinned_install_docs(tmp_path) == []
        assert check_pinned_install_docs_lag(tmp_path, release_tags=[tag_a]) == []


def test_cli_update_docs_updates_readme_and_install_in_place(tmp_path: Path) -> None:
    # Arrange
    (tmp_path / "docs").mkdir()
    (tmp_path / "README.md").write_text(
        release.update_pinned_install_doc_text(
            "README.md",
            (REPO_ROOT / "README.md").read_text(encoding="utf-8"),
            "v0.83.1",
        ),
        encoding="utf-8",
    )
    (tmp_path / "docs" / "INSTALL.md").write_text(
        release.update_pinned_install_doc_text(
            "docs/INSTALL.md",
            (REPO_ROOT / "docs" / "INSTALL.md").read_text(encoding="utf-8"),
            "v0.83.1",
        ),
        encoding="utf-8",
    )

    # Act
    rc = release.main(["--update-docs", "v0.84.0", "--repo-root", str(tmp_path)])

    # Assert
    assert rc == 0
    assert validate_pinned_install_docs(tmp_path) == []
    assert check_pinned_install_docs_lag(tmp_path, release_tags=["v0.84.0"]) == []
