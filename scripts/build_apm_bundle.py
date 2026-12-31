#!/usr/bin/env python3
"""Build a deterministic Agent Plugins 1.0.0 bundle archive and SHA-256 checksums.

Uses Python standard library only so it can run safely in the privileged
release job without installing third-party packages or importing non-stdlib
modules. Implements the single production Agent Plugins 1.0.0 schema validator
and unpacked-archive privacy scanner (re-exported by ``tools/agent_plugin_schema.py``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

APM_VERSION = "v1.0.2"
APM_ASSET = "apm-linux-x86_64.tar.gz"
APM_URL = f"https://github.com/microsoft/apm/releases/download/{APM_VERSION}/{APM_ASSET}"
APM_SHA256 = "1c751e66d5062734eae7b2587e108963dcfe69de12f11a03d3cf2f70c2db562c"

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.skill_pins import (  # noqa: E402
    DEFAULT_REPO,
    LEGACY_SKILL_SYMLINKS,
    LOCKFILE_NAME,
    load_lockfile,
    materialize_skills,
)

SCHEMA_DIR = ROOT / "tools" / "schemas" / "agent-plugins-1.0.0"
PLUGIN_SCHEMA_PATH = SCHEMA_DIR / "plugin.schema.json"
MCP_SCHEMA_PATH = SCHEMA_DIR / "mcp.schema.json"
PRIVATE_TERMS_ENV = "APM_PRIVATE_TERMS_FILE"
RELEASE_TAG_EXPRESSION = "${{ steps.plan.outputs.next_tag }}"
VERIFY_BUNDLE_VERSION = "v0.0.1"
RELEASE_BUNDLE_CMD_TEMPLATE = (
    'python3 -B scripts/build_apm_bundle.py --output-dir dist --version "{version}"'
    " --stamp-manifests --materialize-skills"
)


def canonical_bundle_command(version: str = RELEASE_TAG_EXPRESSION) -> str:
    """Return the single canonical release bundle command line for a version or tag expression."""
    return RELEASE_BUNDLE_CMD_TEMPLATE.format(version=version)


_APM_VERSION_LINE_RE = re.compile(r"^(version:\s*).+$", re.MULTILINE)
_SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?\Z")
_IGNORED_SKILL_DIRS = frozenset({"__pycache__", ".pytest_cache"})
_IGNORED_SKILL_SUFFIXES = (".pyc", ".pyo")

_EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
_SYNTHETIC_EMAIL_DOMAINS = frozenset({"example.com", "example.org", "example.net", "example.invalid"})
_BLOCKED_REGEXES: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_release_version(raw: str) -> str:
    version = raw.strip().removeprefix("v")
    if not _SEMVER_RE.fullmatch(version):
        raise ValueError(f"Invalid release version {raw!r}; expected semantic version (e.g. v0.83.0)")
    return version


def _load_schema(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _check_string_constraints(value: Any, schema: dict[str, Any], label: str) -> list[str]:
    if not isinstance(value, str):
        return [f"{label}: expected string, got {type(value).__name__}"]
    errors: list[str] = []
    if "const" in schema and value != schema["const"]:
        errors.append(f"{label}: must equal {schema['const']!r}, got {value!r}")
    if "minLength" in schema and len(value) < int(schema["minLength"]):
        errors.append(f"{label}: length {len(value)} < minLength {schema['minLength']}")
    if "maxLength" in schema and len(value) > int(schema["maxLength"]):
        errors.append(f"{label}: length {len(value)} > maxLength {schema['maxLength']}")
    if "pattern" in schema:
        strict_pattern = re.sub(r"(?<!\\)\$", r"\\Z", schema["pattern"])
        if not re.search(strict_pattern, value):
            errors.append(f"{label}: {value!r} does not match pattern {schema['pattern']!r}")
    return errors


def _check_array_constraints(value: Any, schema: dict[str, Any], label: str) -> list[str]:
    if not isinstance(value, list):
        return [f"{label}: expected array, got {type(value).__name__}"]
    item_schema = schema.get("items")
    if not isinstance(item_schema, dict):
        return []
    errors: list[str] = []
    for idx, item in enumerate(value):
        errors.extend(_validate_against_schema(item, item_schema, f"{label}[{idx}]"))
    return errors


def _check_object_constraints(value: Any, schema: dict[str, Any], label: str) -> list[str]:
    if not isinstance(value, dict):
        return [f"{label}: expected object, got {type(value).__name__}"]
    errors: list[str] = []
    for req in schema.get("required", ()):
        if req not in value:
            errors.append(f"{label}: missing required field {req!r}")
    props = schema.get("properties", {})
    addl = schema.get("additionalProperties", True)
    for key, val in value.items():
        field_label = f"{label}.{key}"
        if key in props:
            errors.extend(_validate_against_schema(val, props[key], field_label))
        elif addl is False:
            errors.append(f"{field_label}: unexpected property (additionalProperties is false)")
        elif isinstance(addl, dict):
            errors.extend(_validate_against_schema(val, addl, field_label))
    return errors


def _validate_against_schema(value: Any, schema: dict[str, Any], label: str) -> list[str]:
    schema_type = schema.get("type")
    if schema_type == "string":
        return _check_string_constraints(value, schema, label)
    if schema_type == "array":
        return _check_array_constraints(value, schema, label)
    if schema_type == "object":
        return _check_object_constraints(value, schema, label)
    if "const" in schema and value != schema["const"]:
        return [f"{label}: must equal {schema['const']!r}, got {value!r}"]
    return []


def validate_plugin_manifest(data: Any, label: str = "plugin.json") -> list[str]:
    """Validate parsed plugin.json data against the published Agent Plugins 1.0.0 schema."""
    return _validate_against_schema(data, _load_schema(PLUGIN_SCHEMA_PATH), label)


def validate_plugin_manifest_file(path: Path) -> list[str]:
    """Validate a plugin.json file against the published Agent Plugins 1.0.0 schema."""
    if not path.is_file():
        return [f"Missing plugin manifest: {path}"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"Failed to parse {path}: {exc}"]
    return validate_plugin_manifest(data, label=str(path))


def validate_skills_only_mcp_manifest(data: Any, label: str = "mcp.json") -> list[str]:
    """Validate parsed mcp.json against Agent Plugins 1.0.0 schema and enforce zero MCP servers."""
    schema = _load_schema(MCP_SCHEMA_PATH)
    errors = _check_object_constraints(
        data,
        {
            "type": "object",
            "required": schema["required"],
            "properties": {
                "$schema": schema["properties"]["$schema"],
                "mcpServers": {"type": "object"},
            },
            "additionalProperties": False,
        },
        label,
    )
    if isinstance(data, dict):
        servers = data.get("mcpServers")
        if isinstance(servers, dict) and servers:
            errors.append(f"{label}: plugin is skills-only; mcpServers must be empty, found {sorted(servers)}")
    return errors


def _strip_archive_root(names: list[str]) -> list[str]:
    return [name.split("/", 1)[1] if "/" in name else name for name in names if not name.endswith("/")]


def _is_disallowed_bundle_entry(rel: str) -> bool:
    return (
        rel.startswith(".claude-plugin/")
        or rel == "mcp-servers.json"
        or "/__pycache__/" in f"/{rel}"
        or "/.pytest_cache/" in f"/{rel}"
        or rel.endswith(_IGNORED_SKILL_SUFFIXES)
    )


def _check_bundle_entries(relpaths: list[str]) -> list[str]:
    errors: list[str] = []
    if "plugin.json" not in relpaths:
        errors.append("bundle missing root plugin.json")
    if not any(p.startswith("skills/") and p.endswith("/SKILL.md") for p in relpaths):
        errors.append("bundle missing skills/*/SKILL.md entries")
    for rel in sorted(relpaths):
        if _is_disallowed_bundle_entry(rel):
            errors.append(f"bundle contains disallowed legacy/non-standard file: {rel}")
    return errors


def _map_archive_entries(names: list[str]) -> tuple[dict[str, str], list[str]]:
    rel_to_full: dict[str, str] = {}
    dup_errors: list[str] = []
    for name in names:
        rel = name.split("/", 1)[1] if "/" in name else name
        if rel in rel_to_full:
            dup_errors.append(f"bundle contains duplicate relative entry: {rel}")
        else:
            rel_to_full[rel] = name
    return rel_to_full, dup_errors


def _validate_zip_json_entry(zf: zipfile.ZipFile, full_name: str, label: str, validator: Any) -> list[str]:
    try:
        data = json.loads(zf.read(full_name).decode("utf-8"))
    except Exception as exc:
        return [f"{label} failed to parse: {exc}"]
    return list(validator(data, label=label))


def _check_plugin_source_alignment(
    plugin_data: Any,
    src_plugin: dict[str, Any] | None,
    expected_version: str | None,
) -> list[str]:
    if not isinstance(plugin_data, dict):
        return []
    errors: list[str] = []
    if expected_version is not None and plugin_data.get("version") != expected_version:
        errors.append(f"bundle plugin.json version {plugin_data.get('version')!r} != expected {expected_version!r}")
    if src_plugin:
        for field in ("name", "description", "author", "license"):
            if field in src_plugin and plugin_data.get(field) != src_plugin.get(field):
                errors.append(
                    f"bundle plugin.json {field} {plugin_data.get(field)!r} != source {src_plugin.get(field)!r}"
                )
    return errors


def validate_agent_plugin_bundle(
    bundle_path: Path,
    *,
    expected_version: str | None = None,
    source_plugin: dict[str, Any] | None = None,
) -> list[str]:
    """Validate a built Agent Plugins 1.0.0 .zip archive for schema and skills-only rules."""
    if not bundle_path.is_file():
        return [f"Missing bundle archive: {bundle_path}"]
    try:
        with zipfile.ZipFile(bundle_path, "r") as zf:
            names = [info.filename for info in zf.infolist() if not info.is_dir()]
            rel_to_full, dup_errors = _map_archive_entries(names)
            errors = dup_errors + _check_bundle_entries(_strip_archive_root(names))
            if "plugin.json" in rel_to_full:
                plugin_errors = _validate_zip_json_entry(
                    zf, rel_to_full["plugin.json"], "bundle plugin.json", validate_plugin_manifest
                )
                errors.extend(plugin_errors)
                if not plugin_errors:
                    plugin_data = json.loads(zf.read(rel_to_full["plugin.json"]).decode("utf-8"))
                    errors.extend(_check_plugin_source_alignment(plugin_data, source_plugin, expected_version))
            if "mcp.json" in rel_to_full:
                errors.extend(
                    _validate_zip_json_entry(
                        zf, rel_to_full["mcp.json"], "bundle mcp.json", validate_skills_only_mcp_manifest
                    )
                )
            return errors
    except zipfile.BadZipFile as exc:
        return [f"Invalid zip archive {bundle_path}: {exc}"]


def _is_synthetic_email_domain(domain: str) -> bool:
    lowered = domain.lower().rstrip(".")
    return lowered in _SYNTHETIC_EMAIL_DOMAINS or any(lowered.endswith(f".{d}") for d in _SYNTHETIC_EMAIL_DOMAINS)


def _is_path_inside(candidate: Path, parent: Path) -> bool:
    try:
        candidate.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _parse_private_terms_file(path: Path) -> list[str]:
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    if raw.startswith("["):
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            raise ValueError("private terms JSON must be an array of strings")
        return [str(item).strip() for item in parsed if str(item).strip()]
    return [line.strip() for line in raw.splitlines() if line.strip() and not line.strip().startswith("#")]


def _load_external_denylist_rules(
    denylist_file: Path | None,
    repo_root: Path | None,
) -> tuple[list[re.Pattern[str]], list[str]]:
    effective = denylist_file
    if effective is None:
        env_path = os.environ.get(PRIVATE_TERMS_ENV, "").strip()
        effective = Path(env_path) if env_path else None
    if effective is None:
        return [], []
    if repo_root is not None and _is_path_inside(effective, repo_root):
        return [], ["private terms file must live outside the public repository"]
    if not effective.is_file():
        return [], ["private terms file not found"]
    try:
        entries = _parse_private_terms_file(effective)
    except Exception:
        return [], ["failed to read private terms file"]
    rules = [re.compile(rf"(?<![A-Za-z0-9_]){re.escape(item)}(?![A-Za-z0-9_])", re.IGNORECASE) for item in entries]
    return rules, []


def _count_blocked_patterns(text: str) -> int:
    return sum(1 for pat in _BLOCKED_REGEXES if pat.search(text))


def _count_rule_matches(rules: list[re.Pattern[str]], text: str) -> int:
    return sum(1 for pat in rules if pat.search(text))


def _count_non_synthetic_emails(text: str) -> int:
    return sum(1 for m in _EMAIL_RE.finditer(text) if not _is_synthetic_email_domain(m.group(1)))


def _scan_text_for_privacy(rel_path: str, text: str, rules: list[re.Pattern[str]]) -> list[str]:
    findings: list[str] = []
    path_hits = _count_rule_matches(rules, rel_path)
    safe_label = "<redacted-member-path>" if path_hits else rel_path
    if path_hits:
        findings.append(f"{safe_label}: blocked private term match in member path ({path_hits} hit(s))")
    email_hits = _count_non_synthetic_emails(text)
    if email_hits:
        findings.append(f"{safe_label}: blocked non-synthetic email address ({email_hits} hit(s))")
    pattern_hits = _count_blocked_patterns(text)
    if pattern_hits:
        findings.append(f"{safe_label}: blocked secret pattern ({pattern_hits} hit(s))")
    content_hits = _count_rule_matches(rules, text)
    if content_hits:
        findings.append(f"{safe_label}: blocked private term match ({content_hits} hit(s))")
    return findings


def scan_unpacked_bundle_dir(
    unpacked_root: Path,
    *,
    private_terms_file: Path | None = None,
    repo_root: Path | None = None,
) -> list[str]:
    """Scan every unpacked file (including nested tests and filenames) without echoing secrets or terms."""
    rules, load_errors = _load_external_denylist_rules(private_terms_file, repo_root)
    if load_errors:
        return load_errors
    findings: list[str] = []
    for path in sorted(unpacked_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(unpacked_root).as_posix()
        text = path.read_text(encoding="utf-8", errors="ignore")
        findings.extend(_scan_text_for_privacy(rel, text, rules))
    return findings


def scan_bundle_archive_privacy(
    bundle_path: Path,
    *,
    private_terms_file: Path | None = None,
    repo_root: Path | None = None,
) -> list[str]:
    """Unpack a bundle .zip into a temporary directory and scan all unpacked members for private leaks."""
    if not bundle_path.is_file():
        return ["Missing bundle archive"]
    with tempfile.TemporaryDirectory(prefix="apm-bundle-scan-") as tmp_str:
        extract_dir = Path(tmp_str)
        try:
            with zipfile.ZipFile(bundle_path, "r") as zf:
                zf.extractall(extract_dir)
        except zipfile.BadZipFile:
            return ["Invalid zip archive"]
        return scan_unpacked_bundle_dir(
            extract_dir,
            private_terms_file=private_terms_file,
            repo_root=repo_root,
        )


def _stamp_marketplace_manifest(mp_path: Path, version: str, *, set_local_source: bool) -> None:
    if not mp_path.is_file():
        return
    mp_data = json.loads(mp_path.read_text(encoding="utf-8"))
    mp_data["version"] = version
    for entry in mp_data.get("plugins", ()):
        if not isinstance(entry, dict):
            continue
        entry["version"] = version
        if set_local_source:
            entry["source"] = "./"
    mp_path.write_text(json.dumps(mp_data, indent=2) + "\n", encoding="utf-8")


def _stamp_manifest_files(target_dir: Path, version: str, *, set_local_source: bool = False) -> None:
    """Stamp exact release version into apm.yml, plugin.json, and marketplace.json."""
    apm_path = target_dir / "apm.yml"
    apm_text = apm_path.read_text(encoding="utf-8")
    updated_apm, count = _APM_VERSION_LINE_RE.subn(rf"\g<1>{version}", apm_text, count=1)
    if count != 1:
        raise RuntimeError(f"Failed to stamp version into {apm_path}")
    apm_path.write_text(updated_apm, encoding="utf-8")

    plugin_path = target_dir / "plugin.json"
    if plugin_path.is_file():
        plugin_data = json.loads(plugin_path.read_text(encoding="utf-8"))
        plugin_data["version"] = version
        plugin_path.write_text(json.dumps(plugin_data, indent=2) + "\n", encoding="utf-8")

    _stamp_marketplace_manifest(
        target_dir / ".claude-plugin" / "marketplace.json",
        version,
        set_local_source=set_local_source,
    )


def _verify_marketplace_versions(
    mp_path: Path,
    expected_version: str,
    *,
    require_local_source: bool = False,
) -> list[str]:
    if not mp_path.is_file():
        return []
    mp_data = json.loads(mp_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    if mp_data.get("version") != expected_version:
        errors.append(f"marketplace.json version {mp_data.get('version')!r} != expected {expected_version!r}")
    for idx, entry in enumerate(mp_data.get("plugins", ())):
        if isinstance(entry, dict) and entry.get("version") != expected_version:
            errors.append(
                f"marketplace.json plugins[{idx}].version {entry.get('version')!r} != expected {expected_version!r}"
            )
        if require_local_source and isinstance(entry, dict) and entry.get("source") != "./":
            errors.append(f"marketplace.json plugins[{idx}].source {entry.get('source')!r} != './'")
    return errors


def _verify_stamped_manifests(
    repo_root: Path,
    expected_version: str,
    *,
    require_local_source: bool = False,
) -> list[str]:
    """Fail closed if plugin.json, apm.yml, or marketplace.json differ from expected_version."""
    errors: list[str] = []
    apm_match = _APM_VERSION_LINE_RE.search((repo_root / "apm.yml").read_text(encoding="utf-8"))
    apm_ver = apm_match.group(0).split(":", 1)[1].strip().strip("\"'") if apm_match else None
    if apm_ver != expected_version:
        errors.append(f"apm.yml version {apm_ver!r} != expected {expected_version!r}")

    plugin_data = json.loads((repo_root / "plugin.json").read_text(encoding="utf-8"))
    if plugin_data.get("version") != expected_version:
        errors.append(f"plugin.json version {plugin_data.get('version')!r} != expected {expected_version!r}")

    errors.extend(
        _verify_marketplace_versions(
            repo_root / ".claude-plugin" / "marketplace.json",
            expected_version,
            require_local_source=require_local_source,
        )
    )
    return errors


def _is_ignored_skill_artifact(path: Path) -> bool:
    return bool(_IGNORED_SKILL_DIRS.intersection(path.parts)) or path.suffix in _IGNORED_SKILL_SUFFIXES


def _collect_skill_sources(repo_root: Path) -> tuple[dict[str, Path], list[str]]:
    skills_root = repo_root / "skills"
    if not skills_root.is_dir():
        return {}, []
    src_files: dict[str, Path] = {}
    errors: list[str] = []
    for path in sorted(skills_root.rglob("*")):
        rel = path.relative_to(repo_root).as_posix()
        if path.is_symlink():
            if rel not in LEGACY_SKILL_SYMLINKS:
                errors.append(f"disallowed symlink in skills/ (apm pack silently omits symlinks): {rel}")
            continue
        if path.is_file() and not _is_ignored_skill_artifact(path):
            src_files[rel] = path
    return src_files, errors


def _validate_bundle_source_parity(zf: zipfile.ZipFile, rel_to_full: dict[str, str], repo_root: Path) -> list[str]:
    """Verify every skills/* source file is regular (no new symlinks) and matches packed bytes."""
    src_files, errors = _collect_skill_sources(repo_root)
    if not src_files and not errors:
        return []

    zip_skill_paths = {rel for rel in rel_to_full if rel.startswith("skills/")}
    for missing in sorted(set(src_files) - zip_skill_paths):
        errors.append(f"bundle missing source skill file: {missing}")
    for extra in sorted(zip_skill_paths - set(src_files)):
        errors.append(f"bundle contains unexpected skill file not in source: {extra}")
    for rel in sorted(set(src_files) & zip_skill_paths):
        if zf.read(rel_to_full[rel]) != src_files[rel].read_bytes():
            errors.append(f"bundle skill file differs from source: {rel}")
    return errors


def _load_source_plugin(repo_root: Path) -> dict[str, Any]:
    src_plugin_path = repo_root / "plugin.json"
    if not src_plugin_path.is_file():
        return {}
    data = json.loads(src_plugin_path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _validate_bundle_archive(
    bundle: Path,
    repo_root: Path,
    expected_version: str | None = None,
    *,
    skills_source_root: Path | None = None,
    private_terms_file: Path | None = None,
) -> list[str]:
    src_plugin = _load_source_plugin(repo_root)
    errors = validate_agent_plugin_bundle(
        bundle,
        expected_version=expected_version,
        source_plugin=src_plugin,
    )
    with zipfile.ZipFile(bundle, "r") as zf:
        rel_to_full: dict[str, str] = {}
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = info.filename.split("/", 1)[1] if "/" in info.filename else info.filename
            rel_to_full.setdefault(rel, info.filename)
        errors.extend(_validate_bundle_source_parity(zf, rel_to_full, skills_source_root or repo_root))
    errors.extend(
        scan_bundle_archive_privacy(
            bundle,
            private_terms_file=private_terms_file,
            repo_root=repo_root,
        )
    )
    return errors


def _install_pinned_apm(dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    archive_path = dest_dir / APM_ASSET
    urllib.request.urlretrieve(APM_URL, archive_path)
    actual = _sha256_file(archive_path)
    if actual != APM_SHA256:
        raise RuntimeError(f"APM checksum mismatch for {APM_ASSET}: expected {APM_SHA256}, got {actual}")
    with tarfile.open(archive_path, "r:gz") as tar:
        tar.extractall(path=dest_dir, filter="data")
    apm_bin = dest_dir / "apm-linux-x86_64" / "apm"
    if not apm_bin.is_file():
        raise RuntimeError(f"Expected APM binary missing after extraction: {apm_bin}")
    return apm_bin


def _stage_source_with_version(
    repo_root: Path,
    stage_dir: Path,
    version: str | None,
    *,
    allow_on_disk_overlap: bool | None = None,
) -> Path:
    """Create a clean staged copy of package inputs with pinned/local skills materialized."""
    stage_dir.mkdir(parents=True, exist_ok=True)
    for rel in ("apm.yml", "plugin.json", "LICENSE", "README.md"):
        src = repo_root / rel
        if src.is_file():
            shutil.copy2(src, stage_dir / rel)
    if (repo_root / LOCKFILE_NAME).is_file():
        materialize_skills(repo_root, stage_dir / "skills", allow_on_disk_overlap=allow_on_disk_overlap)
    elif (repo_root / "skills").is_dir():
        shutil.copytree(
            repo_root / "skills",
            stage_dir / "skills",
            symlinks=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache"),
        )
    if version is not None:
        _stamp_manifest_files(stage_dir, version)
    return stage_dir


def _build_release_skills_index(repo_root: Path, version: str | None) -> dict[str, Any] | None:
    """Build machine-readable skills-index.json from skills.lock.json."""
    lock_doc = load_lockfile(repo_root)
    if lock_doc is None:
        return None
    plugin_data = json.loads((repo_root / "plugin.json").read_text(encoding="utf-8"))
    skills_out: list[dict[str, Any]] = []
    tested_count = 0
    guide_count = 0
    for entry in lock_doc.get("skills", ()):
        repo = entry["repo"]
        commit = entry["commit"]
        path = entry["path"]
        kind = entry["kind"]
        if kind == "wraps a tested script":
            tested_count += 1
        else:
            guide_count += 1
        skills_out.append(
            {
                "name": entry["name"],
                "description": entry["description"],
                "author": entry["author"],
                "repo": repo,
                "license": entry["license"],
                "adapted_from": entry.get("adapted_from"),
                "commit": commit,
                "short_commit": commit[:7],
                "commit_url": f"https://github.com/{repo}/commit/{commit}",
                "skill_url": f"https://github.com/{repo}/blob/{commit}/{path}/SKILL.md",
                "kind": kind,
                "content_sha256": entry["content_sha256"],
                "file_count": len(entry["files"]),
            }
        )
    return {
        "schema_version": 1,
        "plugin": plugin_data.get("name", DEFAULT_REPO.split("/")[-1]),
        "version": version or plugin_data.get("version", "0.0.0-dev"),
        "counts": {
            "total": len(skills_out),
            "pinned": len(skills_out),
            "local": 0,
            "wraps_tested_script": tested_count,
            "written_guide": guide_count,
        },
        "skills": skills_out,
    }


def _write_release_index(repo_root: Path, output_dir: Path, normalized_version: str | None) -> None:
    index_data = _build_release_skills_index(repo_root, normalized_version)
    if index_data is None:
        return
    index_path = output_dir / "skills-index.json"
    index_path.write_text(json.dumps(index_data, indent=2) + "\n", encoding="utf-8")
    index_sha_path = output_dir / "skills-index.json.sha256"
    index_sha_path.write_text(f"{_sha256_file(index_path)}  {index_path.name}\n", encoding="utf-8")


def _list_bundle_contents(bundle: Path) -> list[tuple[str, str]]:
    """Return sorted (relpath, sha256) pairs for all content files in the bundle."""
    content_hashes: list[tuple[str, str]] = []
    with zipfile.ZipFile(bundle, "r") as zin:
        for info in sorted(zin.infolist(), key=lambda item: item.filename):
            if info.is_dir():
                continue
            relpath = info.filename.split("/", 1)[1] if "/" in info.filename else info.filename
            content_hashes.append((relpath, _sha256_bytes(zin.read(info.filename))))
    content_hashes.sort(key=lambda item: item[0])
    return content_hashes


def _prepare_output_dir(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for old in output_dir.glob("*"):
        if old.is_file():
            old.unlink()
        elif old.is_dir():
            shutil.rmtree(old)


def _apply_optional_stamp(
    repo_root: Path,
    normalized_version: str | None,
    stamp_manifests: bool,
    *,
    set_local_source: bool = False,
) -> None:
    if not stamp_manifests:
        return
    if normalized_version is None:
        raise ValueError("--stamp-manifests requires --version")
    _stamp_manifest_files(repo_root, normalized_version, set_local_source=set_local_source)
    stamp_errors = _verify_stamped_manifests(
        repo_root,
        normalized_version,
        require_local_source=set_local_source,
    )
    if stamp_errors:
        joined = "\n- ".join(stamp_errors)
        raise RuntimeError(f"Manifest version stamping verification failed:\n- {joined}")


def _run_apm_pack_and_validate(
    repo_root: Path,
    output_dir: Path,
    apm_bin: Path | None,
    normalized_version: str | None,
    *,
    allow_on_disk_overlap: bool | None = None,
    private_terms_file: Path | None = None,
) -> Path:
    resolved_repo_root = repo_root.resolve()
    resolved_output_dir = output_dir.resolve()
    with tempfile.TemporaryDirectory(prefix="apm-release-build-") as tmp_str:
        tmp = Path(tmp_str)
        fake_home = tmp / "home"
        fake_home.mkdir()
        binary = apm_bin.resolve() if apm_bin is not None else _install_pinned_apm(tmp / "apm")
        needs_stage = normalized_version is not None or (resolved_repo_root / LOCKFILE_NAME).is_file()
        pack_dir = (
            _stage_source_with_version(
                resolved_repo_root,
                tmp / "stage",
                normalized_version,
                allow_on_disk_overlap=allow_on_disk_overlap,
            )
            if needs_stage
            else resolved_repo_root
        )
        env = os.environ.copy()
        env["HOME"] = str(fake_home)
        env["APM_HOME"] = str(fake_home / ".apm")
        subprocess.run(
            [str(binary), "pack", "--format", "agent-plugin", "--archive", "-o", str(resolved_output_dir)],
            cwd=pack_dir,
            env=env,
            check=True,
        )
        archives = sorted(resolved_output_dir.glob("*.zip"))
        if len(archives) != 1:
            raise RuntimeError(f"Expected exactly 1 bundle archive in {resolved_output_dir}, found {len(archives)}")
        bundle = archives[0]
        validation_errors = _validate_bundle_archive(
            bundle,
            resolved_repo_root,
            expected_version=normalized_version,
            skills_source_root=pack_dir,
            private_terms_file=private_terms_file,
        )
        if validation_errors:
            joined = "\n- ".join(validation_errors)
            raise RuntimeError(f"Agent Plugins 1.0.0 bundle validation failed for {bundle}:\n- {joined}")
        return bundle


def _write_bundle_checksums(bundle: Path) -> tuple[Path, Path, Path]:
    content_hashes = _list_bundle_contents(bundle)
    digest = _sha256_file(bundle)
    checksum_path = bundle.with_suffix(bundle.suffix + ".sha256")
    checksum_path.write_text(f"{digest}  {bundle.name}\n", encoding="utf-8")

    contents_path = bundle.with_suffix(".contents.sha256")
    contents_lines = [f"{file_hash}  {relpath}\n" for relpath, file_hash in content_hashes]
    contents_path.write_text("".join(contents_lines), encoding="utf-8")

    contents_list_digest = _sha256_file(contents_path)
    contents_list_checksum_path = bundle.with_suffix(".contents-list.sha256")
    contents_list_checksum_path.write_text(f"{contents_list_digest}  {contents_path.name}\n", encoding="utf-8")
    return checksum_path, contents_path, contents_list_checksum_path


def build_bundle(
    repo_root: Path,
    output_dir: Path,
    apm_bin: Path | None = None,
    version: str | None = None,
    *,
    stamp_manifests: bool = False,
    materialize_into_repo: bool = False,
    private_terms_file: Path | None = None,
) -> tuple[Path, Path, Path, Path]:
    normalized_version = _normalize_release_version(version) if version is not None else None
    repo_root = repo_root.resolve()
    output_dir = output_dir.resolve()
    _apply_optional_stamp(
        repo_root,
        normalized_version,
        stamp_manifests,
        set_local_source=materialize_into_repo,
    )
    if materialize_into_repo and (repo_root / LOCKFILE_NAME).is_file():
        materialize_skills(repo_root, repo_root / "skills", allow_on_disk_overlap=True)
    _prepare_output_dir(output_dir)

    bundle = _run_apm_pack_and_validate(
        repo_root,
        output_dir,
        apm_bin,
        normalized_version,
        allow_on_disk_overlap=True if materialize_into_repo else None,
        private_terms_file=private_terms_file,
    )
    checksum_path, contents_path, contents_list_checksum_path = _write_bundle_checksums(bundle)
    _write_release_index(repo_root, output_dir, normalized_version)
    return bundle, checksum_path, contents_path, contents_list_checksum_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--apm-bin", type=Path, default=None)
    parser.add_argument("--version", default=None, help="Release tag or semver to stamp into the bundle")
    parser.add_argument(
        "--stamp-manifests",
        action="store_true",
        help="Stamp --version into repo plugin.json, apm.yml, and .claude-plugin/marketplace.json before packing",
    )
    parser.add_argument(
        "--materialize-skills",
        action="store_true",
        help="Materialize verified pinned skills into repo_root/skills and stamp local marketplace source",
    )
    parser.add_argument(
        "--private-terms-file",
        type=Path,
        default=None,
        help="Path outside the public repository containing private terms to scan unpacked archive members against",
    )
    parser.add_argument(
        "--scan-bundle",
        type=Path,
        default=None,
        help="Scan an existing bundle .zip archive (unpacked) for privacy leaks without rebuilding",
    )
    args = parser.parse_args(argv)

    if args.scan_bundle is not None:
        finding_count = len(
            scan_bundle_archive_privacy(
                args.scan_bundle,
                private_terms_file=args.private_terms_file,
                repo_root=args.repo_root,
            )
        )
        if finding_count:
            print(f"Unpacked bundle privacy scan failed ({finding_count} finding(s))", file=sys.stderr)
            return 1
        print(f"Unpacked bundle privacy scan passed: {args.scan_bundle}")
        return 0

    bundle, checksum_path, contents_path, contents_list_checksum_path = build_bundle(
        args.repo_root,
        args.output_dir,
        args.apm_bin,
        args.version,
        stamp_manifests=args.stamp_manifests,
        materialize_into_repo=args.materialize_skills,
        private_terms_file=args.private_terms_file,
    )
    print(f"Built Agent Plugins 1.0.0 bundle: {bundle}")
    print(f"Bundle checksum: {checksum_path.read_text(encoding='utf-8').strip()}")
    print(f"Content list ({len(contents_path.read_text(encoding='utf-8').splitlines())} files): {contents_path}")
    print(f"Content list checksum: {contents_list_checksum_path.read_text(encoding='utf-8').strip()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
