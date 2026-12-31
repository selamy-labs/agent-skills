"""Tests for tools/apm_policy.py and scripts/check_apm_public_sources.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import check_apm_public_sources
from tools.apm_policy import validate_apm_manifest

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_repo_apm_manifest_passes() -> None:
    assert validate_apm_manifest(REPO_ROOT) == []


def test_missing_manifest_fails_without_echoing_host_path(tmp_path: Path) -> None:
    errors = validate_apm_manifest(tmp_path)
    assert errors == ["apm.yml: missing APM manifest"]
    assert str(tmp_path) not in "\n".join(errors)


@pytest.mark.parametrize(
    ("content", "expected_fragment", "secret_sentinel"),
    [
        (":\n  - [canary-malformed-secret-961", "failed to parse YAML", "canary-malformed-secret-961"),
        ("- canary-seq-secret-961\n", "root must be a YAML mapping", "canary-seq-secret-961"),
    ],
)
def test_invalid_yaml_and_non_mapping_never_echo_raw_input(
    tmp_path: Path,
    content: str,
    expected_fragment: str,
    secret_sentinel: str,
) -> None:
    (tmp_path / "apm.yml").write_text(content, encoding="utf-8")

    errors = validate_apm_manifest(tmp_path)

    joined = "\n".join(errors)
    assert expected_fragment in joined
    assert secret_sentinel not in joined


def test_missing_fields_and_invalid_includes_redacted(tmp_path: Path) -> None:
    (tmp_path / "apm.yml").write_text("includes: []\ndependencies: bad\ndevDependencies: bad\n", encoding="utf-8")

    errors = validate_apm_manifest(tmp_path)

    assert any("missing required string field 'name'" in e for e in errors)
    assert any("missing required string field 'version'" in e for e in errors)
    assert any("'includes' must be 'auto' or a non-empty list" in e for e in errors)
    assert any("'dependencies' must be a mapping" in e for e in errors)
    assert any("'devDependencies' must be a mapping" in e for e in errors)

    secret_path = "../canary-parent-dir-961"
    abs_secret = "/opt/canary-abs-secret-961"
    (tmp_path / "apm.yml").write_text(
        f"name: demo\nversion: 1.0.0\nincludes:\n  - ''\n  - {secret_path}\n  - {abs_secret}\n",
        encoding="utf-8",
    )

    errors2 = validate_apm_manifest(tmp_path)

    joined = "\n".join(errors2)
    assert "invalid includes entry at 'includes[0]'" in joined
    assert "'includes[1]' path must stay inside repository root" in joined
    assert "'includes[2]' path must stay inside repository root" in joined
    assert secret_path not in joined
    assert abs_secret not in joined


def test_rejects_planted_external_sources_without_echoing_values(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    planted_apm = "example-org/canary-restricted-repo-961"
    planted_mcp = "git@github.com:example-org/canary-private-mcp-961.git"
    planted_dev = "example-org/canary-dev-only-961"
    (tmp_path / "apm.yml").write_text(
        f"name: demo\nversion: 1.0.0\nincludes:\n  - skills\ndependencies:\n  apm:\n    - {planted_apm}\n"
        f"  mcp:\n    - {planted_mcp}\n    - name: canary-mcp-name-961\n"
        f"devDependencies:\n  apm:\n    - repo: {planted_dev}\n",
        encoding="utf-8",
    )

    rc = check_apm_public_sources.main(["--root", str(tmp_path)])
    captured = capsys.readouterr()

    assert rc == 1
    assert "disallowed external or non-public source in 'dependencies.apm[0]'" in captured.err
    assert "disallowed external or non-public source in 'dependencies.mcp[0]'" in captured.err
    assert "disallowed external or non-public source in 'dependencies.mcp[1]'" in captured.err
    assert "disallowed external or non-public source in 'devDependencies.apm[0]'" in captured.err
    for secret in (planted_apm, planted_mcp, planted_dev, "canary-mcp-name-961"):
        assert secret not in captured.out
        assert secret not in captured.err


def test_rejects_non_list_deps_and_lockfile_issues_without_echoing_values(tmp_path: Path) -> None:
    planted_lock_dep = "example-org/canary-locked-secret-961"
    (tmp_path / "apm.yml").write_text(
        "name: demo\nversion: 1.0.0\nincludes: auto\ndependencies:\n  apm: not-a-list\n",
        encoding="utf-8",
    )
    (tmp_path / "apm.lock.yaml").write_text(f"dependencies:\n  - repo: {planted_lock_dep}\n", encoding="utf-8")

    errors = validate_apm_manifest(tmp_path)

    joined = "\n".join(errors)
    assert "'dependencies.apm' must be a list" in joined
    assert "disallowed locked external dependency at 'dependencies[0]'" in joined
    assert planted_lock_dep not in joined

    (tmp_path / "apm.lock.yaml").write_text("- canary-bad-lock-root\n", encoding="utf-8")
    root_errs = "\n".join(validate_apm_manifest(tmp_path))
    assert "apm.lock.yaml: root must be a YAML mapping" in root_errs
    assert "canary-bad-lock-root" not in root_errs

    (tmp_path / "apm.lock.yaml").write_text(":\n  - [canary-bad-lock-yaml", encoding="utf-8")
    parse_errs = "\n".join(validate_apm_manifest(tmp_path))
    assert "apm.lock.yaml: failed to parse YAML" in parse_errs
    assert "canary-bad-lock-yaml" not in parse_errs
