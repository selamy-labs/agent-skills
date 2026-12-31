#!/usr/bin/env python3
"""Marketplace and release workflow validator."""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path
from typing import Any, cast

import yaml

try:
    from tools.agent_plugin_schema import (
        RELEASE_TAG_EXPRESSION,
        VERIFY_BUNDLE_VERSION,
        canonical_bundle_command,
        validate_plugin_manifest_file,
    )
    from tools.generated_copies import validate_generated_copies
    from tools.skill_pins import COMMIT_SHA_RE, LOCKFILE_NAME, is_public_github_repo
    from tools.validate_skills import (
        ALLOWED_JOB_LEVEL_KEYS,
        ALLOWED_USES_ACTIONS,
        CANONICAL_QUALITY_RUN_ARGVS,
        CANONICAL_TESTS_RUN_ARGVS,
        check_banned_prefixes_and_operators,
        validate_all_workflows_install_steps,
        validate_env_configuration,
        validate_job_gates,
        validate_job_level_keys,
        validate_quality_workflow,
        validate_requirements_dev_file,
        validate_shell_configuration,
        validate_workflow_install_steps,
    )
except ModuleNotFoundError:
    _root = Path(__file__).resolve().parents[1]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))
    from tools.agent_plugin_schema import (
        RELEASE_TAG_EXPRESSION,
        VERIFY_BUNDLE_VERSION,
        canonical_bundle_command,
        validate_plugin_manifest_file,
    )
    from tools.generated_copies import validate_generated_copies
    from tools.skill_pins import COMMIT_SHA_RE, LOCKFILE_NAME, is_public_github_repo
    from tools.validate_skills import (
        ALLOWED_JOB_LEVEL_KEYS,
        ALLOWED_USES_ACTIONS,
        CANONICAL_QUALITY_RUN_ARGVS,
        CANONICAL_TESTS_RUN_ARGVS,
        check_banned_prefixes_and_operators,
        validate_all_workflows_install_steps,
        validate_env_configuration,
        validate_job_gates,
        validate_job_level_keys,
        validate_quality_workflow,
        validate_requirements_dev_file,
        validate_shell_configuration,
        validate_workflow_install_steps,
    )

__all__ = [
    "ALLOWED_JOB_LEVEL_KEYS",
    "ALLOWED_USES_ACTIONS",
    "CANONICAL_BUNDLE_CMD",
    "CANONICAL_QUALITY_RUN_ARGVS",
    "CANONICAL_TESTS_RUN_ARGVS",
    "CANONICAL_VERIFY_BUNDLE_CMD",
    "validate_job_level_keys",
    "validate_marketplace_files",
    "validate_quality_workflow",
    "validate_release_publish_job",
    "validate_release_scanners",
    "validate_release_workflow",
    "validate_workflow_install_steps",
    "main",
]

REQUIRED_RELEASE_SCANNERS = (
    "privacy_scan.py",
    "test_privacy_scan.py",
    "security_scan.py",
    "test_security_scan.py",
    "check_apm_public_sources.py",
    "sync_generated_copies.py",
    "verify_bundle_parity.py",
    "public_api_stability.py",
    "test_pr_workflow_cancellation.py",
    "test_semantic_release.py",
)

CANONICAL_RELEASE_SCANNER_COMMANDS: dict[tuple[str, ...], str] = {
    cmd: scanner
    for scanner in REQUIRED_RELEASE_SCANNERS
    for extra in ((("--check", "--check-links"),) if scanner == "sync_generated_copies.py" else ((),))
    for cmd in (
        ("python", f"scripts/{scanner}", *extra),
        ("python3", f"scripts/{scanner}", *extra),
        ("python", "-B", f"scripts/{scanner}", *extra),
        ("python3", "-B", f"scripts/{scanner}", *extra),
    )
}


def _check_plugin_entry(plugin: Any, idx: int) -> list[str]:
    errors: list[str] = []
    if not isinstance(plugin, dict):
        return [f"marketplace.json plugin #{idx} must be a mapping"]
    for key in ("name", "source", "version"):
        if not plugin.get(key):
            errors.append(f"marketplace.json plugin #{idx} missing required field {key!r}")
    if "mcpServers" in plugin:
        errors.append(f"marketplace.json plugin #{idx} must not declare 'mcpServers' (skills-only plugin)")
    return errors


def _validate_marketplace_json(path: Path) -> list[str]:
    if not path.is_file():
        return [f"Missing marketplace file: {path}"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"Failed to parse {path}: {exc}"]
    if not isinstance(data, dict):
        return [f"{path} root must be a JSON object"]

    errors: list[str] = []
    for key in ("name", "owner", "plugins"):
        if not data.get(key):
            errors.append(f"{path} missing required top-level key {key!r}")

    plugins = data.get("plugins")
    if isinstance(plugins, list):
        for idx, plugin in enumerate(plugins):
            errors.extend(_check_plugin_entry(plugin, idx))
    else:
        errors.append(f"{path} 'plugins' must be a list")
    return errors


def _validate_plugin_json(path: Path) -> list[str]:
    return validate_plugin_manifest_file(path)


def _load_optional_json_dict(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _load_optional_yaml_dict(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


# Temporary compatibility alias kept alongside the canonical plugin ID so
# existing Claude Code consumers following the default branch keep loading
# skills unchanged until they pin a release tag or migrate to
# selamy-agent-skills. Scheduled for removal in v1.0.0 (no earlier than
# 2027-03-31).
LEGACY_COMPAT_PLUGIN_ALIASES: frozenset[str] = frozenset({"selamy-skills"})
_GH_GIT_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\.git\Z")
_SEMVER_TAG_RE = re.compile(r"^v\d+\.\d+\.\d+\Z")


def _validate_pinned_url_source(source: Any, label: str) -> list[str]:
    if not isinstance(source, dict) or source.get("source") != "url":
        return [
            f"{label} must use a pinned release-tag 'url' source object when skills/ is absent "
            "(source './' loads 0 skills on slim main)"
        ]
    errors: list[str] = []
    url = source.get("url")
    match = _GH_GIT_URL_RE.fullmatch(url) if isinstance(url, str) else None
    if match is None or not is_public_github_repo(match.group(1)):
        errors.append(f"{label}.url must be a public https://github.com/<owner>/<repo>.git URL")
    ref = source.get("ref")
    if not isinstance(ref, str) or not _SEMVER_TAG_RE.fullmatch(ref):
        errors.append(f"{label}.ref must pin a semver release tag (e.g. 'v0.83.0')")
    sha = source.get("sha")
    if not isinstance(sha, str) or not COMMIT_SHA_RE.fullmatch(sha):
        errors.append(f"{label}.sha must pin a full 40-char lowercase hex commit SHA")
    return errors


def _validate_compat_alias_entry(
    entry: dict[str, Any],
    idx: int,
    canonical_source: Any,
    *,
    slim_main: bool,
) -> list[str]:
    errors: list[str] = []
    name = entry.get("name")
    expected_source = canonical_source if slim_main else "./"
    if entry.get("source") != expected_source:
        detail = (
            "must share the canonical plugin's pinned release-tag source"
            if slim_main
            else "must share source './' (no duplicate skills tree)"
        )
        errors.append(f"marketplace.json compatibility alias {name!r} (plugins[{idx}]) {detail}")
    desc = entry.get("description")
    if not isinstance(desc, str) or "deprecated" not in desc.lower():
        errors.append(
            f"marketplace.json compatibility alias {name!r} (plugins[{idx}]) description must state deprecation "
            "and removal criteria"
        )
    return errors


def _collect_compat_alias_errors(
    entries: list[dict[str, Any]],
    plugin_name: str,
    *,
    slim_main: bool,
) -> list[str]:
    canonical_source = next((e.get("source") for e in entries if e.get("name") == plugin_name), None)
    errors: list[str] = []
    for idx, entry in enumerate(entries):
        name = entry.get("name")
        if slim_main:
            errors.extend(_validate_pinned_url_source(entry.get("source"), f"marketplace.json plugins[{idx}].source"))
        if name != plugin_name and name in LEGACY_COMPAT_PLUGIN_ALIASES:
            errors.extend(_validate_compat_alias_entry(entry, idx, canonical_source, slim_main=slim_main))
    return errors


def _check_marketplace_plugin_names(
    plugins: list[Any],
    plugin_name: str,
    *,
    slim_main: bool = False,
) -> list[str]:
    entries = [p for p in plugins if isinstance(p, dict)]
    mp_names = [p.get("name") for p in entries]
    if len(mp_names) != len(set(mp_names)):
        return [f"marketplace.json plugins {mp_names!r} must not contain duplicate plugin names"]
    allowed = LEGACY_COMPAT_PLUGIN_ALIASES | {plugin_name}
    if plugin_name not in mp_names or not set(mp_names).issubset(allowed):
        return [f"marketplace.json plugins {mp_names!r} must match root plugin.json name {plugin_name!r}"]
    return _collect_compat_alias_errors(entries, plugin_name, slim_main=slim_main)


def _check_manifest_name_alignment(root: Path) -> list[str]:
    mp_data = _load_optional_json_dict(root / ".claude-plugin" / "marketplace.json")
    plugin_data = _load_optional_json_dict(root / "plugin.json")
    if mp_data is None or plugin_data is None:
        return []
    plugin_name = plugin_data.get("name")
    plugins = mp_data.get("plugins")
    if not isinstance(plugin_name, str) or not isinstance(plugins, list) or not plugins:
        return []
    slim_main = (root / LOCKFILE_NAME).is_file() and not (root / "skills").is_dir()
    errors = _check_marketplace_plugin_names(plugins, plugin_name, slim_main=slim_main)
    apm_data = _load_optional_yaml_dict(root / "apm.yml")
    if apm_data is not None and apm_data.get("name") != plugin_name:
        errors.append(f"apm.yml name {apm_data.get('name')!r} must match root plugin.json name {plugin_name!r}")
    return errors


def validate_marketplace_files(repo_root: Path | None = None) -> list[str]:
    """Validate .claude-plugin/marketplace.json index and root Agent Plugins 1.0.0 plugin.json."""
    root = repo_root or Path(__file__).resolve().parents[1]
    plugin_dir = root / ".claude-plugin"
    errors: list[str] = []
    errors.extend(_validate_marketplace_json(plugin_dir / "marketplace.json"))
    errors.extend(_validate_plugin_json(root / "plugin.json"))
    errors.extend(_check_manifest_name_alignment(root))
    errors.extend(validate_generated_copies(root))
    legacy_plugin = plugin_dir / "plugin.json"
    if legacy_plugin.exists():
        errors.append(
            f"Disallowed legacy second plugin manifest {legacy_plugin}; "
            "publish Agent Plugins 1.0.0 root plugin.json only"
        )
    legacy_mcp = root / "mcp-servers.json"
    if legacy_mcp.exists():
        errors.append(f"Disallowed legacy MCP manifest {legacy_mcp}; this plugin is skills-only")
    return errors


def _has_working_directory(step: dict[str, Any] | None) -> bool:
    return step is not None and ("working-directory" in step or "working_directory" in step)


def _record_scanner_line(
    line: str,
    found_scanners: set[str],
    errors: list[str],
    *,
    step: dict[str, Any] | None = None,
) -> None:
    line_errs = check_banned_prefixes_and_operators(line)
    if line_errs:
        errors.extend(line_errs)
        return
    if line == CANONICAL_VERIFY_BUNDLE_CMD:
        if _has_working_directory(step):
            errors.append("bundle verification step in 'verify' must run from repository root (no working-directory)")
            return
        found_scanners.add("build_apm_bundle.py")
        return
    try:
        tokens = shlex.split(line, comments=True)
    except ValueError as exc:
        errors.append(f"Invalid shell command syntax in line {line!r}: {exc}")
        return
    scanner = CANONICAL_RELEASE_SCANNER_COMMANDS.get(tuple(tokens))
    if scanner:
        found_scanners.add(scanner)


def _scan_step_for_scanners(
    run_cmd: str,
    found_scanners: set[str],
    errors: list[str],
    *,
    step: dict[str, Any] | None = None,
) -> None:
    for raw_line in run_cmd.splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#"):
            _record_scanner_line(line, found_scanners, errors, step=step)


def _check_scanner_step_guards(step: dict[str, Any], job_name: str, errors: list[str]) -> None:
    step_if = step.get("if")
    if step_if is not None and str(step_if).strip():
        errors.append(f"step {step.get('name', 'unnamed')!r} in '{job_name}' must not have an if: condition")
    coe = step.get("continue-on-error")
    if coe is not None and coe is not False and str(coe).strip().lower() not in ("false", "${{ false }}"):
        errors.append(f"step {step.get('name', 'unnamed')!r} in '{job_name}' must not have continue-on-error")


def validate_release_scanners(job: dict[str, Any], job_name: str) -> list[str]:
    """Ensure release workflow contains the required public safety and stability scanners."""
    steps = job.get("steps", [])
    if not isinstance(steps, list):
        return [f"job '{job_name}' steps must be a list"]

    found_scanners: set[str] = set()
    errors: list[str] = []

    for step in steps:
        if not isinstance(step, dict):
            continue
        run_cmd = step.get("run", "")
        if not run_cmd:
            continue
        _check_scanner_step_guards(step, job_name, errors)
        _scan_step_for_scanners(run_cmd, found_scanners, errors, step=step)

    for scanner in REQUIRED_RELEASE_SCANNERS:
        if scanner not in found_scanners:
            errors.append(f"job '{job_name}' missing required scanner: {scanner}")
    if "build_apm_bundle.py" not in found_scanners:
        errors.append(f"job '{job_name}' missing required real bundle verification step: scripts/build_apm_bundle.py")

    return errors


def _load_release_mapping(workflow_input: dict[str, Any] | str | Path) -> tuple[dict[str, Any] | None, list[str]]:
    if isinstance(workflow_input, dict):
        return (workflow_input, [])
    p = Path(workflow_input)
    content = p.read_text(encoding="utf-8") if p.is_file() else str(workflow_input)
    try:
        doc = yaml.safe_load(content)
        if not isinstance(doc, dict):
            return (None, ["Release workflow must be a mapping"])
        return (doc, [])
    except Exception as exc:
        return (None, [f"Failed to parse YAML: {exc}"])


CANONICAL_CHECKOUT_WITH: dict[str, Any] = {
    "ref": "${{ github.event.workflow_run.head_sha || github.sha }}",
    "fetch-depth": 0,
}
CANONICAL_SETUP_PYTHON_WITH: dict[str, Any] = {
    "python-version": "3.12",
}
CANONICAL_PLAN_CMD: str = "python scripts/semantic_release.py --notes-file release-notes.md"
CANONICAL_BUNDLE_CMD: str = canonical_bundle_command(RELEASE_TAG_EXPRESSION)
CANONICAL_VERIFY_BUNDLE_CMD: str = canonical_bundle_command(VERIFY_BUNDLE_VERSION)
CANONICAL_TAG_CMD_LINES: tuple[str, ...] = (
    'git config user.name "github-actions[bot]"',
    'git config user.email "41898282+github-actions[bot]@users.noreply.github.com"',
    "git add apm.yml plugin.json .claude-plugin/marketplace.json skills",
    'git commit -m "chore(release): build ${{ steps.plan.outputs.next_tag }}"',
    'git tag -a "${{ steps.plan.outputs.next_tag }}" -F release-notes.md',
    'git push origin "${{ steps.plan.outputs.next_tag }}"',
)
CANONICAL_RELEASE_CMD: str = (
    'gh release create "${{ steps.plan.outputs.next_tag }}" dist/*.zip dist/*.sha256 dist/skills-index.json'
    " --notes-file release-notes.md"
)


def _is_pinned_action(uses_val: Any, action_name: str) -> bool:
    if not isinstance(uses_val, str):
        return False
    val = uses_val.strip()
    return bool(re.fullmatch(rf"{re.escape(action_name)}@([0-9a-fA-F]{{40}})", val))


def _check_release_step_0(s0: Any, errors: list[str]) -> None:
    if not isinstance(s0, dict) or not _is_pinned_action(s0.get("uses"), "actions/checkout"):
        errors.append("job 'release' step 0 must use pinned actions/checkout")
        return
    if s0.get("with") != CANONICAL_CHECKOUT_WITH:
        errors.append("job 'release' step 0 checkout must specify exact fetch-depth and ref")
    if "env" in s0:
        errors.append("job 'release' step 0 must not declare env")


def _check_release_step_1(s1: Any, errors: list[str]) -> None:
    if not isinstance(s1, dict) or not _is_pinned_action(s1.get("uses"), "actions/setup-python"):
        errors.append("job 'release' step 1 must use pinned actions/setup-python")
        return
    if s1.get("with") != CANONICAL_SETUP_PYTHON_WITH:
        errors.append("job 'release' step 1 must specify python-version: '3.12'")
    if "env" in s1:
        errors.append("job 'release' step 1 must not declare env")


def _check_release_step_2(s2: Any, errors: list[str]) -> None:
    if not isinstance(s2, dict) or s2.get("name") != "Plan release" or s2.get("id") != "plan":
        errors.append("job 'release' step 2 must be Plan release")
        return
    if str(s2.get("run", "")).strip() != CANONICAL_PLAN_CMD:
        errors.append("job 'release' step 2 must run exact canonical semantic_release.py command")
    if "env" in s2:
        errors.append("job 'release' step 2 must not declare env")


def _check_release_step_3_bundle(s3: Any, errors: list[str]) -> None:
    if not isinstance(s3, dict) or s3.get("name") != "Build APM bundle":
        errors.append("job 'release' step 3 must be Build APM bundle")
        return
    if s3.get("if") != "steps.plan.outputs.release_needed == 'true'":
        errors.append("job 'release' step 3 must check release_needed")
    if str(s3.get("run", "")).strip() != CANONICAL_BUNDLE_CMD:
        errors.append("job 'release' step 3 must run canonical build_apm_bundle.py command")
    if _has_working_directory(s3):
        errors.append("job 'release' step 3 must run from repository root (no working-directory)")
    if "env" in s3:
        errors.append("job 'release' step 3 must not declare env")


def _check_release_step_4_tag(s4: Any, errors: list[str]) -> None:
    if not isinstance(s4, dict) or s4.get("name") != "Create tag":
        errors.append("job 'release' step 4 must be Create tag")
        return
    if s4.get("if") != "steps.plan.outputs.release_needed == 'true'":
        errors.append("job 'release' step 4 must check release_needed")
    lines = tuple(line.strip() for line in str(s4.get("run", "")).strip().splitlines() if line.strip())
    if lines != CANONICAL_TAG_CMD_LINES:
        errors.append("job 'release' step 4 must run exact canonical git tag and push commands")
    if "env" in s4:
        errors.append("job 'release' step 4 must not declare env")


def _check_release_step_5_release(s5: Any, errors: list[str]) -> None:
    if not isinstance(s5, dict) or s5.get("name") != "Create GitHub release":
        errors.append("job 'release' step 5 must be Create GitHub release")
        return
    if s5.get("if") != "steps.plan.outputs.release_needed == 'true'":
        errors.append("job 'release' step 5 must check release_needed")
    if str(s5.get("run", "")).strip() != CANONICAL_RELEASE_CMD:
        errors.append("job 'release' step 5 must run canonical gh release create")
    if s5.get("env") != {"GH_TOKEN": "${{ github.token }}"}:
        errors.append("job 'release' step 5 env must be exactly GH_TOKEN")


def _check_release_publish_steps(steps: Any, errors: list[str]) -> None:
    if not isinstance(steps, list):
        errors.append("job 'release' steps must be a list")
        return
    if len(steps) != 6:
        errors.append(f"job 'release' must have exactly 6 canonical steps, got {len(steps)}")
        return
    _check_release_step_0(steps[0], errors)
    _check_release_step_1(steps[1], errors)
    _check_release_step_2(steps[2], errors)
    _check_release_step_3_bundle(steps[3], errors)
    _check_release_step_4_tag(steps[4], errors)
    _check_release_step_5_release(steps[5], errors)


def validate_release_publish_job(job: dict[str, Any], job_name: str = "release") -> list[str]:
    """Validate release publish job permissions, shell, env and canonical step allowlist."""
    errors: list[str] = list(validate_shell_configuration(f"job '{job_name}'", job))
    errors.extend(validate_env_configuration(f"job '{job_name}'", job, allowed_keys=frozenset()))
    perms = job.get("permissions")
    if perms != {"contents": "write"}:
        errors.append(f"job '{job_name}' permissions must be {{'contents': 'write'}}, got: {perms!r}")
    if job.get("runs-on") != "ubuntu-latest":
        errors.append(f"job '{job_name}' runs-on must be 'ubuntu-latest', got: {job.get('runs-on')!r}")
    if "container" in job:
        errors.append(f"job '{job_name}' must not declare a container")
    if "services" in job:
        errors.append(f"job '{job_name}' must not declare services")
    if job.get("continue-on-error") is not None:
        errors.append(f"job '{job_name}' must not declare continue-on-error")
    _check_release_publish_steps(job.get("steps", []), errors)
    return errors


def _validate_release_workflow_triggers(on_triggers: Any, errors: list[str]) -> None:
    allowed_triggers = {"workflow_run", "workflow_dispatch"}
    if isinstance(on_triggers, dict):
        extra = set(on_triggers.keys()) - allowed_triggers
        if extra:
            errors.append(f"release workflow triggers must only be {sorted(allowed_triggers)}, got: {sorted(extra)}")
    elif isinstance(on_triggers, list):
        extra = set(on_triggers) - allowed_triggers
        if extra:
            errors.append(f"release workflow triggers must only be {sorted(allowed_triggers)}, got: {sorted(extra)}")


def _validate_release_workflow_jobs(jobs: Any, errors: list[str]) -> None:
    if not isinstance(jobs, dict):
        errors.append("Release workflow jobs must be a mapping")
        return

    verify_job = jobs.get("verify")
    release_job = jobs.get("release")
    if verify_job is None and release_job is None:
        errors.append("release workflow missing 'verify' or 'release' target job")
        return

    extra_jobs = set(jobs.keys()) - {"verify", "release"}
    if extra_jobs:
        errors.append(
            f"release workflow jobs must contain only 'verify' and 'release', got unexpected: {sorted(extra_jobs)}"
        )

    if verify_job is not None:
        errors.extend(validate_job_gates(verify_job, "verify"))
        errors.extend(validate_release_scanners(verify_job, "verify"))

    if release_job is not None:
        errors.extend(validate_release_publish_job(release_job, "release"))


def validate_release_workflow(workflow_input: dict[str, Any] | str | Path) -> list[str]:
    """Validate release workflow contract."""
    doc, load_errs = _load_release_mapping(workflow_input)
    if doc is None:
        return load_errs

    errors = list(validate_shell_configuration("release workflow", doc))
    errors.extend(validate_env_configuration("release workflow", doc, allowed_keys=frozenset()))

    wf_perms = doc.get("permissions")
    if wf_perms != {"contents": "read"}:
        errors.append(f"release workflow permissions must be {{'contents': 'read'}}, got: {wf_perms!r}")

    on_triggers = doc.get("on") if "on" in doc else cast(dict[Any, Any], doc).get(True)
    _validate_release_workflow_triggers(on_triggers, errors)
    _validate_release_workflow_jobs(doc.get("jobs"), errors)
    errors.extend(validate_workflow_install_steps(doc))

    return errors


def main(argv: list[str] | None = None, repo_root: Path | None = None) -> int:
    """Validate marketplace files and release workflow contract."""
    root = repo_root or Path(__file__).resolve().parents[1]
    mp_errors = validate_marketplace_files(root)
    workflow_path = root / ".github" / "workflows" / "release.yaml"
    wf_errors = validate_release_workflow(workflow_path) if workflow_path.is_file() else ["release.yaml not found"]
    quality_path = root / ".github" / "workflows" / "quality.yaml"
    q_errors = validate_quality_workflow(quality_path) if quality_path.is_file() else ["quality.yaml not found"]
    req_errors = validate_requirements_dev_file(root / "requirements-dev.txt")
    wf_install_errors = validate_all_workflows_install_steps(root)

    all_errors = mp_errors + wf_errors + q_errors + req_errors + wf_install_errors
    if all_errors:
        for err in all_errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print("Validated marketplace files and release workflow successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
