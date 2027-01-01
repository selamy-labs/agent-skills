#!/usr/bin/env python3
"""Marketplace and release workflow validator."""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import zipfile
from collections.abc import Iterable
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
    from tools.generated_copies import CATALOG_BEGIN, CATALOG_END, validate_generated_copies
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
    from tools.generated_copies import CATALOG_BEGIN, CATALOG_END, validate_generated_copies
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
    "CANONICAL_DOCS_PR_CMD",
    "CANONICAL_QUALITY_RUN_ARGVS",
    "CANONICAL_TESTS_RUN_ARGVS",
    "CANONICAL_VERIFY_BUNDLE_CMD",
    "MAX_PINNED_DOC_RELEASE_LAG",
    "discover_bundle_skills",
    "validate_installed_skills",
    "validate_job_level_keys",
    "validate_marketplace_files",
    "validate_marketplace_install_skills",
    "validate_pinned_install_docs",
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
    "public_api_stability.py",
    "test_pr_workflow_cancellation.py",
    "test_semantic_release.py",
)

CANONICAL_RELEASE_SCANNER_COMMANDS: dict[tuple[str, ...], str] = {
    cmd: scanner
    for scanner in REQUIRED_RELEASE_SCANNERS
    for cmd in (
        ("python", f"scripts/{scanner}"),
        ("python3", f"scripts/{scanner}"),
        ("python", "-B", f"scripts/{scanner}"),
        ("python3", "-B", f"scripts/{scanner}"),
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


def _validate_compat_alias_entry(entry: dict[str, Any], idx: int) -> list[str]:
    errors: list[str] = []
    name = entry.get("name")
    if entry.get("source") != "./":
        errors.append(
            f"marketplace.json compatibility alias {name!r} (plugins[{idx}]) must share source './' "
            "(no duplicate skills tree)"
        )
    desc = entry.get("description")
    if not isinstance(desc, str) or "deprecated" not in desc.lower():
        errors.append(
            f"marketplace.json compatibility alias {name!r} (plugins[{idx}]) description must state deprecation "
            "and removal criteria"
        )
    return errors


def _collect_compat_alias_errors(entries: list[dict[str, Any]], plugin_name: str) -> list[str]:
    errors: list[str] = []
    for idx, entry in enumerate(entries):
        name = entry.get("name")
        if name != plugin_name and name in LEGACY_COMPAT_PLUGIN_ALIASES:
            errors.extend(_validate_compat_alias_entry(entry, idx))
    return errors


def _check_marketplace_plugin_names(plugins: list[Any], plugin_name: str) -> list[str]:
    entries = [p for p in plugins if isinstance(p, dict)]
    mp_names = [p.get("name") for p in entries]
    if len(mp_names) != len(set(mp_names)):
        return [f"marketplace.json plugins {mp_names!r} must not contain duplicate plugin names"]
    allowed = LEGACY_COMPAT_PLUGIN_ALIASES | {plugin_name}
    if plugin_name not in mp_names or not set(mp_names).issubset(allowed):
        return [f"marketplace.json plugins {mp_names!r} must match root plugin.json name {plugin_name!r}"]
    return _collect_compat_alias_errors(entries, plugin_name)


def _check_manifest_name_alignment(root: Path) -> list[str]:
    mp_data = _load_optional_json_dict(root / ".claude-plugin" / "marketplace.json")
    plugin_data = _load_optional_json_dict(root / "plugin.json")
    if mp_data is None or plugin_data is None:
        return []
    plugin_name = plugin_data.get("name")
    plugins = mp_data.get("plugins")
    if not isinstance(plugin_name, str) or not isinstance(plugins, list) or not plugins:
        return []
    errors = _check_marketplace_plugin_names(plugins, plugin_name)
    apm_data = _load_optional_yaml_dict(root / "apm.yml")
    if apm_data is not None and apm_data.get("name") != plugin_name:
        errors.append(f"apm.yml name {apm_data.get('name')!r} must match root plugin.json name {plugin_name!r}")
    return errors


_CATALOG_ENTRY_RE = re.compile(r"^- `([a-z0-9-]+)`:", re.MULTILINE)
_CLAUDE_CMD_RE = re.compile(r"(?:claude plugin marketplace add|--marketplace)\s+([^\s`\"']+)")
_CLAUDE_PIN_RE = re.compile(r"^selamy-labs/agent-skills#v(\d+\.\d+\.\d+)\Z")
_CODEX_CMD_RE = re.compile(r"codex plugin marketplace add\s+([^`\n]+)")
_CODEX_PIN_RE = re.compile(r"^selamy-labs/agent-skills(?:\s+--ref\s+v(\d+\.\d+\.\d+)|[@#]v(\d+\.\d+\.\d+))(?:\s|$)")
_NPX_CMD_RE = re.compile(r"npx\s+(?:--yes\s+)?skills\s+add\s+([^\s`\"']+)")
_NPX_PIN_RE = re.compile(
    r"^(?:selamy-labs/agent-skills[@#]v(\d+\.\d+\.\d+)"
    r"|https://github\.com/selamy-labs/agent-skills/tree/v(\d+\.\d+\.\d+))\Z"
)
_ARCHIVE_CMD_RE = re.compile(
    r"(?:agy plugin (?:validate|install)|gemini skills install|sha256sum -c|unzip)"
    r"\s+[^\n`]*?selamy-agent-skills-([^\s`\"'/]+)"
)
_ARCHIVE_VER_RE = re.compile(r"^(\d+\.\d+\.\d+)(?:\.(?:zip(?:\.sha256)?|contents(?:-list)?\.sha256))?\Z")
_JSON_REF_RE = re.compile(r'"ref"\s*:\s*"([^"]+)"')
_TAG_VER_RE = re.compile(r"^v(\d+\.\d+\.\d+)\Z")
MAX_PINNED_DOC_RELEASE_LAG = 1


def _discover_skills_in_dir(root: Path) -> set[str]:
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        return set()
    return {skill_md.parent.name for skill_md in skills_dir.glob("*/SKILL.md") if skill_md.is_file()}


def _discover_installed_skills(installed_dir: Path) -> set[str]:
    if not installed_dir.is_dir():
        return set()
    if (installed_dir / "skills").is_dir():
        return _discover_skills_in_dir(installed_dir)
    return {skill_md.parent.name for skill_md in installed_dir.glob("*/SKILL.md") if skill_md.is_file()}


def _extract_skill_name_from_relpath(relpath: str) -> str | None:
    parts = Path(relpath).parts
    if len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md":
        return parts[1]
    return None


def _discover_skills_in_zip(bundle_path: Path) -> tuple[set[str] | None, list[str]]:
    try:
        with zipfile.ZipFile(bundle_path, "r") as zf:
            skills: set[str] = set()
            for info in zf.infolist():
                if info.is_dir():
                    continue
                rel = info.filename.split("/", 1)[1] if "/" in info.filename else info.filename
                name = _extract_skill_name_from_relpath(rel)
                if name:
                    skills.add(name)
            return skills, []
    except zipfile.BadZipFile as exc:
        return None, [f"Invalid bundle zip archive {bundle_path}: {exc}"]


def discover_bundle_skills(bundle_path: Path) -> tuple[set[str] | None, list[str]]:
    """Return skill names contained in a bundle .zip archive or unpacked directory."""
    if bundle_path.is_dir():
        skills = _discover_skills_in_dir(bundle_path)
    elif bundle_path.is_file():
        skills, errs = _discover_skills_in_zip(bundle_path)
        if errs or skills is None:
            return None, errs
    else:
        return None, [f"Missing bundle path: {bundle_path}"]
    if not skills:
        return set(), [f"Bundle {bundle_path} contains 0 skills (expected at least 1 skill under skills/*/SKILL.md)"]
    return skills, []


def validate_installed_skills(
    installed_skills: set[str],
    expected_bundle_skills: set[str] | None,
    label: str,
) -> list[str]:
    """Fail when an install finds 0 skills or fewer skills than the expected bundle."""
    if not installed_skills:
        return [f"{label} installs 0 skills (expected at least 1 skill under skills/*/SKILL.md)"]
    if expected_bundle_skills is None:
        return []
    if not expected_bundle_skills:
        return [f"{label} expected bundle contains 0 skills"]
    missing = sorted(expected_bundle_skills - installed_skills)
    if len(installed_skills) < len(expected_bundle_skills):
        return [
            f"{label} installs {len(installed_skills)} skill(s), fewer than bundle "
            f"({len(expected_bundle_skills)}); missing={missing[:5]!r}"
        ]
    if missing:
        return [
            f"{label} missing {len(missing)} bundle skill(s) (expected {len(expected_bundle_skills)}): {missing[:5]!r}"
        ]
    return []


def _expected_catalog_skills(repo_root: Path) -> set[str] | None:
    readme_path = repo_root / "README.md"
    if not readme_path.is_file():
        return None
    text = readme_path.read_text(encoding="utf-8")
    start = text.find(CATALOG_BEGIN)
    end = text.find(CATALOG_END)
    if start == -1 or end == -1 or end < start:
        return None
    names = set(_CATALOG_ENTRY_RE.findall(text[start:end]))
    return names or None


def _resolve_expected_bundle_skills(
    repo_root: Path,
    bundle_path: Path | None,
) -> tuple[set[str] | None, list[str]]:
    if bundle_path is not None:
        return discover_bundle_skills(bundle_path)
    repo_skills = _discover_skills_in_dir(repo_root)
    catalog_skills = _expected_catalog_skills(repo_root)
    if catalog_skills is not None:
        return repo_skills | catalog_skills, []
    return (repo_skills or None), []


def _resolve_plugin_source_dir(repo_root: Path, source: str, label: str) -> tuple[Path | None, list[str]]:
    root_resolved = repo_root.resolve()
    candidate = (root_resolved / source).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        return None, [f"{label} source {source!r} escapes repository root"]
    if not candidate.is_dir():
        return None, [f"{label} source directory does not exist: {source!r}"]
    return candidate, []


def _validate_single_plugin_source(
    repo_root: Path,
    entry: Any,
    idx: int,
    expected_skills: set[str] | None,
) -> list[str]:
    if not isinstance(entry, dict):
        return []
    source = entry.get("source")
    if not isinstance(source, str) or not source.strip():
        return []
    label = f"marketplace plugin {entry.get('name', f'#{idx}')!r}"
    plugin_root, src_errs = _resolve_plugin_source_dir(repo_root, source, label)
    if src_errs or plugin_root is None:
        return src_errs
    return validate_installed_skills(_discover_skills_in_dir(plugin_root), expected_skills, label)


def validate_marketplace_install_skills(
    repo_root: Path,
    *,
    bundle_path: Path | None = None,
    installed_dir: Path | None = None,
) -> list[str]:
    """Verify marketplace plugin sources (and optional installed dir) find non-empty skills matching bundle."""
    expected_skills, errors = _resolve_expected_bundle_skills(repo_root, bundle_path)
    if installed_dir is not None:
        found = _discover_installed_skills(installed_dir)
        errors.extend(validate_installed_skills(found, expected_skills, f"installed directory {installed_dir}"))

    mp_data = _load_optional_json_dict(repo_root / ".claude-plugin" / "marketplace.json")
    plugins = mp_data.get("plugins") if mp_data is not None else None
    if not isinstance(plugins, list):
        return errors

    for idx, entry in enumerate(plugins):
        errors.extend(_validate_single_plugin_source(repo_root, entry, idx, expected_skills))
    return errors


def _check_doc_command_matches(
    pattern: re.Pattern[str],
    pin_pattern: re.Pattern[str],
    text: str,
    rel_path: str,
    cmd_label: str,
    versions: set[str],
) -> list[str]:
    errors: list[str] = []
    for match in pattern.finditer(text):
        arg = match.group(1).strip()
        pin_match = pin_pattern.match(arg)
        if not pin_match:
            errors.append(f"{rel_path}: unpinned {cmd_label} install command ({arg!r}); pin a release tag vX.Y.Z")
            continue
        ver = next((group for group in pin_match.groups() if group), None)
        if ver:
            versions.add(ver)
    return errors


def _check_install_doc_text(rel_path: str, text: str, versions: set[str]) -> list[str]:
    errors: list[str] = []
    errors.extend(_check_doc_command_matches(_CLAUDE_CMD_RE, _CLAUDE_PIN_RE, text, rel_path, "Claude Code", versions))
    errors.extend(_check_doc_command_matches(_CODEX_CMD_RE, _CODEX_PIN_RE, text, rel_path, "Codex CLI", versions))
    errors.extend(_check_doc_command_matches(_NPX_CMD_RE, _NPX_PIN_RE, text, rel_path, "npx skills", versions))
    errors.extend(
        _check_doc_command_matches(_ARCHIVE_CMD_RE, _ARCHIVE_VER_RE, text, rel_path, "release bundle", versions)
    )
    if rel_path == "docs/INSTALL.md":
        errors.extend(_check_doc_command_matches(_JSON_REF_RE, _TAG_VER_RE, text, rel_path, "settings ref", versions))
    return errors


def _parse_semver_tuple(version_str: str) -> tuple[int, int, int] | None:
    match = _TAG_VER_RE.match(version_str if version_str.startswith("v") else f"v{version_str}")
    if not match:
        return None
    parts = match.group(1).split(".")
    return (int(parts[0]), int(parts[1]), int(parts[2]))


def _parse_semver_tags(raw_tags: Iterable[str]) -> list[tuple[str, tuple[int, int, int]]]:
    parsed: list[tuple[str, tuple[int, int, int]]] = []
    for raw_tag in raw_tags:
        tag = raw_tag.strip()
        if not tag.startswith("v"):
            continue
        ver = _parse_semver_tuple(tag)
        if ver is not None:
            parsed.append((tag, ver))
    return sorted(set(parsed), key=lambda item: item[1])


def _list_repo_semver_tags(repo_root: Path) -> tuple[list[tuple[str, tuple[int, int, int]]], list[str]]:
    if not (repo_root / ".git").exists():
        return [], []
    result = subprocess.run(
        ["git", "tag", "--list", "v[0-9]*.[0-9]*.[0-9]*"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit status {result.returncode}"
        return [], [f"Failed to list release tags in {repo_root}: {detail}"]
    return _parse_semver_tags(result.stdout.splitlines()), []


def _check_pinned_version_freshness(
    pinned_version: str,
    semver_tags: list[tuple[str, tuple[int, int, int]]],
    *,
    max_lag: int,
) -> list[str]:
    pinned_tuple = _parse_semver_tuple(pinned_version)
    if pinned_tuple is None or not semver_tags:
        return []
    newer_releases = [(tag, ver) for tag, ver in semver_tags if ver > pinned_tuple]
    if len(newer_releases) <= max_lag:
        return []
    newest_tag = newer_releases[-1][0]
    return [
        f"Install commands in README.md and docs/INSTALL.md pin v{pinned_version}, "
        f"lagging {len(newer_releases)} release(s) behind newest release {newest_tag} "
        f"(maximum allowed lag: {max_lag}; run "
        f"'python scripts/semantic_release.py --update-docs {newest_tag}')"
    ]


def validate_pinned_install_docs(
    repo_root: Path,
    *,
    release_tags: Iterable[str] | None = None,
    max_release_lag: int = MAX_PINNED_DOC_RELEASE_LAG,
) -> list[str]:
    """Verify install commands in README.md and docs/INSTALL.md pin one fresh release tag."""
    errors: list[str] = []
    versions: set[str] = set()
    for rel_path in ("README.md", "docs/INSTALL.md"):
        doc_path = repo_root / rel_path
        if not doc_path.is_file():
            continue
        errors.extend(_check_install_doc_text(rel_path, doc_path.read_text(encoding="utf-8"), versions))
    if len(versions) > 1:
        errors.append(
            f"Install commands in README.md and docs/INSTALL.md pin conflicting versions: {sorted(versions)!r}"
        )
        return errors
    if len(versions) == 1:
        if release_tags is not None:
            semver_tags, tag_errs = _parse_semver_tags(release_tags), []
        else:
            semver_tags, tag_errs = _list_repo_semver_tags(repo_root)
        errors.extend(tag_errs)
        errors.extend(_check_pinned_version_freshness(next(iter(versions)), semver_tags, max_lag=max_release_lag))
    return errors


def validate_marketplace_files(
    repo_root: Path | None = None,
    *,
    bundle_path: Path | None = None,
    installed_dir: Path | None = None,
) -> list[str]:
    """Validate .claude-plugin/marketplace.json index, root plugin.json, installable skills, and pinned install docs."""
    root = repo_root or Path(__file__).resolve().parents[1]
    plugin_dir = root / ".claude-plugin"
    errors: list[str] = []
    errors.extend(_validate_marketplace_json(plugin_dir / "marketplace.json"))
    errors.extend(_validate_plugin_json(root / "plugin.json"))
    errors.extend(_check_manifest_name_alignment(root))
    errors.extend(validate_generated_copies(root))
    errors.extend(validate_marketplace_install_skills(root, bundle_path=bundle_path, installed_dir=installed_dir))
    errors.extend(validate_pinned_install_docs(root))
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
    "git add apm.yml plugin.json .claude-plugin/marketplace.json",
    'git commit -m "chore(release): stamp ${{ steps.plan.outputs.next_tag }}"',
    'git tag -a "${{ steps.plan.outputs.next_tag }}" -F release-notes.md',
    'git push origin "${{ steps.plan.outputs.next_tag }}"',
)
CANONICAL_RELEASE_CMD: str = (
    'gh release create "${{ steps.plan.outputs.next_tag }}" dist/*.zip dist/*.sha256 --notes-file release-notes.md'
)
CANONICAL_DOCS_PR_CMD: str = 'python scripts/semantic_release.py --open-docs-pr "${{ steps.plan.outputs.next_tag }}"'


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


def _check_release_step_6_docs_pr(s6: Any, errors: list[str]) -> None:
    if not isinstance(s6, dict) or s6.get("name") != "Update pinned install docs PR":
        errors.append("job 'release' step 6 must be Update pinned install docs PR")
        return
    if s6.get("if") != "steps.plan.outputs.release_needed == 'true'":
        errors.append("job 'release' step 6 must check release_needed")
    if str(s6.get("run", "")).strip() != CANONICAL_DOCS_PR_CMD:
        errors.append("job 'release' step 6 must run canonical semantic_release.py --open-docs-pr")
    if s6.get("env") != {"GH_TOKEN": "${{ github.token }}"}:
        errors.append("job 'release' step 6 env must be exactly GH_TOKEN")


def _check_release_publish_steps(steps: Any, errors: list[str]) -> None:
    if not isinstance(steps, list):
        errors.append("job 'release' steps must be a list")
        return
    if len(steps) != 7:
        errors.append(f"job 'release' must have exactly 7 canonical steps, got {len(steps)}")
        return
    _check_release_step_0(steps[0], errors)
    _check_release_step_1(steps[1], errors)
    _check_release_step_2(steps[2], errors)
    _check_release_step_3_bundle(steps[3], errors)
    _check_release_step_4_tag(steps[4], errors)
    _check_release_step_5_release(steps[5], errors)
    _check_release_step_6_docs_pr(steps[6], errors)


def validate_release_publish_job(job: dict[str, Any], job_name: str = "release") -> list[str]:
    """Validate release publish job permissions, shell, env and canonical step allowlist."""
    errors: list[str] = list(validate_shell_configuration(f"job '{job_name}'", job))
    errors.extend(validate_env_configuration(f"job '{job_name}'", job, allowed_keys=frozenset()))
    perms = job.get("permissions")
    expected_perms = {"contents": "write", "pull-requests": "write"}
    if perms != expected_perms:
        errors.append(f"job '{job_name}' permissions must be {expected_perms!r}, got: {perms!r}")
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--bundle",
        type=Path,
        default=None,
        help="Optional bundle .zip archive or unpacked bundle directory to check skill parity against",
    )
    parser.add_argument(
        "--installed-dir",
        type=Path,
        default=None,
        help="Optional installed plugin or skills directory to verify against the bundle",
    )
    args = parser.parse_args(argv if argv is not None else [])
    root = repo_root or Path(__file__).resolve().parents[1]
    if args.bundle is not None or args.installed_dir is not None:
        mp_errors = validate_marketplace_files(root, bundle_path=args.bundle, installed_dir=args.installed_dir)
    else:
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
    sys.exit(main(sys.argv[1:]))
