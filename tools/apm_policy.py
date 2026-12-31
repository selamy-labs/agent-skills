"""Validate apm.yml and optional apm.lock.yaml for public-catalog safety.

This repository packages only its own local skills as a self-contained public
catalog. External, non-public, SSH, or host-path dependencies are rejected so
restricted sources cannot be referenced or packed into a public bundle.
Diagnostics report only filenames, fields, list indices, and reasons — never
raw refused values or YAML parser excerpts.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from tools.privacy import findings_for_text
from tools.skill_pins import LOCKFILE_NAME, validate_lockfile_data

_RESTRICTED_SOURCE_RE = re.compile(
    r"(^git@|ssh://|file://|(^|/)internal[-_]|[-_]internal(/|$)|(^|/)\.\.(/|$))",
    re.IGNORECASE,
)


def _extract_entry_text(entry: Any) -> str:
    if isinstance(entry, str):
        return entry.strip()
    if isinstance(entry, dict):
        parts = [str(v).strip() for v in entry.values() if v is not None]
        return " ".join(parts)
    return str(entry).strip()


def _validate_includes(includes: Any) -> list[str]:
    if includes == "auto":
        return []
    if not isinstance(includes, list) or not includes:
        return ["apm.yml: 'includes' must be 'auto' or a non-empty list of local paths"]
    errors: list[str] = []
    for idx, item in enumerate(includes):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"apm.yml: invalid includes entry at 'includes[{idx}]'")
            continue
        p = Path(item)
        if p.is_absolute() or ".." in p.parts:
            errors.append(f"apm.yml: 'includes[{idx}]' path must stay inside repository root")
    return errors


def _validate_dep_list(items: Any, field_name: str, *, allow_empty_only: bool) -> list[str]:
    if items is None:
        return []
    if not isinstance(items, list):
        return [f"apm.yml: '{field_name}' must be a list"]
    errors: list[str] = []
    for idx, entry in enumerate(items):
        text = _extract_entry_text(entry)
        if allow_empty_only:
            errors.append(f"apm.yml: disallowed external or non-public source in '{field_name}[{idx}]'")
            continue
        if _RESTRICTED_SOURCE_RE.search(text):
            errors.append(f"apm.yml: restricted source pattern in '{field_name}[{idx}]'")
    return errors


def _check_privacy(raw: str, filename: str) -> list[str]:
    count = len(findings_for_text(raw, filename))
    if count:
        return [f"{filename}: blocked privacy/policy finding(s) detected ({count})"]
    return []


def _parse_yaml_mapping(raw: str, filename: str) -> tuple[dict[str, Any] | None, list[str]]:
    try:
        doc = yaml.safe_load(raw)
    except Exception as exc:
        return None, [f"{filename}: failed to parse YAML ({type(exc).__name__})"]
    if not isinstance(doc, dict):
        return None, [f"{filename}: root must be a YAML mapping"]
    return doc, []


def _validate_lockfile(lock_path: Path) -> list[str]:
    if not lock_path.is_file():
        return []
    raw = lock_path.read_text(encoding="utf-8")
    errors = _check_privacy(raw, "apm.lock.yaml")
    doc, parse_errors = _parse_yaml_mapping(raw, "apm.lock.yaml")
    errors.extend(parse_errors)
    if doc is None:
        return errors
    deps = doc.get("dependencies")
    if isinstance(deps, list) and deps:
        for idx, _entry in enumerate(deps):
            errors.append(f"apm.lock.yaml: disallowed locked external dependency at 'dependencies[{idx}]'")
    return errors


def _validate_dependency_sections(doc: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    deps = doc.get("dependencies")
    if isinstance(deps, dict):
        errors.extend(_validate_dep_list(deps.get("apm"), "dependencies.apm", allow_empty_only=True))
        errors.extend(_validate_dep_list(deps.get("mcp"), "dependencies.mcp", allow_empty_only=True))
    elif deps is not None:
        errors.append("apm.yml: 'dependencies' must be a mapping")

    dev_deps = doc.get("devDependencies")
    if isinstance(dev_deps, dict):
        errors.extend(_validate_dep_list(dev_deps.get("apm"), "devDependencies.apm", allow_empty_only=True))
    elif dev_deps is not None:
        errors.append("apm.yml: 'devDependencies' must be a mapping")
    return errors


def _validate_skills_lock(repo_root: Path) -> list[str]:
    lock_path = repo_root / LOCKFILE_NAME
    if not lock_path.is_file():
        return []
    raw = lock_path.read_text(encoding="utf-8")
    errors = _check_privacy(raw, LOCKFILE_NAME)
    try:
        doc = json.loads(raw)
    except Exception as exc:
        errors.append(f"{LOCKFILE_NAME}: failed to parse JSON ({type(exc).__name__})")
        return errors
    errors.extend(validate_lockfile_data(doc, privacy_check=_check_privacy))
    return errors


def validate_apm_manifest(repo_root: Path) -> list[str]:
    """Validate apm.yml (and optional apm.lock.yaml / skills.lock.json) under repo_root."""
    manifest_path = repo_root / "apm.yml"
    if not manifest_path.is_file():
        return ["apm.yml: missing APM manifest"]

    raw = manifest_path.read_text(encoding="utf-8")
    errors: list[str] = _check_privacy(raw, "apm.yml")

    doc, parse_errors = _parse_yaml_mapping(raw, "apm.yml")
    errors.extend(parse_errors)
    if doc is None:
        return errors

    for key in ("name", "version"):
        val = doc.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"apm.yml: missing required string field {key!r}")

    errors.extend(_validate_includes(doc.get("includes")))
    errors.extend(_validate_dependency_sections(doc))
    errors.extend(_validate_lockfile(repo_root / "apm.lock.yaml"))
    errors.extend(_validate_skills_lock(repo_root))
    return errors
