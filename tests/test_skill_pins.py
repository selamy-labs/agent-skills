"""Tests for tools/skill_pins.py, slim-main marketplace rules, bundle parity, and README catalog."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import tarfile
import urllib.error
import zipfile
from pathlib import Path
from typing import Any

import pytest

from scripts import build_apm_bundle, verify_bundle_parity
from tools.apm_policy import validate_apm_manifest
from tools.generated_copies import (
    CATALOG_BEGIN,
    CATALOG_END,
    DEV_VERSION,
    render_skills_catalog,
    sync_generated_copies,
    validate_generated_copies,
    validate_readme_catalog,
    validate_readme_links,
)
from tools.skill_pins import (
    LOCKFILE_NAME,
    _extract_tar_bytes,
    _fetch_commit_paths,
    aggregate_files_sha256,
    collect_skill_dir_hashes,
    ensure_materialized_skills,
    entry_files_to_map,
    generate_lockfile_from_commit,
    is_public_github_repo,
    load_lockfile,
    materialize_skills,
    parse_attribution_file,
    sha256_bytes,
    skill_texts_at_git_ref,
    validate_lockfile_data,
)
from tools.skill_semver import classify_git_skill_changes
from tools.validate_marketplace import validate_marketplace_files

REPO_ROOT = Path(__file__).resolve().parents[1]
VALID_SHA = "a" * 40
VALID_DIGEST = "b" * 64


def _init_git(root: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test Bot"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "bot@example.com"], cwd=root, check=True)


def _pinned_url_source(ref: str = "v0.83.0", sha: str = VALID_SHA) -> dict[str, str]:
    return {
        "source": "url",
        "url": "https://github.com/selamy-labs/agent-skills.git",
        "ref": ref,
        "sha": sha,
    }


def _seed_skill_repo(root: Path) -> str:
    _init_git(root)
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude").mkdir(parents=True)
    (root / "skills" / "alpha-check").mkdir(parents=True)
    (root / "skills" / "alpha-check" / "SKILL.md").write_text(
        "---\nname: alpha-check\ndescription: Check alpha invariants cleanly.\n---\n# Alpha\nBody.\n",
        encoding="utf-8",
    )
    (root / "skills" / "beta-script" / "scripts").mkdir(parents=True)
    (root / "skills" / "beta-script" / "tests").mkdir(parents=True)
    (root / "skills" / "beta-script" / "SKILL.md").write_text(
        "---\nname: beta-script\ndescription: Run beta check script.\n---\n# Beta\nBody.\n",
        encoding="utf-8",
    )
    (root / "skills" / "beta-script" / "scripts" / "check.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    (root / "skills" / "beta-script" / "tests" / "test_check.py").write_text("assert True\n", encoding="utf-8")
    (root / "ATTRIBUTION.md").write_text(
        "# Attribution\n\n## external-org/toolkit (MIT)\n\n"
        "Source: https://github.com/external-org/toolkit\n\n"
        "- `alpha-check` — from upstream `alpha-upstream`\n",
        encoding="utf-8",
    )
    (root / "plugin.json").write_text(
        json.dumps(
            {
                "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                "name": "selamy-agent-skills",
                "version": DEV_VERSION,
                "description": "Demo skills.",
                "author": {"name": "Selamy Labs"},
                "license": "MIT",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "apm.yml").write_text(
        f"name: selamy-agent-skills\nversion: {DEV_VERSION}\ndescription: Demo skills.\n"
        "author: Selamy Labs\nlicense: MIT\nincludes: auto\ndependencies:\n  apm: []\n  mcp: []\n",
        encoding="utf-8",
    )
    (root / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "selamy-labs",
                "owner": {"name": "Selamy Labs"},
                "version": DEV_VERSION,
                "plugins": [
                    {
                        "name": "selamy-agent-skills",
                        "source": "./",
                        "version": DEV_VERSION,
                        "description": "Demo skills.",
                    },
                    {
                        "name": "selamy-skills",
                        "source": "./",
                        "version": DEV_VERSION,
                        "description": "Deprecated compatibility alias for selamy-agent-skills.",
                    },
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (root / ".claude" / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"selamy-agent-skills@selamy-labs": True}}, indent=2) + "\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text(f"# Demo\n\n{CATALOG_BEGIN}\n{CATALOG_END}\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feat: add initial skills"], cwd=root, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def _slim_repo(root: Path, base_commit: str) -> dict[str, Any]:
    doc = generate_lockfile_from_commit(root, base_commit)
    (root / LOCKFILE_NAME).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    shutil.rmtree(root / "skills")
    mp_path = root / ".claude-plugin" / "marketplace.json"
    mp = json.loads(mp_path.read_text(encoding="utf-8"))
    for plugin in mp["plugins"]:
        plugin["source"] = _pinned_url_source()
    mp_path.write_text(json.dumps(mp, indent=2) + "\n", encoding="utf-8")
    sync_generated_copies(root)
    return doc


def _make_fake_apm_packer(tmp_path: Path) -> Path:
    fake_apm = tmp_path / "fake-apm.py"
    fake_apm.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys, zipfile\n"
        "from pathlib import Path\n"
        "out_dir = Path(sys.argv[sys.argv.index('-o') + 1])\n"
        "cwd = Path.cwd()\n"
        "plugin = json.loads((cwd / 'plugin.json').read_text(encoding='utf-8'))\n"
        "name, ver = plugin['name'], plugin['version']\n"
        "out_dir.mkdir(parents=True, exist_ok=True)\n"
        "zpath = out_dir / f'{name}-{ver}.zip'\n"
        "with zipfile.ZipFile(zpath, 'w') as zf:\n"
        "    for p in sorted(cwd.rglob('*')):\n"
        "        if p.is_file() and not p.is_symlink():\n"
        "            rel = p.relative_to(cwd).as_posix()\n"
        "            if rel in ('plugin.json', 'README.md', 'LICENSE') or rel.startswith('skills/'):\n"
        "                zf.write(p, f'{name}-{ver}/{rel}')\n",
        encoding="utf-8",
    )
    fake_apm.chmod(0o755)
    return fake_apm


def _sample_valid_entry() -> dict[str, Any]:
    files_map = {"SKILL.md": sha256_bytes(b"hello")}
    return {
        "name": "sample-skill",
        "repo": "selamy-labs/agent-skills",
        "commit": VALID_SHA,
        "path": "skills/sample-skill",
        "content_sha256": aggregate_files_sha256(files_map),
        "files": [{"path": "SKILL.md", "sha256": files_map["SKILL.md"]}],
        "description": "Sample skill description.",
        "author": "Selamy Labs",
        "license": "MIT",
        "kind": "written guide",
        "adapted_from": None,
    }


@pytest.mark.parametrize(
    ("repo", "expected"),
    [
        ("selamy-labs/agent-skills", True),
        ("softaworks/agent-toolkit", True),
        ("selamy-labs/internal-agent-skills", False),
        ("git@github.com:selamy-labs/agent-skills.git", False),
        ("file:///tmp/repo", False),
        ("../outside", False),
        ("not-a-slug", False),
    ],
)
def test_is_public_github_repo(repo: str, expected: bool) -> None:
    # Act
    actual = is_public_github_repo(repo)
    # Assert
    assert actual is expected


def test_aggregate_files_sha256_is_order_independent() -> None:
    # Arrange
    first = {"b.txt": "1" * 64, "a.txt": "2" * 64, "c/d.txt": "3" * 64}
    second = {"c/d.txt": "3" * 64, "a.txt": "2" * 64, "b.txt": "1" * 64}
    # Act
    digest_a = aggregate_files_sha256(first)
    digest_b = aggregate_files_sha256(second)
    # Assert
    assert digest_a == digest_b
    assert len(digest_a) == 64


@pytest.mark.parametrize(
    ("mutation", "expected_error", "forbidden_leak"),
    [
        ({"repo": "selamy-labs/internal-secret-repo"}, "public GitHub owner/repo", "internal-secret-repo"),
        ({"commit": "1234567"}, "40-char lowercase hex", "1234567"),
        ({"path": "../escape"}, "clean relative path", "../escape"),
        ({"kind": "unknown-kind"}, "kind must be one of", "unknown-kind"),
        ({"content_sha256": "0" * 64}, "does not match aggregate", ""),
        ({"files": [{"path": "README.md", "sha256": VALID_DIGEST}]}, "must contain 'SKILL.md'", ""),
        (
            {
                "files": [
                    {"path": "z.txt", "sha256": VALID_DIGEST},
                    {"path": "SKILL.md", "sha256": VALID_DIGEST},
                ]
            },
            "must be sorted by path",
            "",
        ),
        (
            {
                "files": [
                    {"path": "SKILL.md", "sha256": VALID_DIGEST},
                    {"path": "SKILL.md", "sha256": VALID_DIGEST},
                ]
            },
            "duplicates an earlier entry",
            "",
        ),
        (
            {"adapted_from": {"repo": "org/internal-private", "url": "http://x"}},
            "adapted_from.repo",
            "internal-private",
        ),
    ],
)
def test_validate_lockfile_data_rejects_invalid_entries_and_redacts_values(
    mutation: dict[str, Any],
    expected_error: str,
    forbidden_leak: str,
) -> None:
    # Arrange
    entry = _sample_valid_entry()
    entry.update(mutation)
    doc = {"schema_version": 1, "skills": [entry]}
    # Act
    errors = validate_lockfile_data(doc)
    # Assert
    assert any(expected_error in err for err in errors), errors
    if forbidden_leak:
        assert all(forbidden_leak not in err for err in errors)


def test_validate_lockfile_data_rejects_unsorted_and_duplicate_skills() -> None:
    # Arrange
    first = _sample_valid_entry()
    first["name"] = "zeta-skill"
    second = _sample_valid_entry()
    second["name"] = "alpha-skill"
    dup = _sample_valid_entry()
    dup["name"] = "alpha-skill"
    doc = {"schema_version": 1, "skills": [first, second, dup]}
    # Act
    errors = validate_lockfile_data(doc)
    # Assert
    assert any("duplicate skill pin" in err for err in errors)
    assert any("sorted by name" in err for err in errors)


def test_entry_files_to_map_roundtrips_and_rejects_malformed() -> None:
    # Arrange
    raw = [{"path": "SKILL.md", "sha256": VALID_DIGEST}]
    # Act / Assert
    assert entry_files_to_map(raw) == {"SKILL.md": VALID_DIGEST}
    with pytest.raises(ValueError, match="must be a list"):
        entry_files_to_map({"SKILL.md": VALID_DIGEST})
    with pytest.raises(ValueError, match="string 'path' and 'sha256'"):
        entry_files_to_map([{"path": "SKILL.md"}])


def test_generate_materialize_and_tamper_detection(tmp_path: Path) -> None:
    # Arrange
    base_commit = _seed_skill_repo(tmp_path)
    doc = _slim_repo(tmp_path, base_commit)
    # Act
    dest = tmp_path / "out-skills"
    materialized = materialize_skills(tmp_path, dest, allow_network=False)
    # Assert
    assert sorted(materialized) == ["alpha-check", "beta-script"]
    assert (dest / "alpha-check" / "SKILL.md").is_file()
    assert doc["skills"][0]["adapted_from"]["repo"] == "external-org/toolkit"
    assert doc["skills"][1]["kind"] == "wraps a tested script"

    # Tamper 1 byte in lockfile digest -> fail immediately
    tampered = json.loads((tmp_path / LOCKFILE_NAME).read_text(encoding="utf-8"))
    tampered["skills"][0]["files"][0]["sha256"] = "0" * 64
    tampered["skills"][0]["content_sha256"] = aggregate_files_sha256(entry_files_to_map(tampered["skills"][0]["files"]))
    (tmp_path / LOCKFILE_NAME).write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Content hash verification failed"):
        materialize_skills(tmp_path, tmp_path / "out-tampered", allow_network=False)


def test_materialize_rejects_overlap_on_untagged_commit_but_allows_override(tmp_path: Path) -> None:
    # Arrange
    base_commit = _seed_skill_repo(tmp_path)
    _slim_repo(tmp_path, base_commit)
    (tmp_path / "skills" / "alpha-check").mkdir(parents=True)
    (tmp_path / "skills" / "alpha-check" / "SKILL.md").write_text(
        "---\nname: alpha-check\ndescription: Check alpha invariants cleanly.\n---\n# Alpha\nBody.\n",
        encoding="utf-8",
    )
    # Act / Assert
    with pytest.raises(RuntimeError, match="cannot exist in both"):
        materialize_skills(tmp_path, tmp_path / "dest-fail", allow_network=False)
    result = materialize_skills(tmp_path, tmp_path / "dest-ok", allow_network=False, allow_on_disk_overlap=True)
    assert sorted(result) == ["alpha-check", "beta-script"]


def test_slim_main_marketplace_validation_and_release_tag_stamping(tmp_path: Path) -> None:
    # Arrange
    base_commit = _seed_skill_repo(tmp_path)
    _slim_repo(tmp_path, base_commit)
    # Act / Assert: valid slim main passes
    assert validate_marketplace_files(tmp_path) == []

    # Switching back to "./" on slim main must fail
    mp_path = tmp_path / ".claude-plugin" / "marketplace.json"
    mp = json.loads(mp_path.read_text(encoding="utf-8"))
    mp["plugins"][0]["source"] = "./"
    mp_path.write_text(json.dumps(mp, indent=2) + "\n", encoding="utf-8")
    errs = validate_marketplace_files(tmp_path)
    assert any("source './' loads 0 skills on slim main" in err for err in errs), errs

    # Mismatched alias source on slim main must fail
    mp["plugins"][0]["source"] = _pinned_url_source(ref="v0.83.0")
    mp["plugins"][1]["source"] = _pinned_url_source(ref="v0.82.0")
    mp_path.write_text(json.dumps(mp, indent=2) + "\n", encoding="utf-8")
    errs_alias = validate_marketplace_files(tmp_path)
    assert any("must share the canonical plugin's pinned release-tag source" in err for err in errs_alias), errs_alias

    # Build with --stamp-manifests --materialize-skills stamps "./" and materializes skills/
    mp["plugins"][1]["source"] = _pinned_url_source(ref="v0.83.0")
    mp_path.write_text(json.dumps(mp, indent=2) + "\n", encoding="utf-8")
    fake_apm = _make_fake_apm_packer(tmp_path)
    bundle, _, _, _ = build_apm_bundle.build_bundle(
        tmp_path,
        tmp_path / "dist",
        apm_bin=fake_apm,
        version="v0.84.0",
        stamp_manifests=True,
        materialize_into_repo=True,
    )
    assert bundle.is_file()
    assert (tmp_path / "dist" / "skills-index.json").is_file()
    assert (tmp_path / "skills" / "alpha-check" / "SKILL.md").is_file()
    stamped_mp = json.loads(mp_path.read_text(encoding="utf-8"))
    assert all(p["source"] == "./" and p["version"] == "0.84.0" for p in stamped_mp["plugins"])


def test_readme_catalog_and_links_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    base_commit = _seed_skill_repo(tmp_path)
    _slim_repo(tmp_path, base_commit)
    # Act
    rendered = render_skills_catalog(tmp_path)
    # Assert
    assert "**2 skills** (2 pinned, 0 local on main; 1 wrap a tested script, 1 written guides)." in rendered
    assert "adapted from [external-org/toolkit](https://github.com/external-org/toolkit) (MIT)" in rendered
    assert validate_readme_catalog(tmp_path) == []
    assert validate_readme_links(tmp_path, check_http=False) == []

    # HTTP link check handles 200 and 405->GET fallback
    class _FakeResp:
        def __init__(self, status: int) -> None:
            self.status = status

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    def _fake_urlopen(req: Any, timeout: int = 20) -> _FakeResp:
        if req.get_method() == "HEAD":
            raise urllib.error.HTTPError(req.full_url, 405, "Method Not Allowed", hdrs=None, fp=None)  # type: ignore[arg-type]
        return _FakeResp(200)

    monkeypatch.setattr("tools.generated_copies.urllib.request.urlopen", _fake_urlopen)
    assert validate_readme_links(tmp_path, check_http=True) == []


def test_bundle_parity_detects_exact_match_and_single_byte_diff(tmp_path: Path) -> None:
    # Arrange
    base_commit = _seed_skill_repo(tmp_path)
    _slim_repo(tmp_path, base_commit)
    fake_apm = _make_fake_apm_packer(tmp_path)
    # Act
    errors, file_count, skill_count = verify_bundle_parity.verify_parity(
        tmp_path,
        apm_bin=fake_apm,
        baseline_ref=base_commit,
    )
    # Assert
    assert errors == []
    assert file_count == 4
    assert skill_count == 2

    # 1-byte difference in baseline archive fails
    bundle_a = tmp_path / "a.zip"
    bundle_b = tmp_path / "b.zip"
    with zipfile.ZipFile(bundle_a, "w") as za, zipfile.ZipFile(bundle_b, "w") as zb:
        za.writestr("pkg/skills/demo/SKILL.md", b"hello\n")
        zb.writestr("pkg/skills/demo/SKILL.md", b"hellO\n")
    diff_errors, _, _ = verify_bundle_parity.compare_bundle_skills(bundle_a, bundle_b)
    assert any("Byte mismatch in skills/demo/SKILL.md" in err for err in diff_errors)

    # Published baseline checksum mismatch fails closed
    contents_file = tmp_path / "contents.sha256"
    digest = hashlib.sha256(b"hello\n").hexdigest()
    contents_file.write_text(f"{digest}  skills/demo/SKILL.md\n", encoding="utf-8")
    c_errors, _, _ = verify_bundle_parity.compare_bundle_against_contents(contents_file, bundle_b)
    assert any("Hash mismatch in skills/demo/SKILL.md" in err for err in c_errors)


def test_extract_tar_bytes_blocks_path_traversal_and_symlinks(tmp_path: Path) -> None:
    # Arrange
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo(name="../evil.txt")
        data = b"nope"
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    # Act / Assert
    with pytest.raises(RuntimeError, match="Refusing unsafe tar path"):
        _extract_tar_bytes(buf.getvalue(), tmp_path / "out")

    sym_buf = io.BytesIO()
    with tarfile.open(fileobj=sym_buf, mode="w:gz") as tf:
        sym = tarfile.TarInfo(name="skills/bad/link.md")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        tf.addfile(sym)
    with pytest.raises(RuntimeError, match="Refusing disallowed symlink"):
        _extract_tar_bytes(sym_buf.getvalue(), tmp_path / "out2")


def test_apm_policy_and_skill_semver_cover_lockfile(tmp_path: Path) -> None:
    # Arrange
    base_commit = _seed_skill_repo(tmp_path)
    _slim_repo(tmp_path, base_commit)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feat: slim main via lockfile"], cwd=tmp_path, check=True)
    # Act
    policy_errors = validate_apm_manifest(tmp_path)
    summary = classify_git_skill_changes(tmp_path, base_commit, "HEAD")
    texts = skill_texts_at_git_ref(tmp_path, "HEAD")
    # Assert
    assert policy_errors == []
    assert summary.removed == ()
    assert summary.added == ()
    assert summary.description_changed == ()
    assert sorted(texts) == ["alpha-check", "beta-script"]

    # Invalid JSON in skills.lock.json produces redacted error
    (tmp_path / LOCKFILE_NAME).write_text("{bad-secret-excerpt", encoding="utf-8")
    bad_errors = validate_apm_manifest(tmp_path)
    assert any("failed to parse JSON (JSONDecodeError)" in err for err in bad_errors)
    assert all("bad-secret-excerpt" not in err for err in bad_errors)


def test_real_repo_lockfile_and_materialized_cache() -> None:
    # Arrange / Act
    lock_doc = load_lockfile(REPO_ROOT)
    assert lock_doc is not None
    skills_dir = ensure_materialized_skills(REPO_ROOT, allow_network=False)
    skill_mds = sorted(skills_dir.glob("*/SKILL.md"))
    # Assert
    assert validate_lockfile_data(lock_doc) == []
    assert len(lock_doc["skills"]) == 111
    assert len(skill_mds) == 111
    assert all(entry["commit"] == "90c45b48242e425a48fcc04698a53bd407604f43" for entry in lock_doc["skills"])
    assert validate_generated_copies(REPO_ROOT) == []
    assert parse_attribution_file(REPO_ROOT / "ATTRIBUTION.md")
    files_map, agg = collect_skill_dir_hashes(skills_dir / "adaptive-estimation", skill_name="adaptive-estimation")
    assert "SKILL.md" in files_map and len(agg) == 64


def test_fetch_commit_paths_rejects_disallowed_network_and_non_public(tmp_path: Path) -> None:
    # Act / Assert
    with pytest.raises(RuntimeError, match="non-public or invalid repository"):
        _fetch_commit_paths(tmp_path, "selamy-labs/internal-repo", VALID_SHA, ["skills"], tmp_path, allow_network=False)
    with pytest.raises(RuntimeError, match="non-SHA"):
        _fetch_commit_paths(tmp_path, "selamy-labs/agent-skills", "main", ["skills"], tmp_path, allow_network=False)
    with pytest.raises(RuntimeError, match="network fetching is disabled"):
        _fetch_commit_paths(tmp_path, "external-org/public-repo", VALID_SHA, ["skills"], tmp_path, allow_network=False)


def test_validate_lockfile_data_structural_and_privacy_edges(tmp_path: Path) -> None:
    # Arrange / Act / Assert
    assert any("root must be a JSON object" in e for e in validate_lockfile_data([]))
    assert any("schema_version must be 1" in e for e in validate_lockfile_data({"schema_version": 2, "skills": []}))
    assert any("'skills' must be a list" in e for e in validate_lockfile_data({"schema_version": 1, "skills": {}}))
    assert any("must be a JSON object" in e for e in validate_lockfile_data({"schema_version": 1, "skills": ["bad"]}))

    bad_entry = _sample_valid_entry()
    bad_entry["name"] = ""
    bad_entry["description"] = ""
    bad_entry["files"] = ["not-a-dict"]
    bad_entry["adapted_from"] = "not-a-dict"
    errs = validate_lockfile_data({"schema_version": 1, "skills": [bad_entry]})
    assert any("name must be a non-empty string" in e for e in errs)
    assert any("description must be a non-empty string" in e for e in errs)
    assert any("files[0] must be an object" in e for e in errs)
    assert any("adapted_from must be an object or null" in e for e in errs)

    # load_lockfile handles missing and non-object JSON
    assert load_lockfile(tmp_path) is None
    (tmp_path / LOCKFILE_NAME).write_text("[]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="root must be a JSON object"):
        load_lockfile(tmp_path)


def test_collect_hashes_ignores_pycache_and_rejects_symlinks(tmp_path: Path) -> None:
    # Arrange
    skill_dir = tmp_path / "demo-skill"
    (skill_dir / "__pycache__").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: demo-skill\ndescription: Demo.\n---\n", encoding="utf-8")
    (skill_dir / "__pycache__" / "mod.pyc").write_bytes(b"pyc")
    # Act
    files_map, _ = collect_skill_dir_hashes(skill_dir)
    # Assert
    assert list(files_map) == ["SKILL.md"]

    (skill_dir / "evil-link").symlink_to(skill_dir / "SKILL.md")
    with pytest.raises(ValueError, match="disallowed symlink"):
        collect_skill_dir_hashes(skill_dir)


def test_mixed_pinned_and_local_skills_materialize_and_render_catalog(tmp_path: Path) -> None:
    # Arrange
    base_commit = _seed_skill_repo(tmp_path)
    _slim_repo(tmp_path, base_commit)
    local_dir = tmp_path / "skills" / "gamma-local"
    (local_dir / "scripts").mkdir(parents=True)
    (local_dir / "tests").mkdir(parents=True)
    (local_dir / "SKILL.md").write_text(
        "---\nname: gamma-local\ndescription: Local script-backed skill.\n---\nBody.\n",
        encoding="utf-8",
    )
    (local_dir / "scripts" / "run.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    (local_dir / "tests" / "test_run.py").write_text("assert True\n", encoding="utf-8")
    sync_generated_copies(tmp_path)
    # Act
    rendered = render_skills_catalog(tmp_path)
    materialized = materialize_skills(tmp_path, tmp_path / "mat", allow_network=False)
    # Assert
    assert "**3 skills** (2 pinned, 1 local on main; 2 wrap a tested script, 1 written guides)." in rendered
    assert "[`gamma-local`](skills/gamma-local/SKILL.md)" in rendered
    assert sorted(materialized) == ["alpha-check", "beta-script", "gamma-local"]
    assert validate_readme_catalog(tmp_path) == []


def test_readme_catalog_catches_drifted_description_and_broken_links(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    base_commit = _seed_skill_repo(tmp_path)
    _slim_repo(tmp_path, base_commit)
    doc = json.loads((tmp_path / LOCKFILE_NAME).read_text(encoding="utf-8"))
    doc["skills"][0]["description"] = "Stale description that does not match pinned SKILL.md."
    (tmp_path / LOCKFILE_NAME).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    sync_generated_copies(tmp_path)
    # Act
    drift_errors = validate_readme_catalog(tmp_path)
    # Assert
    assert any("description differs from pinned SKILL.md" in e for e in drift_errors), drift_errors

    # Broken local and missing git commit links are caught
    bad_readme = (
        f"# Demo\n\n{CATALOG_BEGIN}\n"
        "[`missing`](skills/does-not-exist/SKILL.md)\n"
        f"[`bad-blob`](https://github.com/selamy-labs/agent-skills/blob/{VALID_SHA}/skills/x/SKILL.md)\n"
        f"[`bad-commit`](https://github.com/selamy-labs/agent-skills/commit/{VALID_SHA})\n"
        f"{CATALOG_END}\n"
    )
    (tmp_path / "README.md").write_text(bad_readme, encoding="utf-8")
    link_errors = validate_readme_links(tmp_path, check_http=False)
    assert any("local link does not exist" in e for e in link_errors)
    assert any("link target missing in git object store" in e for e in link_errors)
    assert any("commit link missing in git object store" in e for e in link_errors)

    # HTTP 404 is reported when check_http=True
    def _fail_404(req: Any, timeout: int = 20) -> Any:
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", hdrs=None, fp=None)  # type: ignore[arg-type]

    monkeypatch.setattr("tools.generated_copies.urllib.request.urlopen", _fail_404)
    http_errors = validate_readme_links(tmp_path, check_http=True)
    assert any("HTTP 404" in e for e in http_errors)


def test_skill_texts_at_git_ref_uses_external_lockfile_description_fallback(tmp_path: Path) -> None:
    # Arrange
    _init_git(tmp_path)
    entry = _sample_valid_entry()
    entry["repo"] = "external-org/public-skills"
    (tmp_path / LOCKFILE_NAME).write_text(
        json.dumps({"schema_version": 1, "skills": [entry]}, indent=2) + "\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", LOCKFILE_NAME], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feat: add external pin"], cwd=tmp_path, check=True)
    # Act
    texts = skill_texts_at_git_ref(tmp_path, "HEAD")
    # Assert
    assert "sample-skill" in texts
    assert "Sample skill description." in texts["sample-skill"]


def test_generate_lockfile_rejects_unresolvable_commit(tmp_path: Path) -> None:
    # Arrange
    _init_git(tmp_path)
    # Act / Assert
    with pytest.raises(RuntimeError, match="Cannot resolve commit"):
        generate_lockfile_from_commit(tmp_path, "deadbeef" * 5)
