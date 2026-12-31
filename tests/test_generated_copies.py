"""Tests for tools/generated_copies.py (single version + generated copies checks)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tools.generated_copies import (
    CATALOG_BEGIN,
    CATALOG_END,
    DEV_VERSION,
    expected_repo_version,
    normalize_version,
    render_skills_catalog,
    stamp_version_manifests,
    sync_generated_copies,
    validate_generated_copies,
    validate_manifest_copies,
    validate_readme_catalog,
    validate_version_sync,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test Bot"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "bot@example.com"], cwd=root, check=True)


def _seed_sample_repo(root: Path, *, version: str = DEV_VERSION, with_git: bool = False) -> None:
    (root / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (root / ".claude").mkdir(parents=True, exist_ok=True)
    (root / "skills" / "alpha-check").mkdir(parents=True, exist_ok=True)
    (root / "skills" / "alpha-check" / "SKILL.md").write_text(
        "---\nname: alpha-check\ndescription: Check alpha invariants.\n---\n# Alpha\nBody.\n",
        encoding="utf-8",
    )
    (root / "plugin.json").write_text(
        json.dumps(
            {
                "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                "name": "demo-skills",
                "version": version,
                "description": "Demo skill plugin.",
                "author": {"name": "Demo Org"},
                "license": "MIT",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "apm.yml").write_text(
        f"name: demo-skills\nversion: {version}\ndescription: Demo skill plugin.\nauthor: Demo Org\nlicense: MIT\n",
        encoding="utf-8",
    )
    (root / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "demo-mkt",
                "owner": {"name": "Demo Org"},
                "version": version,
                "plugins": [
                    {
                        "name": "demo-skills",
                        "source": "./",
                        "version": version,
                        "description": "Demo skill plugin.",
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (root / ".claude" / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"demo-skills@demo-mkt": True}}, indent=2) + "\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text(
        f"# Demo\n\n{CATALOG_BEGIN}\n- `alpha-check`: Check alpha invariants.\n{CATALOG_END}\n",
        encoding="utf-8",
    )
    if with_git:
        _init_git_repo(root)
        subprocess.run(["git", "add", "."], cwd=root, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "feat: initial"], cwd=root, check=True)


def test_real_repo_generated_copies_pass() -> None:
    assert validate_generated_copies(REPO_ROOT) == []


def test_normalize_version_accepts_valid_and_rejects_invalid() -> None:
    assert normalize_version("v0.83.0") == "0.83.0"
    assert normalize_version("1.2.3") == "1.2.3"
    assert normalize_version(DEV_VERSION) == DEV_VERSION
    with pytest.raises(ValueError, match="Invalid version"):
        normalize_version("not-a-version")


def test_version_sync_detects_every_planted_difference(tmp_path: Path) -> None:
    _seed_sample_repo(tmp_path, version=DEV_VERSION, with_git=True)
    assert validate_version_sync(tmp_path) == []

    # Plant mismatch in plugin.json
    plugin = json.loads((tmp_path / "plugin.json").read_text(encoding="utf-8"))
    plugin["version"] = "0.99.0"
    (tmp_path / "plugin.json").write_text(json.dumps(plugin), encoding="utf-8")
    errs = validate_version_sync(tmp_path)
    assert any("Version mismatch" in e for e in errs)
    assert any("plugin.json version '0.99.0'" in e for e in errs)

    # Restore and plant hand-typed version across ALL manifests on untagged commit
    stamp_version_manifests(tmp_path, "0.99.0")
    errs_hand_typed = validate_version_sync(tmp_path)
    assert any("does not match expected version '0.0.0-dev'" in e for e in errs_hand_typed)

    # Tag commit v0.99.0 -> now passes!
    subprocess.run(["git", "tag", "v0.99.0"], cwd=tmp_path, check=True)
    assert validate_version_sync(tmp_path) == []

    # Plant mismatch in marketplace plugin entry
    mp_path = tmp_path / ".claude-plugin" / "marketplace.json"
    mp = json.loads(mp_path.read_text(encoding="utf-8"))
    mp["plugins"][0]["version"] = "0.2.0"
    mp_path.write_text(json.dumps(mp), encoding="utf-8")
    errs_mp = validate_version_sync(tmp_path)
    assert any("Version mismatch" in e for e in errs_mp)

    # Conflicting semver tags on same commit fail closed
    subprocess.run(["git", "tag", "v1.0.0"], cwd=tmp_path, check=True)
    ver, tag_errs = expected_repo_version(tmp_path)
    assert ver is None
    assert any("Multiple conflicting semver tags" in e for e in tag_errs)


def test_version_sync_invalid_files_and_expected_version(tmp_path: Path) -> None:
    assert validate_version_sync(tmp_path) == []
    (tmp_path / "plugin.json").write_text("{broken", encoding="utf-8")
    (tmp_path / "apm.yml").write_text("- not-a-map\n", encoding="utf-8")
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".claude-plugin" / "marketplace.json").write_text("[]", encoding="utf-8")
    errs = validate_version_sync(tmp_path)
    assert any("Failed to parse plugin.json" in e for e in errs)
    assert any("apm.yml root must be a YAML mapping" in e for e in errs)
    assert any("marketplace.json root must be a JSON object" in e for e in errs)

    _seed_sample_repo(tmp_path, version=DEV_VERSION, with_git=False)
    assert any("Invalid version" in e for e in validate_version_sync(tmp_path, expected_version="bad!"))
    assert validate_version_sync(tmp_path, expected_version=DEV_VERSION) == []

    # Missing version fields
    (tmp_path / "plugin.json").write_text('{"name": "demo-skills"}\n', encoding="utf-8")
    (tmp_path / "apm.yml").write_text("name: demo-skills\n", encoding="utf-8")
    (tmp_path / ".claude-plugin" / "marketplace.json").write_text(
        '{"name": "m", "owner": {"name": "o"}, "plugins": [{"name": "demo-skills", "source": "./"}]}\n',
        encoding="utf-8",
    )
    errs_missing = validate_version_sync(tmp_path)
    assert any("plugin.json missing" in e for e in errs_missing)
    assert any("apm.yml missing" in e for e in errs_missing)
    assert any("marketplace.json missing" in e for e in errs_missing)


def test_manifest_copies_detect_drift(tmp_path: Path) -> None:
    _seed_sample_repo(tmp_path)
    assert validate_manifest_copies(tmp_path) == []

    # Drift apm.yml license & marketplace description & settings plugin id
    (tmp_path / "apm.yml").write_text(
        "name: demo-skills\nversion: 0.0.0-dev\ndescription: Wrong\nauthor: Wrong\nlicense: Apache-2.0\n",
        encoding="utf-8",
    )
    mp_path = tmp_path / ".claude-plugin" / "marketplace.json"
    mp = json.loads(mp_path.read_text(encoding="utf-8"))
    mp["owner"]["name"] = "Other Org"
    mp["plugins"][0]["description"] = "Stale desc"
    mp_path.write_text(json.dumps(mp), encoding="utf-8")
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"old-name@demo-mkt": True}}),
        encoding="utf-8",
    )

    errs = validate_manifest_copies(tmp_path)
    assert any("apm.yml description" in e for e in errs)
    assert any("apm.yml license" in e for e in errs)
    assert any("owner.name" in e for e in errs)
    assert any("plugins[0].description" in e for e in errs)
    assert any("enabledPlugins" in e for e in errs)


def test_readme_catalog_detects_drift_and_sync_fixes_it(tmp_path: Path) -> None:
    _seed_sample_repo(tmp_path)
    assert validate_readme_catalog(tmp_path) == []

    # Edit SKILL.md description without regenerating README -> fails!
    (tmp_path / "skills" / "alpha-check" / "SKILL.md").write_text(
        "---\nname: alpha-check\ndescription: Updated alpha description.\n---\n# Alpha\nBody.\n",
        encoding="utf-8",
    )
    errs = validate_readme_catalog(tmp_path)
    assert any("README.md generated skills catalog differs" in e for e in errs)

    # Sync regenerates README and aligns manifests -> passes!
    sync_generated_copies(tmp_path)
    assert validate_generated_copies(tmp_path) == []
    assert "Updated alpha description." in render_skills_catalog(tmp_path)

    # Missing markers in README -> fails!
    (tmp_path / "README.md").write_text("# No markers\n", encoding="utf-8")
    assert any("missing generated skills catalog markers" in e for e in validate_readme_catalog(tmp_path))
    with pytest.raises(RuntimeError, match="missing generated catalog markers"):
        sync_generated_copies(tmp_path)


def test_build_bundle_stamp_and_source_parity_checks(tmp_path: Path) -> None:
    import zipfile

    from scripts import build_apm_bundle

    _seed_sample_repo(tmp_path, version=DEV_VERSION, with_git=True)
    build_apm_bundle._stamp_manifest_files(tmp_path, "0.83.0")
    assert build_apm_bundle._verify_stamped_manifests(tmp_path, "0.83.0") == []

    # Plant version difference in marketplace.json -> fails
    mp_path = tmp_path / ".claude-plugin" / "marketplace.json"
    mp = json.loads(mp_path.read_text(encoding="utf-8"))
    mp["plugins"][0]["version"] = "0.2.0"
    mp_path.write_text(json.dumps(mp), encoding="utf-8")
    assert any("plugins[0].version" in e for e in build_apm_bundle._verify_stamped_manifests(tmp_path, "0.83.0"))

    # Plant byte drift in packed zip skill copy -> fails
    zip_path = tmp_path / "drift.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("demo-0.83.0/skills/alpha-check/SKILL.md", "tampered bytes")
    with zipfile.ZipFile(zip_path, "r") as zf:
        errs = build_apm_bundle._validate_bundle_source_parity(
            zf, {"skills/alpha-check/SKILL.md": "demo-0.83.0/skills/alpha-check/SKILL.md"}, tmp_path
        )
    assert any("differs from source" in e for e in errs)

    # Plant disallowed symlink inside skills/ -> fails
    (tmp_path / "skills" / "alpha-check" / "link.md").symlink_to("SKILL.md")
    with zipfile.ZipFile(zip_path, "r") as zf:
        errs_sym = build_apm_bundle._validate_bundle_source_parity(
            zf, {"skills/alpha-check/SKILL.md": "demo-0.83.0/skills/alpha-check/SKILL.md"}, tmp_path
        )
    assert any("disallowed symlink in skills/" in e for e in errs_sym)


def test_trailing_quote_preserved_and_tamper_checks(tmp_path: Path) -> None:
    _seed_sample_repo(tmp_path, with_git=True)
    # Description ending in literal double quote (like declarative-first) must keep its closing quote
    (tmp_path / "skills" / "alpha-check" / "SKILL.md").write_text(
        '---\nname: alpha-check\ndescription: The test is "where is the source?"\n---\n# Alpha\nBody.\n',
        encoding="utf-8",
    )
    sync_generated_copies(tmp_path)
    assert 'The test is "where is the source?"' in (tmp_path / "README.md").read_text(encoding="utf-8")

    # Disabled plugin or missing extraKnownMarketplaces or missing marketplace description fails
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"demo-skills@demo-mkt": False}, "extraKnownMarketplaces": {"other": {}}}),
        encoding="utf-8",
    )
    mp_path = tmp_path / ".claude-plugin" / "marketplace.json"
    mp = json.loads(mp_path.read_text(encoding="utf-8"))
    del mp["plugins"][0]["description"]
    mp_path.write_text(json.dumps(mp), encoding="utf-8")
    errs = validate_manifest_copies(tmp_path)
    assert any("must enable generated plugin id" in e for e in errs)
    assert any("extraKnownMarketplaces missing" in e for e in errs)
    assert any("plugins[0].description" in e for e in errs)

    # Missing README.md fails in a repo with skills/ and apm.yml
    (tmp_path / "README.md").unlink()
    assert any("README.md missing" in e for e in validate_readme_catalog(tmp_path))

    # Duplicated orchestrate verify_dispatch.sh drift fails
    for name, body in (("orchestrate-agy", "#!/bin/sh\necho ok\n"), ("orchestrate-claude", "#!/bin/sh\necho drift\n")):
        p = tmp_path / "skills" / name / "scripts" / "verify_dispatch.sh"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    assert any("Duplicated skill script" in e for e in validate_generated_copies(tmp_path))


@pytest.mark.parametrize("bad_ref", [None, "", "main", "master", "HEAD", "v1.2"])
def test_settings_json_rejects_unpinned_or_floating_github_marketplace(tmp_path: Path, bad_ref: str | None) -> None:
    _seed_sample_repo(tmp_path)
    source: dict[str, str] = {"source": "github", "repo": "demo-org/demo-skills"}
    if bad_ref is not None:
        source["ref"] = bad_ref
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "extraKnownMarketplaces": {"demo-mkt": {"source": source}},
                "enabledPlugins": {"demo-skills@demo-mkt": True},
            }
        ),
        encoding="utf-8",
    )

    errs = validate_manifest_copies(tmp_path)

    assert any("must not follow main" in e for e in errs)


def test_settings_json_accepts_pinned_legacy_tag_plugin_id(tmp_path: Path) -> None:
    _seed_sample_repo(tmp_path, version="0.2.0", with_git=True)
    mp_path = tmp_path / ".claude-plugin" / "marketplace.json"
    mp_old = json.loads(mp_path.read_text(encoding="utf-8"))
    mp_old["plugins"][0]["name"] = "legacy-skills"
    mp_path.write_text(json.dumps(mp_old, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-q", "-am", "chore: legacy tag"], cwd=tmp_path, check=True)
    subprocess.run(["git", "tag", "v0.2.0"], cwd=tmp_path, check=True)

    mp_new = json.loads(mp_path.read_text(encoding="utf-8"))
    mp_new["plugins"][0]["name"] = "demo-skills"
    mp_path.write_text(json.dumps(mp_new, indent=2) + "\n", encoding="utf-8")
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "extraKnownMarketplaces": {
                    "demo-mkt": {
                        "source": {"source": "github", "repo": "demo-org/demo-skills", "ref": "v0.2.0"},
                    }
                },
                "enabledPlugins": {"legacy-skills@demo-mkt": True},
            }
        ),
        encoding="utf-8",
    )

    assert validate_manifest_copies(tmp_path) == []


@pytest.mark.parametrize("release_ver", ["v0.83.0", "1.0.0", DEV_VERSION])
def test_dual_marketplace_entries_stay_version_synced_and_preserve_alias_description(
    tmp_path: Path,
    release_ver: str,
) -> None:
    from scripts import build_apm_bundle

    _seed_sample_repo(tmp_path, version=DEV_VERSION, with_git=False)
    mp_path = tmp_path / ".claude-plugin" / "marketplace.json"
    mp = json.loads(mp_path.read_text(encoding="utf-8"))
    alias_desc = "Deprecated compatibility alias; remove in v1.0.0."
    mp["plugins"].append(
        {
            "name": "selamy-skills",
            "source": "./",
            "version": DEV_VERSION,
            "description": alias_desc,
        }
    )
    mp_path.write_text(json.dumps(mp, indent=2) + "\n", encoding="utf-8")

    sync_generated_copies(tmp_path, version=release_ver)
    expected = normalize_version(release_ver)
    synced_mp = json.loads(mp_path.read_text(encoding="utf-8"))

    assert [entry["version"] for entry in synced_mp["plugins"]] == [expected, expected]
    assert synced_mp["plugins"][1]["description"] == alias_desc
    assert validate_generated_copies(tmp_path, expected_version=expected) == []
    assert build_apm_bundle._verify_stamped_manifests(tmp_path, expected) == []


def test_dual_marketplace_alias_version_drift_fails_validation(tmp_path: Path) -> None:
    from scripts import build_apm_bundle

    _seed_sample_repo(tmp_path, version="0.83.0", with_git=False)
    mp_path = tmp_path / ".claude-plugin" / "marketplace.json"
    mp = json.loads(mp_path.read_text(encoding="utf-8"))
    mp["plugins"].append(
        {
            "name": "selamy-skills",
            "source": "./",
            "version": "0.1.0",
            "description": "Deprecated compatibility alias; remove in v1.0.0.",
        }
    )
    mp_path.write_text(json.dumps(mp, indent=2) + "\n", encoding="utf-8")

    version_errors = validate_version_sync(tmp_path, expected_version="0.83.0")
    stamp_errors = build_apm_bundle._verify_stamped_manifests(tmp_path, "0.83.0")

    assert any("Version mismatch" in e for e in version_errors)
    assert any("plugins[1].version" in e for e in stamp_errors)
