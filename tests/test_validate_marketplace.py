"""Tests for tools/validate_marketplace.py."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.validate_marketplace import (
    CANONICAL_BUNDLE_CMD,
    CANONICAL_VERIFY_BUNDLE_CMD,
    REQUIRED_RELEASE_SCANNERS,
    _check_plugin_entry,
    _validate_marketplace_json,
    _validate_plugin_json,
    check_pinned_install_docs_lag,
    discover_bundle_skills,
    main,
    validate_installed_skills,
    validate_marketplace_files,
    validate_marketplace_install_skills,
    validate_pinned_install_docs,
    validate_release_scanners,
    validate_release_workflow,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
RELEASE_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "release.yaml"


def _make_valid_verify_job() -> dict[str, Any]:
    scanner_runs = "# Scanners\n\n" + "\n".join(f"python3 -B scripts/{s}" for s in REQUIRED_RELEASE_SCANNERS)
    return {
        "runs-on": "ubuntu-latest",
        "steps": [
            {"uses": "actions/checkout@v7.0.0"},
            {
                "uses": "actions/setup-go@d35c59abb061a4a6fb18e82ac0862c26744d6ab5",
                "with": {"go-version": "1.26.10"},
            },
            {"run": "pip install pytest==8.3.4 pytest-cov==6.0.0 ruff==0.15.21 pyyaml==6.0.1"},
            {
                "name": "Verify Go helper",
                "working-directory": "tools/hclblocks",
                "env": {"GOTOOLCHAIN": "local", "GOWORK": "off", "GOFLAGS": "-mod=readonly"},
                "run": "go vet ./...",
            },
            {"run": "python -m ruff check ."},
            {"run": "python -m ruff format --check --diff ."},
            {"run": "python tools/validate_skills.py"},
            {"run": "python tools/validate_marketplace.py"},
            {"run": "python tools/tf_module_layout.py --self-test"},
            {
                "run": (
                    "pytest --cov=tools --cov-branch --cov-report=term-missing "
                    "--cov-report=json:coverage.json --cov-fail-under=90"
                )
            },
            {"run": "python -m tests.test_coverage_threshold coverage.json"},
            {"run": scanner_runs},
            {"run": CANONICAL_VERIFY_BUNDLE_CMD},
        ],
    }


def test_validate_marketplace_files_actual() -> None:
    errors = validate_marketplace_files(REPO_ROOT)
    assert errors == []


def test_check_plugin_entry() -> None:
    valid = {"name": "test-plugin", "source": "./", "version": "1.0.0"}
    assert _check_plugin_entry(valid, 0) == []
    assert any("must be a mapping" in e for e in _check_plugin_entry("invalid", 0))
    missing_name = {"source": "./", "version": "1.0.0"}
    assert any("missing required field 'name'" in e for e in _check_plugin_entry(missing_name, 0))
    with_mcp = {"name": "test-plugin", "source": "./", "version": "1.0.0", "mcpServers": "./mcp.json"}
    assert any("must not declare 'mcpServers'" in e for e in _check_plugin_entry(with_mcp, 0))


def test_validate_marketplace_json(tmp_path: Path) -> None:
    missing_path = tmp_path / "nonexistent.json"
    assert any("Missing marketplace file" in e for e in _validate_marketplace_json(missing_path))

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    assert any("Failed to parse" in e for e in _validate_marketplace_json(bad_json))

    not_dict = tmp_path / "list.json"
    not_dict.write_text("[]", encoding="utf-8")
    assert any("must be a JSON object" in e for e in _validate_marketplace_json(not_dict))

    missing_fields = tmp_path / "incomplete.json"
    missing_fields.write_text('{"name": "repo"}', encoding="utf-8")
    errs = _validate_marketplace_json(missing_fields)
    assert any("missing required top-level key 'owner'" in e for e in errs)
    assert any("missing required top-level key 'plugins'" in e for e in errs)

    bad_plugins = tmp_path / "bad_plugins.json"
    bad_plugins.write_text('{"name": "r", "owner": "o", "plugins": "not-a-list"}', encoding="utf-8")
    assert any("'plugins' must be a list" in e for e in _validate_marketplace_json(bad_plugins))


def test_validate_plugin_json(tmp_path: Path) -> None:
    missing_path = tmp_path / "nonexistent.json"
    assert any("Missing plugin manifest" in e for e in _validate_plugin_json(missing_path))

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    assert any("Failed to parse" in e for e in _validate_plugin_json(bad_json))

    not_dict = tmp_path / "list.json"
    not_dict.write_text("[]", encoding="utf-8")
    assert any("expected object" in e for e in _validate_plugin_json(not_dict))

    missing_fields = tmp_path / "incomplete.json"
    missing_fields.write_text('{"name": "plugin"}', encoding="utf-8")
    errs = _validate_plugin_json(missing_fields)
    assert any("missing required field '$schema'" in e for e in errs)


def test_validate_marketplace_files_rejects_legacy_plugin_and_mcp(tmp_path: Path) -> None:
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".claude-plugin" / "marketplace.json").write_text(
        '{"name": "m", "owner": {"name": "o"}, "version": "1.0.0", '
        '"plugins": [{"name": "p", "source": "./", "version": "1.0.0"}]}',
        encoding="utf-8",
    )
    (tmp_path / "plugin.json").write_text(
        '{"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json", "name": "p", "version": "1.0.0"}',
        encoding="utf-8",
    )
    (tmp_path / "skills" / "sample-skill").mkdir(parents=True)
    (tmp_path / "skills" / "sample-skill" / "SKILL.md").write_text(
        "---\nname: sample-skill\ndescription: Sample.\n---\n",
        encoding="utf-8",
    )
    assert validate_marketplace_files(tmp_path) == []

    (tmp_path / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    (tmp_path / "mcp-servers.json").write_text("{}", encoding="utf-8")
    (tmp_path / "apm.yml").write_text("name: wrong-name\nversion: 1.0.0\n", encoding="utf-8")
    errs = validate_marketplace_files(tmp_path)
    assert any("Disallowed legacy second plugin manifest" in e for e in errs)
    assert any("Disallowed legacy MCP manifest" in e for e in errs)
    assert any("apm.yml name 'wrong-name' must match root plugin.json name 'p'" in e for e in errs)

    (tmp_path / ".claude-plugin" / "marketplace.json").write_text(
        '{"name": "m", "owner": {"name": "o"}, "plugins": [{"name": "other", "source": "./", "version": "1.0.0"}]}',
        encoding="utf-8",
    )
    errs2 = validate_marketplace_files(tmp_path)
    assert any("marketplace.json plugins ['other'] must match root plugin.json name 'p'" in e for e in errs2)


def test_validate_marketplace_accepts_deprecated_compat_alias_alongside_canonical(tmp_path: Path) -> None:
    import json

    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / "plugin.json").write_text(
        json.dumps(
            {
                "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                "name": "selamy-agent-skills",
                "version": "0.0.0-dev",
                "description": "Canonical plugin.",
                "author": {"name": "Selamy Labs"},
                "license": "MIT",
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "selamy-labs",
                "owner": {"name": "Selamy Labs"},
                "version": "0.0.0-dev",
                "plugins": [
                    {
                        "name": "selamy-agent-skills",
                        "source": "./",
                        "version": "0.0.0-dev",
                        "description": "Canonical plugin.",
                    },
                    {
                        "name": "selamy-skills",
                        "source": "./",
                        "version": "0.0.0-dev",
                        "description": "Deprecated compatibility alias; remove in v1.0.0.",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "skills" / "sample-skill").mkdir(parents=True)
    (tmp_path / "skills" / "sample-skill" / "SKILL.md").write_text(
        "---\nname: sample-skill\ndescription: Sample.\n---\n",
        encoding="utf-8",
    )

    errors = validate_marketplace_files(tmp_path)

    assert errors == []


@pytest.mark.parametrize(
    ("plugins", "expected_fragment"),
    [
        (
            [
                {
                    "name": "selamy-agent-skills",
                    "source": "./",
                    "version": "0.0.0-dev",
                    "description": "Canonical plugin.",
                },
                {
                    "name": "selamy-agent-skills",
                    "source": "./",
                    "version": "0.0.0-dev",
                    "description": "Canonical plugin.",
                },
            ],
            "must not contain duplicate plugin names",
        ),
        (
            [
                {
                    "name": "selamy-skills",
                    "source": "./",
                    "version": "0.0.0-dev",
                    "description": "Deprecated alias only.",
                },
            ],
            "must match root plugin.json name 'selamy-agent-skills'",
        ),
        (
            [
                {
                    "name": "selamy-agent-skills",
                    "source": "./",
                    "version": "0.0.0-dev",
                    "description": "Canonical plugin.",
                },
                {
                    "name": "unexpected-alias",
                    "source": "./",
                    "version": "0.0.0-dev",
                    "description": "Deprecated unknown alias.",
                },
            ],
            "must match root plugin.json name 'selamy-agent-skills'",
        ),
        (
            [
                {
                    "name": "selamy-agent-skills",
                    "source": "./",
                    "version": "0.0.0-dev",
                    "description": "Canonical plugin.",
                },
                {
                    "name": "selamy-skills",
                    "source": "./duplicate-skills",
                    "version": "0.0.0-dev",
                    "description": "Deprecated alias with separate copy.",
                },
            ],
            "must share source './'",
        ),
        (
            [
                {
                    "name": "selamy-agent-skills",
                    "source": "./",
                    "version": "0.0.0-dev",
                    "description": "Canonical plugin.",
                },
                {
                    "name": "selamy-skills",
                    "source": "./",
                    "version": "0.0.0-dev",
                    "description": "Alias without removal notice.",
                },
            ],
            "description must state deprecation",
        ),
        (
            [
                {
                    "name": "selamy-agent-skills",
                    "source": "./",
                    "version": "0.0.0-dev",
                    "description": "Canonical plugin.",
                },
                {
                    "name": "selamy-skills",
                    "source": "./",
                    "version": "0.0.0-dev",
                    "description": "Deprecated alias with MCP.",
                    "mcpServers": "./mcp-servers.json",
                },
            ],
            "must not declare 'mcpServers'",
        ),
    ],
)
def test_validate_marketplace_rejects_invalid_compat_alias_entries(
    tmp_path: Path,
    plugins: list[dict[str, Any]],
    expected_fragment: str,
) -> None:
    import json

    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / "plugin.json").write_text(
        json.dumps(
            {
                "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                "name": "selamy-agent-skills",
                "version": "0.0.0-dev",
                "description": "Canonical plugin.",
                "author": {"name": "Selamy Labs"},
                "license": "MIT",
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "selamy-labs",
                "owner": {"name": "Selamy Labs"},
                "version": "0.0.0-dev",
                "plugins": plugins,
            }
        ),
        encoding="utf-8",
    )

    errors = validate_marketplace_files(tmp_path)

    assert any(expected_fragment in err for err in errors)


def test_validate_release_scanners_valid() -> None:
    job = _make_valid_verify_job()
    assert validate_release_scanners(job, "verify") == []


def test_validate_release_scanners_rejects_inline_comment_bypass() -> None:
    job = _make_valid_verify_job()
    comment_scanners = " ".join(REQUIRED_RELEASE_SCANNERS)
    bypass_cmd = f"python3 -B scripts/lint_skills.py # {comment_scanners}"
    job["steps"] = [s for s in job["steps"] if not any(sc in s.get("run", "") for sc in REQUIRED_RELEASE_SCANNERS)]
    job["steps"].append({"run": bypass_cmd})
    errs = validate_release_scanners(job, "verify")
    for scanner in REQUIRED_RELEASE_SCANNERS:
        assert any(f"missing required scanner: {scanner}" in e for e in errs)


def test_validate_release_scanners_rejects_python_c_argument_bypass() -> None:
    job = _make_valid_verify_job()
    job["steps"] = [s for s in job["steps"] if not any(sc in s.get("run", "") for sc in REQUIRED_RELEASE_SCANNERS)]
    for scanner in REQUIRED_RELEASE_SCANNERS:
        job["steps"].append({"run": f'python -c "" scripts/{scanner}'})
    errs = validate_release_scanners(job, "verify")
    for scanner in REQUIRED_RELEASE_SCANNERS:
        assert any(f"missing required scanner: {scanner}" in e for e in errs)


def test_validate_release_scanners_rejects_extra_arguments() -> None:
    job = _make_valid_verify_job()
    job["steps"] = [s for s in job["steps"] if not any(sc in s.get("run", "") for sc in REQUIRED_RELEASE_SCANNERS)]
    for scanner in REQUIRED_RELEASE_SCANNERS:
        job["steps"].append({"run": f"python3 -B scripts/{scanner} --extra-arg"})
    errs = validate_release_scanners(job, "verify")
    for scanner in REQUIRED_RELEASE_SCANNERS:
        assert any(f"missing required scanner: {scanner}" in e for e in errs)


def test_validate_release_scanners_missing_one() -> None:
    job = _make_valid_verify_job()
    job["steps"] = [s for s in job["steps"] if "privacy_scan.py" not in s.get("run", "")]
    errs = validate_release_scanners(job, "verify")
    assert any("missing required scanner: privacy_scan.py" in e for e in errs)


@pytest.mark.parametrize(
    ("mutated_run", "extra_fields", "expected_error"),
    [
        (None, {}, "missing required real bundle verification step"),
        (
            "python3 -B scripts/build_apm_bundle.py --output-dir /tmp/dist --version v0.0.1 --apm-bin /bin/true",
            {},
            "missing required real bundle verification step",
        ),
        (
            "python3 -B scripts/build_apm_bundle.py --output-dir /tmp/apm-release-verify --version v0.0.1",
            {},
            "missing required real bundle verification step",
        ),
        (
            'python3 -B scripts/build_apm_bundle.py --output-dir dist --version "v0.0.1"',
            {},
            "missing required real bundle verification step",
        ),
        (
            CANONICAL_VERIFY_BUNDLE_CMD,
            {"working-directory": "subdir"},
            "no working-directory",
        ),
    ],
)
def test_validate_release_scanners_requires_real_bundle_verify_step(
    mutated_run: str | None,
    extra_fields: dict[str, Any],
    expected_error: str,
) -> None:
    job = _make_valid_verify_job()
    if mutated_run is None:
        job["steps"] = [s for s in job["steps"] if "build_apm_bundle.py" not in s.get("run", "")]
    else:
        for step in job["steps"]:
            if "build_apm_bundle.py" in step.get("run", ""):
                step["run"] = mutated_run
                step.update(extra_fields)

    errs = validate_release_scanners(job, "verify")

    assert any(expected_error in e for e in errs)


def test_validate_release_scanners_banned_prefixes() -> None:
    job = _make_valid_verify_job()
    job["steps"].append({"run": "true python3 -B scripts/privacy_scan.py"})
    errs = validate_release_scanners(job, "verify")
    assert any("banned prefix" in e for e in errs)


def test_validate_release_scanners_invalid_steps() -> None:
    errs = validate_release_scanners({"steps": "not-a-list"}, "verify")
    assert any("steps must be a list" in e for e in errs)


def test_validate_release_workflow_actual() -> None:
    assert validate_release_workflow(RELEASE_WORKFLOW_PATH) == []


def test_validate_release_workflow_missing_job() -> None:
    doc = {"jobs": {"other": {"steps": []}}}
    errs = validate_release_workflow(doc)
    assert any("missing 'verify' or 'release' target job" in e for e in errs)


def test_validate_release_workflow_malformed() -> None:
    assert any("must be a mapping" in e for e in validate_release_workflow("- item"))
    assert any("Failed to parse YAML" in e for e in validate_release_workflow("not: [valid"))


def test_validate_release_workflow_jobs_not_mapping() -> None:
    assert any("jobs must be a mapping" in e for e in validate_release_workflow({"jobs": "not-dict"}))


def test_validate_release_scanners_step_not_dict() -> None:
    assert validate_release_scanners({"steps": ["not-a-dict"]}, "verify") != []


def test_main_cli(capsys: pytest.CaptureFixture[str]) -> None:
    code = main([])
    assert code == 0
    out = capsys.readouterr().out
    assert "Validated marketplace files and release workflow successfully." in out


def test_main_cli_error(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("tools.validate_marketplace.validate_marketplace_files", lambda _root: ["forced error"])
    code = main([])
    assert code == 1
    err = capsys.readouterr().err
    assert "forced error" in err


def test_validate_release_workflow_rejects_top_level_env() -> None:
    import yaml

    doc = yaml.safe_load(RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8"))
    doc["env"] = {"PYTEST_ADDOPTS": "--collect-only"}
    errs = validate_release_workflow(doc)
    assert any("disallowed env variable" in e or "banned env variable" in e for e in errs)


def test_validate_release_workflow_rejects_verify_job_env() -> None:
    import yaml

    doc = yaml.safe_load(RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8"))
    doc["jobs"]["verify"]["env"] = {"PYTEST_ADDOPTS": "--no-cov"}
    errs = validate_release_workflow(doc)
    assert any("disallowed env variable" in e or "banned env variable" in e for e in errs)


def test_validate_release_workflow_rejects_step_env_in_verify() -> None:
    import yaml

    doc = yaml.safe_load(RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8"))
    for s in doc["jobs"]["verify"]["steps"]:
        if "pytest" in s.get("run", ""):
            s["env"] = {"PYTEST_ADDOPTS": "--collect-only"}
    errs = validate_release_workflow(doc)
    assert any("disallowed env variable" in e or "banned env variable" in e for e in errs)


def test_validate_release_workflow_rejects_secondary_pip_install() -> None:
    import yaml

    doc = yaml.safe_load(RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8"))
    doc["jobs"]["verify"]["steps"].insert(4, {"name": "Reinstall ruff", "run": "pip install ruff==0.9.10"})
    errs = validate_release_workflow(doc)
    assert any("pip install steps" in e or "secondary pip install" in e for e in errs)


def test_validate_quality_workflow_exported() -> None:
    from tools.validate_marketplace import validate_quality_workflow

    quality_path = REPO_ROOT / ".github" / "workflows" / "quality.yaml"
    assert validate_quality_workflow(quality_path) == []


def test_main_cli_quality_workflow_error(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("tools.validate_marketplace.validate_quality_workflow", lambda _path: ["forced quality error"])
    code = main([])
    assert code == 1
    err = capsys.readouterr().err
    assert "forced quality error" in err


def test_validate_release_scanners_rejects_step_if_and_coe() -> None:
    job = _make_valid_verify_job()
    for s in job["steps"]:
        if "privacy_scan.py" in s.get("run", ""):
            s["if"] = "${{ 1 == 2 }}"
            s["continue-on-error"] = True
    errs = validate_release_scanners(job, "verify")
    assert any("must not have an if: condition" in e for e in errs)
    assert any("must not have continue-on-error" in e for e in errs)


def test_validate_quality_workflow_rejects_missing_quality_job() -> None:
    from tools.validate_marketplace import validate_quality_workflow

    quality_path = REPO_ROOT / ".github" / "workflows" / "quality.yaml"
    doc = yaml.safe_load(quality_path.read_text(encoding="utf-8"))
    del doc["jobs"]["quality"]
    errs = validate_quality_workflow(doc)
    assert any("missing target tests/quality job" in e or "missing required 'quality' job" in e for e in errs)


def test_validate_quality_workflow_rejects_pr_title_spoofing_on_mandatory_script() -> None:
    from tools.validate_marketplace import validate_quality_workflow

    quality_path = REPO_ROOT / ".github" / "workflows" / "quality.yaml"
    doc = yaml.safe_load(quality_path.read_text(encoding="utf-8"))
    for step in doc["jobs"]["quality"]["steps"]:
        if "privacy_scan.py" in step.get("run", ""):
            step["name"] = "Validate PR title and privacy"
            step["if"] = "github.event_name == 'pull_request' && 1 == 2"
    errs = validate_quality_workflow(doc)
    assert any("must not have an if: condition" in e for e in errs) or any(
        "missing required step: privacy_scan.py" in e for e in errs
    )


def test_validate_quality_workflow_rejects_python_c_argument_bypass() -> None:
    from tools.validate_marketplace import validate_quality_workflow

    quality_path = REPO_ROOT / ".github" / "workflows" / "quality.yaml"
    doc = yaml.safe_load(quality_path.read_text(encoding="utf-8"))
    for step in doc["jobs"]["quality"]["steps"]:
        if "privacy_scan.py" in step.get("run", ""):
            step["run"] = 'python3 -c "pass" scripts/privacy_scan.py'
    errs = validate_quality_workflow(doc)
    assert any("missing required step: privacy_scan.py" in e for e in errs)


def _make_valid_release_job() -> dict[str, Any]:
    return {
        "runs-on": "ubuntu-latest",
        "permissions": {"contents": "write"},
        "steps": [
            {
                "uses": "actions/checkout@9c091bb21b7c1c1d1991bb908d89e4e9dddfe3e0",
                "with": {
                    "ref": "${{ github.event.workflow_run.head_sha || github.sha }}",
                    "fetch-depth": 0,
                },
            },
            {
                "uses": "actions/setup-python@ece7cb06caefa5fff74198d8649806c4678c61a1",
                "with": {"python-version": "3.12"},
            },
            {
                "name": "Plan release",
                "id": "plan",
                "run": "python scripts/semantic_release.py --notes-file release-notes.md",
            },
            {
                "name": "Build APM bundle",
                "if": "steps.plan.outputs.release_needed == 'true'",
                "run": CANONICAL_BUNDLE_CMD,
            },
            {
                "name": "Create tag",
                "if": "steps.plan.outputs.release_needed == 'true'",
                "run": (
                    'git config user.name "github-actions[bot]"\n'
                    'git config user.email "41898282+github-actions[bot]@users.noreply.github.com"\n'
                    "git add apm.yml plugin.json .claude-plugin/marketplace.json\n"
                    'git commit -m "chore(release): stamp ${{ steps.plan.outputs.next_tag }}"\n'
                    'git tag -a "${{ steps.plan.outputs.next_tag }}" -F release-notes.md\n'
                    'git push origin "${{ steps.plan.outputs.next_tag }}"\n'
                ),
            },
            {
                "name": "Create GitHub release",
                "if": "steps.plan.outputs.release_needed == 'true'",
                "env": {"GH_TOKEN": "${{ github.token }}"},
                "run": (
                    'gh release create "${{ steps.plan.outputs.next_tag }}" '
                    "dist/*.zip dist/*.sha256 --notes-file release-notes.md"
                ),
            },
        ],
    }


def test_validate_release_publish_job_valid() -> None:
    from tools.validate_marketplace import validate_release_publish_job

    job = _make_valid_release_job()
    assert validate_release_publish_job(job) == []


def test_validate_release_publish_job_attributes() -> None:
    from tools.validate_marketplace import validate_release_publish_job

    job1 = _make_valid_release_job()
    job1["permissions"] = {"contents": "read"}
    assert any("permissions must be {'contents': 'write'}" in e for e in validate_release_publish_job(job1))

    job2 = _make_valid_release_job()
    job2["runs-on"] = "self-hosted"
    assert any("runs-on must be 'ubuntu-latest'" in e for e in validate_release_publish_job(job2))

    job3 = _make_valid_release_job()
    job3["container"] = "attacker/image"
    assert any("must not declare a container" in e for e in validate_release_publish_job(job3))

    job4 = _make_valid_release_job()
    job4["services"] = {"redis": {}}
    assert any("must not declare services" in e for e in validate_release_publish_job(job4))

    job5 = _make_valid_release_job()
    job5["continue-on-error"] = True
    assert any("must not declare continue-on-error" in e for e in validate_release_publish_job(job5))

    job6 = _make_valid_release_job()
    job6["steps"] = "not a list"
    assert any("steps must be a list" in e for e in validate_release_publish_job(job6))

    job7 = _make_valid_release_job()
    job7["steps"] = job7["steps"][:5]
    assert any("must have exactly 6 canonical steps" in e for e in validate_release_publish_job(job7))


def test_validate_release_step_0_and_1_errors() -> None:
    from tools.validate_marketplace import validate_release_publish_job

    for bad_s0 in (
        "not a dict",
        {"uses": "actions/checkout@main"},
        {"uses": "actions/checkout@v7.0.0"},
        {
            "uses": "actions/checkout@9c091bb21b7c1c1d1991bb908d89e4e9dddfe3e0",
            "with": {},
        },
        {
            "uses": "actions/checkout@9c091bb21b7c1c1d1991bb908d89e4e9dddfe3e0",
            "with": {
                "ref": "${{ github.event.workflow_run.head_sha || github.sha }}",
                "fetch-depth": 0,
            },
            "env": {"A": "B"},
        },
    ):
        job = _make_valid_release_job()
        job["steps"][0] = bad_s0
        assert len(validate_release_publish_job(job)) > 0

    # Pinned commit SHA is accepted
    job_sha = _make_valid_release_job()
    job_sha["steps"][0]["uses"] = "actions/checkout@0123456789abcdef0123456789abcdef01234567"
    job_sha["steps"][1]["uses"] = "actions/setup-python@0123456789abcdef0123456789abcdef01234567"
    assert validate_release_publish_job(job_sha) == []

    for bad_s1 in (
        "not a dict",
        {"uses": "actions/setup-python@attacker"},
        {"uses": "actions/setup-python@v6.3.0"},
        {"uses": "actions/setup-python@ece7cb06caefa5fff74198d8649806c4678c61a1", "with": {"python-version": "3.11"}},
        {
            "uses": "actions/setup-python@ece7cb06caefa5fff74198d8649806c4678c61a1",
            "with": {"python-version": "3.12"},
            "env": {"A": "B"},
        },
    ):
        job = _make_valid_release_job()
        job["steps"][1] = bad_s1
        assert len(validate_release_publish_job(job)) > 0


def test_validate_release_step_2_3_4_errors() -> None:
    from tools.validate_marketplace import validate_release_publish_job

    # Step 2 errors
    for bad_s2 in (
        "not a dict",
        {"name": "Wrong", "id": "plan", "run": "python scripts/semantic_release.py --notes-file release-notes.md"},
        {"name": "Plan release", "id": "plan", "run": "echo evil"},
        {
            "name": "Plan release",
            "id": "plan",
            "run": "python scripts/semantic_release.py --notes-file release-notes.md",
            "env": {"A": "B"},
        },
    ):
        job = _make_valid_release_job()
        job["steps"][2] = bad_s2
        assert len(validate_release_publish_job(job)) > 0

    # Step 3 (Build APM bundle) errors
    for bad_s3 in (
        "not a dict",
        {"name": "Wrong"},
        {"name": "Build APM bundle", "if": "true", "run": CANONICAL_BUNDLE_CMD},
        {
            "name": "Build APM bundle",
            "if": "steps.plan.outputs.release_needed == 'true'",
            "run": "echo evil",
        },
        {
            "name": "Build APM bundle",
            "if": "steps.plan.outputs.release_needed == 'true'",
            "run": CANONICAL_BUNDLE_CMD,
            "working-directory": "subdir",
        },
        {
            "name": "Build APM bundle",
            "if": "steps.plan.outputs.release_needed == 'true'",
            "run": CANONICAL_BUNDLE_CMD,
            "env": {"A": "B"},
        },
    ):
        job = _make_valid_release_job()
        job["steps"][3] = bad_s3
        assert len(validate_release_publish_job(job)) > 0

    # Step 4 (Create tag) errors
    for bad_s4 in (
        "not a dict",
        {"name": "Wrong"},
        {"name": "Create tag", "if": "true", "run": "git tag -a v1"},
        {"name": "Create tag", "if": "steps.plan.outputs.release_needed == 'true'", "run": "echo evil"},
        {
            "name": "Create tag",
            "if": "steps.plan.outputs.release_needed == 'true'",
            "run": "git config user.name 'b'\ngit config user.email 'e'\ngit tag -a\ngit push",
            "env": {"A": "B"},
        },
    ):
        job = _make_valid_release_job()
        job["steps"][4] = bad_s4
        assert len(validate_release_publish_job(job)) > 0

    # Step 5 (Create GitHub release) errors
    for bad_s5 in (
        "not a dict",
        {"name": "Wrong"},
        {"name": "Create GitHub release", "if": "true"},
        {
            "name": "Create GitHub release",
            "if": "steps.plan.outputs.release_needed == 'true'",
            "run": "echo evil",
            "env": {"GH_TOKEN": "${{ github.token }}"},
        },
        {
            "name": "Create GitHub release",
            "if": "steps.plan.outputs.release_needed == 'true'",
            "run": (
                'gh release create "${{ steps.plan.outputs.next_tag }}" '
                "dist/*.zip dist/*.sha256 --notes-file release-notes.md"
            ),
            "env": {"GH_TOKEN": "stolen", "EXTRA": "1"},
        },
    ):
        job = _make_valid_release_job()
        job["steps"][5] = bad_s5
        assert len(validate_release_publish_job(job)) > 0


def test_validate_release_workflow_triggers_and_jobs_errors() -> None:
    from tools.validate_marketplace import validate_release_workflow

    doc = yaml.safe_load(RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8"))

    # Unparseable/bad input
    assert any("Failed to parse YAML" in e for e in validate_release_workflow("not: yaml: [broken"))

    # Bad permissions
    doc_bad_perm = dict(doc)
    doc_bad_perm["permissions"] = {"contents": "write"}
    assert any("release workflow permissions" in e for e in validate_release_workflow(doc_bad_perm))

    # Extra triggers as dict
    doc_trig_dict = dict(doc)
    on_key = "on" if "on" in doc_trig_dict else True
    doc_trig_dict[on_key] = {"workflow_dispatch": {}, "pull_request": {}}
    assert any("release workflow triggers" in e for e in validate_release_workflow(doc_trig_dict))

    # Extra triggers as list
    doc_trig_list = dict(doc)
    doc_trig_list[on_key] = ["workflow_dispatch", "push"]
    assert any("release workflow triggers" in e for e in validate_release_workflow(doc_trig_list))

    # Jobs not mapping
    doc_bad_jobs = dict(doc)
    doc_bad_jobs["jobs"] = "not a map"
    assert any("Release workflow jobs must be a mapping" in e for e in validate_release_workflow(doc_bad_jobs))

    # Missing verify and release
    doc_no_jobs = dict(doc)
    doc_no_jobs["jobs"] = {}
    assert any("missing 'verify' or 'release' target job" in e for e in validate_release_workflow(doc_no_jobs))

    # Extra jobs
    doc_extra_job = dict(doc)
    doc_extra_job["jobs"] = dict(doc["jobs"])
    doc_extra_job["jobs"]["evil"] = {"runs-on": "ubuntu-latest"}
    assert any(
        "release workflow jobs must contain only 'verify' and 'release'" in e
        for e in validate_release_workflow(doc_extra_job)
    )


def _seed_minimal_marketplace(root: Path, skill_names: tuple[str, ...] = ()) -> None:
    import json

    (root / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (root / "plugin.json").write_text(
        json.dumps(
            {
                "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                "name": "selamy-agent-skills",
                "version": "0.0.0-dev",
                "description": "Public skills.",
                "author": {"name": "Selamy Labs"},
                "license": "MIT",
            }
        ),
        encoding="utf-8",
    )
    (root / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "selamy-labs",
                "owner": {"name": "Selamy Labs"},
                "version": "0.0.0-dev",
                "plugins": [
                    {
                        "name": "selamy-agent-skills",
                        "source": "./",
                        "version": "0.0.0-dev",
                        "description": "Public skills.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    for skill in skill_names:
        skill_dir = root / "skills" / skill
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {skill}\ndescription: Sample {skill}.\n---\n# {skill}\n",
            encoding="utf-8",
        )


@pytest.mark.parametrize(
    "setup_mode",
    ["missing-skills-dir", "empty-skills-dir", "dir-without-skill-md"],
)
def test_validate_marketplace_files_rejects_zero_installable_skills(tmp_path: Path, setup_mode: str) -> None:
    # Arrange
    _seed_minimal_marketplace(tmp_path)
    if setup_mode == "empty-skills-dir":
        (tmp_path / "skills").mkdir()
    elif setup_mode == "dir-without-skill-md":
        (tmp_path / "skills" / "orphan").mkdir(parents=True)

    # Act
    errors = validate_marketplace_files(tmp_path)

    # Assert
    assert any("0 skills" in err for err in errors)


def _write_bundle_zip(zip_path: Path, skill_names: tuple[str, ...]) -> Path:
    import zipfile

    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("selamy-agent-skills-0.83.1/plugin.json", "{}")
        zf.writestr("selamy-agent-skills-0.83.1/skills/", "")
        for name in skill_names:
            zf.writestr(f"selamy-agent-skills-0.83.1/skills/{name}/SKILL.md", f"---\nname: {name}\n---\n")
    return zip_path


@pytest.mark.parametrize(
    ("repo_skills", "bundle_skills", "expected_fragment"),
    [
        (("alpha", "beta"), ("alpha", "beta", "gamma"), "fewer than bundle (3)"),
        ((), ("alpha", "beta", "gamma"), "0 skills"),
        (("alpha", "delta"), ("alpha", "beta"), "missing 1 bundle skill(s)"),
    ],
)
def test_validate_marketplace_files_rejects_fewer_or_missing_skills_vs_zip_bundle(
    tmp_path: Path,
    repo_skills: tuple[str, ...],
    bundle_skills: tuple[str, ...],
    expected_fragment: str,
) -> None:
    # Arrange
    repo_dir = tmp_path / "repo"
    _seed_minimal_marketplace(repo_dir, repo_skills)
    bundle_zip = _write_bundle_zip(tmp_path / "bundle.zip", bundle_skills)

    # Act
    errors = validate_marketplace_files(repo_dir, bundle_path=bundle_zip)

    # Assert
    assert any(expected_fragment in err for err in errors)


@pytest.mark.parametrize(
    ("installed_layout", "installed_skills", "expected_fragment"),
    [
        ("nested-skills", (), "0 skills"),
        ("nested-skills", ("alpha",), "fewer than bundle (2)"),
        ("flat-skills", ("alpha",), "fewer than bundle (2)"),
        ("missing-dir", (), "0 skills"),
    ],
)
def test_validate_marketplace_install_skills_checks_installed_dir_against_bundle(
    tmp_path: Path,
    installed_layout: str,
    installed_skills: tuple[str, ...],
    expected_fragment: str,
) -> None:
    # Arrange
    repo_dir = tmp_path / "repo"
    _seed_minimal_marketplace(repo_dir, ("alpha", "beta"))
    bundle_dir = tmp_path / "bundle-unpacked"
    for name in ("alpha", "beta"):
        (bundle_dir / "skills" / name).mkdir(parents=True, exist_ok=True)
        (bundle_dir / "skills" / name / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")

    installed_dir = tmp_path / "installed"
    if installed_layout == "nested-skills":
        (installed_dir / "skills").mkdir(parents=True, exist_ok=True)
        for name in installed_skills:
            (installed_dir / "skills" / name).mkdir(parents=True, exist_ok=True)
            (installed_dir / "skills" / name / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    elif installed_layout == "flat-skills":
        installed_dir.mkdir(parents=True, exist_ok=True)
        for name in installed_skills:
            (installed_dir / name).mkdir(parents=True, exist_ok=True)
            (installed_dir / name / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")

    # Act
    errors = validate_marketplace_install_skills(repo_dir, bundle_path=bundle_dir, installed_dir=installed_dir)

    # Assert
    assert any(expected_fragment in err for err in errors)


def test_validate_marketplace_install_skills_rejects_fewer_than_readme_catalog(tmp_path: Path) -> None:
    # Arrange
    _seed_minimal_marketplace(tmp_path, ("alpha",))
    (tmp_path / "README.md").write_text(
        "# Repo\n\n"
        "<!-- BEGIN GENERATED SKILLS CATALOG -->\n"
        "- `alpha`: First.\n"
        "- `beta`: Second.\n"
        "<!-- END GENERATED SKILLS CATALOG -->\n",
        encoding="utf-8",
    )

    # Act
    errors = validate_marketplace_install_skills(tmp_path)

    # Assert
    assert any("fewer than bundle (2)" in err for err in errors)


@pytest.mark.parametrize(
    ("source_value", "expected_fragment"),
    [
        ("../outside", "escapes repository root"),
        ("./missing-subdir", "source directory does not exist"),
        ("./subset", "fewer than bundle (2)"),
    ],
)
def test_validate_marketplace_install_skills_rejects_invalid_or_partial_plugin_source(
    tmp_path: Path,
    source_value: str,
    expected_fragment: str,
) -> None:
    import json

    # Arrange
    _seed_minimal_marketplace(tmp_path, ("alpha", "beta"))
    if source_value == "./subset":
        (tmp_path / "subset" / "skills" / "alpha").mkdir(parents=True)
        (tmp_path / "subset" / "skills" / "alpha" / "SKILL.md").write_text("---\nname: alpha\n---\n", encoding="utf-8")
    mp_path = tmp_path / ".claude-plugin" / "marketplace.json"
    mp = json.loads(mp_path.read_text(encoding="utf-8"))
    mp["plugins"][0]["source"] = source_value
    mp_path.write_text(json.dumps(mp), encoding="utf-8")

    # Act
    errors = validate_marketplace_install_skills(tmp_path)

    # Assert
    assert any(expected_fragment in err for err in errors)


@pytest.mark.parametrize(
    ("bundle_kind", "expected_fragment"),
    [
        ("missing", "Missing bundle path"),
        ("corrupt-zip", "Invalid bundle zip archive"),
        ("empty-zip", "contains 0 skills"),
        ("empty-dir", "contains 0 skills"),
    ],
)
def test_discover_bundle_skills_rejects_invalid_or_empty_bundles(
    tmp_path: Path,
    bundle_kind: str,
    expected_fragment: str,
) -> None:
    # Arrange
    target = tmp_path / "bundle-target"
    if bundle_kind == "corrupt-zip":
        target = tmp_path / "bad.zip"
        target.write_text("not a zip", encoding="utf-8")
    elif bundle_kind == "empty-zip":
        target = _write_bundle_zip(tmp_path / "empty.zip", ())
    elif bundle_kind == "empty-dir":
        target.mkdir()

    # Act
    skills, errors = discover_bundle_skills(target)

    # Assert
    assert (skills is None or skills == set()) and any(expected_fragment in err for err in errors)


def _assert_installed_skills_contract(installed: set[str], bundle: set[str]) -> None:
    errors = validate_installed_skills(installed, bundle, "prop-install")
    if not installed:
        assert any("0 skills" in err for err in errors)
    elif len(installed) < len(bundle):
        assert any("fewer than bundle" in err for err in errors)
    elif bundle - installed:
        assert any("missing" in err for err in errors)
    else:
        assert errors == []


def test_validate_installed_skills_property_enforces_non_empty_and_bundle_superset() -> None:
    import random

    # Arrange
    rng = random.Random(20261231)
    universe = [f"skill-{idx:02d}" for idx in range(20)]

    # Act & Assert
    assert any("expected bundle contains 0 skills" in err for err in validate_installed_skills({"a"}, set(), "test"))
    assert validate_installed_skills({"a"}, None, "test") == []

    for _ in range(50):
        bundle = set(rng.sample(universe, rng.randint(1, 15)))
        installed = set(rng.sample(universe, rng.randint(0, len(universe))))
        _assert_installed_skills_contract(installed, bundle)


@pytest.mark.parametrize(
    ("rel_path", "doc_text", "expected_fragment"),
    [
        (
            "README.md",
            "- **Claude Code:** `/plugin install selamy-agent-skills --marketplace selamy-labs/agent-skills`\n",
            "unpinned Claude Code install command",
        ),
        (
            "docs/INSTALL.md",
            "claude plugin marketplace add selamy-labs/agent-skills\n",
            "unpinned Claude Code install command",
        ),
        (
            "README.md",
            "- **Codex CLI:** `codex plugin marketplace add <source>` then "
            "`codex plugin add selamy-agent-skills@selamy-labs`\n",
            "unpinned Codex CLI install command",
        ),
        (
            "docs/INSTALL.md",
            "codex plugin marketplace add selamy-labs/agent-skills\n",
            "unpinned Codex CLI install command",
        ),
        (
            "README.md",
            "npx skills add selamy-labs/agent-skills\n",
            "unpinned npx skills install command",
        ),
        (
            "README.md",
            "- **Antigravity:** `agy plugin install ./selamy-agent-skills-<version>`\n",
            "unpinned release bundle install command",
        ),
        (
            "docs/INSTALL.md",
            "gemini skills install ./selamy-agent-skills-<version>/skills --scope user\n",
            "unpinned release bundle install command",
        ),
        (
            "docs/INSTALL.md",
            '{"ref": "vX.Y.Z"}\n',
            "unpinned settings ref install command",
        ),
    ],
)
def test_validate_pinned_install_docs_rejects_unpinned_commands(
    tmp_path: Path,
    rel_path: str,
    doc_text: str,
    expected_fragment: str,
) -> None:
    # Arrange
    target = tmp_path / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(doc_text, encoding="utf-8")

    # Act
    errors = validate_pinned_install_docs(tmp_path)

    # Assert
    assert any(expected_fragment in err for err in errors)


def test_validate_pinned_install_docs_rejects_conflicting_versions_across_files(tmp_path: Path) -> None:
    # Arrange
    (tmp_path / "README.md").write_text("npx skills add selamy-labs/agent-skills@v0.83.1\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "INSTALL.md").write_text(
        "codex plugin marketplace add selamy-labs/agent-skills --ref v0.83.0\n",
        encoding="utf-8",
    )

    # Act
    errors = validate_pinned_install_docs(tmp_path)

    # Assert
    assert any("conflicting versions" in err for err in errors)


def test_main_cli_bundle_and_installed_dir_flags(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Arrange
    repo_skills = tuple(sorted(p.parent.name for p in (REPO_ROOT / "skills").glob("*/SKILL.md") if p.is_file()))
    bundle_zip = _write_bundle_zip(tmp_path / "real-bundle.zip", repo_skills)
    empty_install = tmp_path / "empty-install"
    empty_install.mkdir()
    full_install = tmp_path / "full-install"
    for name in repo_skills:
        (full_install / "skills" / name).mkdir(parents=True)
        (full_install / "skills" / name / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")

    # Act
    fail_code = main(["--bundle", str(bundle_zip), "--installed-dir", str(empty_install)], repo_root=REPO_ROOT)
    fail_err = capsys.readouterr().err
    ok_code = main(["--bundle", str(bundle_zip), "--installed-dir", str(full_install)], repo_root=REPO_ROOT)

    # Assert
    assert fail_code == 1
    assert "0 skills" in fail_err
    assert ok_code == 0


def test_validate_pinned_install_docs_does_not_fail_when_version_lags_releases(tmp_path: Path) -> None:
    import subprocess

    # Arrange
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("npx skills add selamy-labs/agent-skills#v0.83.0\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "INSTALL.md").write_text(
        "codex plugin marketplace add selamy-labs/agent-skills --ref v0.83.0\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "chore: seed"], cwd=tmp_path, check=True)
    for tag in ("v0.83.0", "v0.83.1", "v0.83.2"):
        subprocess.run(["git", "tag", tag], cwd=tmp_path, check=True)

    # Act
    errors = validate_pinned_install_docs(tmp_path)

    # Assert
    assert errors == []


@pytest.mark.parametrize(
    ("pinned_ver", "tags", "expected_warning_fragment"),
    [
        ("0.83.2", ("v0.83.0", "v0.83.1", "v0.83.2"), None),
        ("0.83.1", ("v0.83.0", "v0.83.1", "v0.83.2"), "lagging 1 release(s) behind newest release v0.83.2"),
        ("0.83.0", ("v0.83.0", "v0.83.1", "v0.83.2"), "lagging 2 release(s) behind newest release v0.83.2"),
        ("0.83.2", ("v0.83.2", "v0.84.0", "v1.0.0"), "lagging 2 release(s) behind newest release v1.0.0"),
        ("0.83.3", ("v0.83.1", "v0.83.2"), None),
        ("0.83.2", ("not-a-tag", "v0.83.1", "v0.83.2", "v0.83.2-rc1"), None),
        ("0.83.1", (), None),
    ],
)
def test_check_pinned_install_docs_lag_warns_when_behind_newest_release(
    tmp_path: Path,
    pinned_ver: str,
    tags: tuple[str, ...],
    expected_warning_fragment: str | None,
) -> None:
    # Arrange
    (tmp_path / "README.md").write_text(f"npx skills add selamy-labs/agent-skills#v{pinned_ver}\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "INSTALL.md").write_text(
        f"codex plugin marketplace add selamy-labs/agent-skills --ref v{pinned_ver}\n",
        encoding="utf-8",
    )

    # Act
    warnings = check_pinned_install_docs_lag(tmp_path, release_tags=tags)

    # Assert
    if expected_warning_fragment is None:
        assert warnings == []
    else:
        assert len(warnings) == 1
        assert expected_warning_fragment in warnings[0]


def test_check_pinned_install_docs_lag_skips_when_docs_have_conflicting_or_missing_pins(tmp_path: Path) -> None:
    # Arrange
    (tmp_path / "README.md").write_text("npx skills add selamy-labs/agent-skills#v0.83.0\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "INSTALL.md").write_text(
        "codex plugin marketplace add selamy-labs/agent-skills --ref v0.83.1\n",
        encoding="utf-8",
    )

    # Act
    warnings = check_pinned_install_docs_lag(tmp_path, release_tags=("v0.83.2",))

    # Assert
    assert warnings == []


def test_check_pinned_install_docs_lag_reads_git_tags_on_stale_repo(tmp_path: Path) -> None:
    import subprocess

    # Arrange
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("npx skills add selamy-labs/agent-skills#v0.83.0\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "INSTALL.md").write_text(
        "codex plugin marketplace add selamy-labs/agent-skills --ref v0.83.0\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "chore: seed"], cwd=tmp_path, check=True)
    for tag in ("v0.83.0", "v0.83.1", "v0.83.2"):
        subprocess.run(["git", "tag", tag], cwd=tmp_path, check=True)

    # Act
    warnings = check_pinned_install_docs_lag(tmp_path)

    # Assert
    assert any("lagging 2 release(s) behind newest release v0.83.2" in w for w in warnings)


def test_check_pinned_install_docs_lag_warns_when_git_tag_listing_fails(tmp_path: Path) -> None:
    # Arrange: broken .git file causes git tag to exit non-zero
    (tmp_path / ".git").write_text("gitdir: /nonexistent/path\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("npx skills add selamy-labs/agent-skills#v0.83.1\n", encoding="utf-8")

    # Act
    warnings = check_pinned_install_docs_lag(tmp_path)

    # Assert
    assert any("Failed to list release tags" in w for w in warnings)


def _assert_lag_warning_contract(
    tmp_path: Path,
    triples: list[tuple[int, int, int]],
    pinned: tuple[int, int, int],
) -> None:
    tags = [f"v{maj}.{mn}.{pat}" for maj, mn, pat in triples]
    pinned_str = f"{pinned[0]}.{pinned[1]}.{pinned[2]}"
    (tmp_path / "README.md").write_text(f"npx skills add selamy-labs/agent-skills#v{pinned_str}\n", encoding="utf-8")

    warnings = check_pinned_install_docs_lag(tmp_path, release_tags=tags)
    newer_count = sum(1 for triple in triples if triple > pinned)
    if newer_count > 0:
        assert any(f"lagging {newer_count} release(s)" in w for w in warnings)
        return
    assert warnings == []


def test_check_pinned_install_docs_lag_property_matches_newer_release_count(tmp_path: Path) -> None:
    import random

    # Arrange
    rng = random.Random(20270101)

    # Act & Assert
    for _ in range(50):
        triples = sorted(
            {(rng.randint(0, 2), rng.randint(0, 12), rng.randint(0, 15)) for _ in range(rng.randint(1, 8))}
        )
        pinned = (rng.randint(0, 2), rng.randint(0, 12), rng.randint(0, 15))
        _assert_lag_warning_contract(tmp_path, triples, pinned)


def test_main_cli_warns_without_failing_when_pinned_docs_lag(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Arrange: simulate two newer releases beyond the pinned docs version
    monkeypatch.setattr(
        "tools.validate_marketplace._list_repo_semver_tags",
        lambda _root: ([("v0.83.2", (0, 83, 2)), ("v0.84.0", (0, 84, 0)), ("v0.84.1", (0, 84, 1))], []),
    )

    # Act
    code = main([])

    # Assert
    captured = capsys.readouterr()
    assert code == 0
    assert "WARNING:" in captured.err
    assert "lagging 2 release(s) behind newest release v0.84.1" in captured.err
    assert "ERROR:" not in captured.err
    assert "Validated marketplace files and release workflow successfully." in captured.out
