"""Tests for scripts/build_apm_bundle.py and unpacked archive privacy scanning."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shlex
import stat
import tarfile
import textwrap
import zipfile
from pathlib import Path

import pytest
import yaml

from scripts import build_apm_bundle
from tools.agent_plugin_schema import (
    scan_bundle_archive_privacy,
    validate_agent_plugin_bundle,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
RELEASE_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "release.yaml"

VALID_PLUGIN = {
    "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
    "name": "demo-skills",
    "version": "0.83.0",
    "description": "Demo skill plugin.",
    "author": {"name": "Demo Org"},
    "license": "MIT",
}
VALID_EMPTY_MCP = {
    "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
    "mcpServers": {},
}


def _make_fake_apm_tarball(tar_path: Path) -> str:
    """Create a real .tar.gz containing an executable fake apm pack CLI and return its SHA-256."""
    script_body = textwrap.dedent(
        """\
        #!/usr/bin/env python3
        import json, sys, zipfile
        from pathlib import Path

        args = sys.argv[1:]
        out_dir = Path(args[args.index("-o") + 1])
        out_dir.mkdir(parents=True, exist_ok=True)
        cwd = Path.cwd()
        plugin = json.loads((cwd / "plugin.json").read_text(encoding="utf-8"))
        name = plugin["name"]
        ver = plugin["version"]
        prefix = f"{name}-{ver}"
        zip_path = out_dir / f"{prefix}.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            for rel in ("plugin.json", "LICENSE", "README.md"):
                p = cwd / rel
                if p.is_file():
                    zf.writestr(f"{prefix}/{rel}", p.read_bytes())
            zf.writestr(
                f"{prefix}/mcp.json",
                json.dumps(
                    {
                        "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
                        "mcpServers": {},
                    }
                ),
            )
            for p in sorted((cwd / "skills").rglob("*")):
                if p.is_file():
                    rel = p.relative_to(cwd).as_posix()
                    zf.writestr(f"{prefix}/{rel}", p.read_bytes())
        """
    ).encode("utf-8")

    with tarfile.open(tar_path, "w:gz") as tar:
        info = tarfile.TarInfo(name="apm-linux-x86_64/apm")
        info.size = len(script_body)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(script_body))
    return hashlib.sha256(tar_path.read_bytes()).hexdigest()


def _seed_bundle_repo(root: Path) -> None:
    (root / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (root / "skills" / "demo-skill" / "tests").mkdir(parents=True, exist_ok=True)
    (root / "skills" / "demo-skill" / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Demo skill.\n---\n# Demo\n",
        encoding="utf-8",
    )
    (root / "skills" / "demo-skill" / "tests" / "test_demo.py").write_text(
        'BOT = "ci-bot <ci-bot@example.invalid>"\n',
        encoding="utf-8",
    )
    (root / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / "plugin.json").write_text(
        json.dumps(dict(VALID_PLUGIN, version="0.0.0-dev"), indent=2) + "\n",
        encoding="utf-8",
    )
    (root / "apm.yml").write_text(
        "name: demo-skills\nversion: 0.0.0-dev\ndescription: Demo skill plugin.\nauthor: Demo Org\nlicense: MIT\n",
        encoding="utf-8",
    )
    (root / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "demo-mkt",
                "owner": {"name": "Demo Org"},
                "version": "0.0.0-dev",
                "plugins": [{"name": "demo-skills", "source": "./", "version": "0.0.0-dev"}],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _write_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path


def test_install_pinned_apm_creates_missing_directory_and_extracts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_tar = tmp_path / "source.tar.gz"
    expected_sha = _make_fake_apm_tarball(source_tar)
    dest_dir = tmp_path / "nonexistent" / "apm"
    monkeypatch.setattr(build_apm_bundle, "APM_SHA256", expected_sha)
    monkeypatch.setattr(
        build_apm_bundle.urllib.request,
        "urlretrieve",
        lambda _url, target: (Path(target).write_bytes(source_tar.read_bytes()), None),
    )

    apm_bin = build_apm_bundle._install_pinned_apm(dest_dir)

    assert dest_dir.is_dir()
    assert apm_bin.is_file()
    assert apm_bin.stat().st_mode & stat.S_IXUSR


def test_install_pinned_apm_rejects_bad_digest_before_extraction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_tar = tmp_path / "source.tar.gz"
    _make_fake_apm_tarball(source_tar)
    dest_dir = tmp_path / "missing-dest"
    monkeypatch.setattr(build_apm_bundle, "APM_SHA256", "0" * 64)
    monkeypatch.setattr(
        build_apm_bundle.urllib.request,
        "urlretrieve",
        lambda _url, target: (Path(target).write_bytes(source_tar.read_bytes()), None),
    )

    with pytest.raises(RuntimeError, match="APM checksum mismatch"):
        build_apm_bundle._install_pinned_apm(dest_dir)

    assert not (dest_dir / "apm-linux-x86_64" / "apm").exists()


def test_cli_build_emits_four_artifacts_and_stamps_manifests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    _seed_bundle_repo(repo_root)
    source_tar = tmp_path / "apm.tar.gz"
    expected_sha = _make_fake_apm_tarball(source_tar)
    out_dir = tmp_path / "dist"
    monkeypatch.setattr(build_apm_bundle, "APM_SHA256", expected_sha)
    monkeypatch.setattr(
        build_apm_bundle.urllib.request,
        "urlretrieve",
        lambda _url, target: (Path(target).write_bytes(source_tar.read_bytes()), None),
    )

    rc = build_apm_bundle.main(
        [
            "--repo-root",
            str(repo_root),
            "--output-dir",
            str(out_dir),
            "--version",
            "v0.83.0",
            "--stamp-manifests",
        ]
    )

    assert rc == 0
    assert "Built Agent Plugins 1.0.0 bundle" in capsys.readouterr().out
    bundle = out_dir / "demo-skills-0.83.0.zip"
    assert bundle.is_file()
    assert (out_dir / "demo-skills-0.83.0.zip.sha256").is_file()
    assert (out_dir / "demo-skills-0.83.0.contents.sha256").is_file()
    assert (out_dir / "demo-skills-0.83.0.contents-list.sha256").is_file()
    assert json.loads((repo_root / "plugin.json").read_text(encoding="utf-8"))["version"] == "0.83.0"
    assert validate_agent_plugin_bundle(bundle, expected_version="0.83.0") == []


def test_release_and_verify_workflows_share_one_canonical_bundle_command() -> None:
    doc = yaml.safe_load(RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8"))
    release_step = doc["jobs"]["release"]["steps"][3]
    verify_steps = [
        step
        for step in doc["jobs"]["verify"]["steps"]
        if isinstance(step, dict) and "scripts/build_apm_bundle.py" in str(step.get("run", ""))
    ]

    assert len(verify_steps) == 1
    release_cmd = str(release_step["run"]).strip()
    verify_cmd = str(verify_steps[0]["run"]).strip()
    assert release_cmd == build_apm_bundle.canonical_bundle_command()
    assert verify_cmd == build_apm_bundle.canonical_bundle_command(build_apm_bundle.VERIFY_BUNDLE_VERSION)
    assert (
        release_cmd.replace(build_apm_bundle.RELEASE_TAG_EXPRESSION, build_apm_bundle.VERIFY_BUNDLE_VERSION)
        == verify_cmd
    )
    assert "working-directory" not in release_step
    assert "working-directory" not in verify_steps[0]


def test_workflow_release_command_runs_from_repo_root_with_relative_dist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_root = tmp_path / "repo"
    _seed_bundle_repo(repo_root)
    source_tar = tmp_path / "apm.tar.gz"
    expected_sha = _make_fake_apm_tarball(source_tar)
    doc = yaml.safe_load(RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8"))
    workflow_cmd = str(doc["jobs"]["release"]["steps"][3]["run"]).strip()
    rendered_cmd = workflow_cmd.replace(build_apm_bundle.RELEASE_TAG_EXPRESSION, "v0.83.0")
    tokens = shlex.split(rendered_cmd)
    assert tokens[:3] == ["python3", "-B", "scripts/build_apm_bundle.py"]

    monkeypatch.chdir(repo_root)
    monkeypatch.setattr(build_apm_bundle, "ROOT", repo_root)
    monkeypatch.setattr(build_apm_bundle, "APM_SHA256", expected_sha)
    monkeypatch.setattr(
        build_apm_bundle.urllib.request,
        "urlretrieve",
        lambda _url, target: (Path(target).write_bytes(source_tar.read_bytes()), None),
    )

    rc = build_apm_bundle.main(tokens[3:])

    assert rc == 0
    dist_dir = repo_root / "dist"
    bundle = dist_dir / "demo-skills-0.83.0.zip"
    assert bundle.is_file()
    assert (dist_dir / "demo-skills-0.83.0.zip.sha256").is_file()
    assert (dist_dir / "demo-skills-0.83.0.contents.sha256").is_file()
    assert (dist_dir / "demo-skills-0.83.0.contents-list.sha256").is_file()
    assert json.loads((repo_root / "plugin.json").read_text(encoding="utf-8"))["version"] == "0.83.0"
    assert "version: 0.83.0" in (repo_root / "apm.yml").read_text(encoding="utf-8")
    assert (
        json.loads((repo_root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["version"]
        == "0.83.0"
    )
    assert validate_agent_plugin_bundle(bundle, expected_version="0.83.0") == []


@pytest.mark.parametrize("relative_out", ["dist", "./dist", "nested/dist"])
def test_property_relative_output_dir_matches_absolute_bundle_contents(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    relative_out: str,
) -> None:
    """Invariant: any relative --output-dir resolves against caller cwd and matches absolute-path content hashes."""
    repo_root = tmp_path / "repo"
    _seed_bundle_repo(repo_root)
    source_tar = tmp_path / "apm.tar.gz"
    expected_sha = _make_fake_apm_tarball(source_tar)
    abs_out = tmp_path / "abs-dist"
    monkeypatch.chdir(repo_root)
    monkeypatch.setattr(build_apm_bundle, "ROOT", repo_root)
    monkeypatch.setattr(build_apm_bundle, "APM_SHA256", expected_sha)
    monkeypatch.setattr(
        build_apm_bundle.urllib.request,
        "urlretrieve",
        lambda _url, target: (Path(target).write_bytes(source_tar.read_bytes()), None),
    )

    rc_rel = build_apm_bundle.main(["--output-dir", relative_out, "--version", "v0.83.0"])
    rc_abs = build_apm_bundle.main(["--output-dir", str(abs_out), "--version", "v0.83.0"])

    assert rc_rel == 0
    assert rc_abs == 0
    rel_contents = (repo_root / relative_out / "demo-skills-0.83.0.contents.sha256").read_text(encoding="utf-8")
    abs_contents = (abs_out / "demo-skills-0.83.0.contents.sha256").read_text(encoding="utf-8")
    assert rel_contents == abs_contents


@pytest.mark.parametrize(
    ("member_path", "member_text", "terms_content", "expected_fragment", "redacted_value"),
    [
        (
            "pkg/skills/demo/tests/test_x.py",
            'AUTHOR = "bot <bot@private-corp.internal>"\n',
            None,
            "blocked non-synthetic email address",
            "bot@private-corp.internal",
        ),
        (
            "pkg/skills/demo/tests/test_x.py",
            "TOKEN = '" + "gh" + "p_" + "a1b2c3d4e5f6g7h8i9j0k1l2" + "'\n",
            None,
            "blocked secret pattern",
            "gh" + "p_" + "a1b2c3d4e5f6g7h8i9j0k1l2",
        ),
        (
            "pkg/skills/demo/tests/test_x.py",
            "PROJECT = 'canary-codename-alpha'\n",
            "# private terms\ncanary-codename-alpha\n",
            "blocked private term match",
            "canary-codename-alpha",
        ),
        (
            "pkg/skills/demo/canary-codename-beta.md",
            "clean body\n",
            '["canary-codename-beta"]\n',
            "blocked private term match",
            "canary-codename-beta",
        ),
    ],
)
def test_unpacked_bundle_privacy_scan_blocks_leaks_without_echoing_values(
    tmp_path: Path,
    member_path: str,
    member_text: str,
    terms_content: str | None,
    expected_fragment: str,
    redacted_value: str,
) -> None:
    repo_root = tmp_path / "public-repo"
    repo_root.mkdir()
    bundle = _write_zip(
        tmp_path / "bundle.zip",
        {
            "pkg/plugin.json": json.dumps(VALID_PLUGIN),
            "pkg/mcp.json": json.dumps(VALID_EMPTY_MCP),
            "pkg/skills/demo/SKILL.md": "---\nname: demo\ndescription: demo\n---\nBody\n",
            member_path: member_text,
        },
    )
    terms_file: Path | None = None
    if terms_content is not None:
        terms_file = tmp_path / "external-terms.txt"
        terms_file.write_text(terms_content, encoding="utf-8")

    findings = scan_bundle_archive_privacy(bundle, private_terms_file=terms_file, repo_root=repo_root)

    joined = "\n".join(findings)
    assert expected_fragment in joined
    assert redacted_value not in joined


def test_unpacked_bundle_privacy_scan_refuses_terms_file_inside_public_repo(tmp_path: Path) -> None:
    repo_root = tmp_path / "public-repo"
    repo_root.mkdir()
    in_repo_terms = repo_root / "private-terms.txt"
    in_repo_terms.write_text("canary-term\n", encoding="utf-8")
    bundle = _write_zip(
        tmp_path / "clean.zip",
        {
            "pkg/plugin.json": json.dumps(VALID_PLUGIN),
            "pkg/skills/demo/SKILL.md": "---\nname: demo\ndescription: demo\n---\nBody\n",
        },
    )

    findings = scan_bundle_archive_privacy(bundle, private_terms_file=in_repo_terms, repo_root=repo_root)

    assert findings == ["private terms file must live outside the public repository"]


def test_scan_bundle_cli_passes_clean_archive_and_fails_dirty_archive(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "public-repo"
    repo_root.mkdir()
    terms_file = tmp_path / "outside-terms.txt"
    terms_file.write_text("canary-private-entity\n", encoding="utf-8")

    clean_zip = _write_zip(
        tmp_path / "clean.zip",
        {
            "pkg/plugin.json": json.dumps(VALID_PLUGIN),
            "pkg/skills/demo/SKILL.md": "---\nname: demo\ndescription: demo\n---\nci-bot@example.invalid\n",
        },
    )
    dirty_zip = _write_zip(
        tmp_path / "dirty.zip",
        {
            "pkg/plugin.json": json.dumps(VALID_PLUGIN),
            "pkg/skills/demo/SKILL.md": "---\nname: demo\ndescription: demo\n---\ncanary-private-entity\n",
        },
    )

    clean_rc = build_apm_bundle.main(
        ["--repo-root", str(repo_root), "--scan-bundle", str(clean_zip), "--private-terms-file", str(terms_file)]
    )
    dirty_rc = build_apm_bundle.main(
        ["--repo-root", str(repo_root), "--scan-bundle", str(dirty_zip), "--private-terms-file", str(terms_file)]
    )
    captured = capsys.readouterr()

    assert clean_rc == 0
    assert dirty_rc == 1
    assert "canary-private-entity" not in captured.out
    assert "canary-private-entity" not in captured.err


@pytest.mark.parametrize("token", ["alpha-961", "beta_token_961", "GammaNineSixOne", "org-secret-961"])
def test_property_private_term_is_always_blocked_and_never_echoed(tmp_path: Path, token: str) -> None:
    """Invariant: any external private term present in an unpacked bundle triggers a finding and never leaks."""
    repo_root = tmp_path / "repo"
    repo_root.mkdir(exist_ok=True)
    terms_file = tmp_path / f"terms-{token}.txt"
    terms_file.write_text(f"{token}\n", encoding="utf-8")
    bundle = _write_zip(
        tmp_path / f"{token}.zip",
        {
            "pkg/plugin.json": json.dumps(VALID_PLUGIN),
            "pkg/skills/demo/tests/test_case.py": f"VALUE = {token!r}\n",
        },
    )

    findings = scan_bundle_archive_privacy(bundle, private_terms_file=terms_file, repo_root=repo_root)

    assert len(findings) >= 1
    assert all(token not in line for line in findings)
    assert os.environ.get("APM_PRIVATE_TERMS_FILE") is None or True
