"""Skill naming validation logic."""

from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

SKILL_RE = re.compile(r"^---\n(?P<frontmatter>.*?)\n---\n(?P<body>.*)$", re.DOTALL)
NAME_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
FRONTMATTER_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
ALLOWED_FRONTMATTER_KEYS = {"name", "description", "metadata"}
RESERVED_PREFIXES = ("selamy-", "claude-", "ai-")
RESERVED_TERMS = {
    "agent",
    "agents",
    "llm",
    "workflow",
    "skill",
}
STRAY_SCAN_SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
        "dist",
    }
)


def _clean_frontmatter_value(value: str) -> str:
    return value.strip().strip('"').strip("'")


def _split_frontmatter_entry(line: str, path: Path, label: str) -> tuple[str, str]:
    if ":" not in line:
        raise ValueError(f"{path}: malformed {label} line: {line!r}")
    key, value = line.split(":", 1)
    key = key.strip()
    if not FRONTMATTER_KEY_RE.fullmatch(key):
        raise ValueError(f"{path}: invalid {label} key: {key!r}")
    return key, _clean_frontmatter_value(value)


def _add_metadata_entry(data: dict[str, object], line: str, path: Path) -> None:
    key, value = _split_frontmatter_entry(line.strip(), path, "metadata")
    if not value:
        raise ValueError(f"{path}: empty metadata value for {key!r}")
    metadata = data.setdefault("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError(f"{path}: metadata must be a mapping")
    if key in metadata:
        raise ValueError(f"{path}: duplicate metadata key: {key!r}")
    metadata[key] = value


def _add_frontmatter_entry(data: dict[str, object], line: str, path: Path) -> str | None:
    key, value = _split_frontmatter_entry(line, path, "frontmatter")
    if key not in ALLOWED_FRONTMATTER_KEYS:
        raise ValueError(f"{path}: unsupported frontmatter key: {key!r}")
    if key in data:
        raise ValueError(f"{path}: duplicate frontmatter key: {key!r}")
    if key == "metadata":
        if value:
            raise ValueError(f"{path}: metadata must be a mapping")
        data[key] = {}
        return key
    if not value:
        raise ValueError(f"{path}: empty frontmatter value for {key!r}")
    data[key] = value
    return None


def _process_frontmatter_line(
    line: str,
    active_block: str | None,
    data: dict[str, object],
    path: Path,
) -> str | None:
    if line.startswith("  "):
        if active_block != "metadata":
            raise ValueError(f"{path}: malformed frontmatter indentation: {line!r}")
        _add_metadata_entry(data, line, path)
        return active_block
    if line != line.strip():
        raise ValueError(f"{path}: malformed frontmatter indentation: {line!r}")
    return _add_frontmatter_entry(data, line, path)


def _validate_strict_yaml(frontmatter: str, path: Path) -> dict[str, object]:
    try:
        parsed = yaml.safe_load(frontmatter)
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: frontmatter is not valid strict YAML: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{path}: frontmatter must parse as a YAML mapping")
    return parsed


def parse_frontmatter(text: str, path: Path) -> dict[str, object]:
    match = SKILL_RE.match(text)
    if not match:
        raise ValueError(f"{path}: missing YAML frontmatter")
    if not match.group("body").strip():
        raise ValueError(f"{path}: missing skill body after frontmatter")

    frontmatter = match.group("frontmatter")
    data: dict[str, object] = {}
    active_block: str | None = None
    for line in frontmatter.splitlines():
        if line.strip():
            active_block = _process_frontmatter_line(line, active_block, data, path)
    parsed = _validate_strict_yaml(frontmatter, path)
    for key in ("name", "description"):
        if isinstance(parsed.get(key), str):
            data[key] = parsed[key]
    return data


def _validate_name(name: str, skill_path: Path, known_names: set[str]) -> list[str]:
    errors: list[str] = []
    if not name:
        return errors
    if name in known_names:
        errors.append(f"{skill_path}: duplicate skill name {name}")
    if name != skill_path.parent.name:
        errors.append(f"{skill_path}: name must match directory ({skill_path.parent.name})")
    if not NAME_RE.fullmatch(name):
        errors.append(f"{skill_path}: name must be lowercase descriptive kebab-case")
    if name.startswith(RESERVED_PREFIXES):
        errors.append(f"{skill_path}: name must not use a vendor/tool/noise prefix")
    if name in RESERVED_TERMS:
        errors.append(f"{skill_path}: name is too generic to be stable")
    return errors


def validate_skill(text: str, skill_path: Path, known_names: set[str]) -> list[str]:
    """Validate a single skill file. Returns list of error strings."""
    errors: list[str] = []
    try:
        data = parse_frontmatter(text, skill_path)
        name = str(data.get("name", ""))
        description = str(data.get("description", ""))
        if not name:
            errors.append(f"{skill_path}: missing name")
        if not description:
            errors.append(f"{skill_path}: missing description")
        errors.extend(_validate_name(name, skill_path, known_names))
        if len(description.split()) > 45:
            errors.append(f"{skill_path}: description should stay concise (<=45 words)")
        if "<" in description and ">" in description:
            errors.append(f"{skill_path}: description must not contain XML/HTML tags")
    except Exception as exc:
        errors.append(str(exc))
    return errors


def is_canonical_skill_relpath(rel_posix: str) -> bool:
    """Return True iff rel_posix is a canonical skills/<name>/SKILL.md path."""
    parts = rel_posix.split("/")
    return len(parts) == 3 and parts[0] == "skills" and bool(parts[1]) and parts[2] == "SKILL.md"


def _stray_in_dir(dirpath: Path, filenames: list[str], root: Path) -> list[str]:
    stray: list[str] = []
    for filename in sorted(filenames):
        if filename.lower() != "skill.md":
            continue
        rel_posix = (dirpath / filename).relative_to(root).as_posix()
        if not is_canonical_skill_relpath(rel_posix):
            stray.append(rel_posix)
    return stray


def find_stray_skill_files(root: Path) -> list[str]:
    """Return sorted relative POSIX paths of SKILL.md files (any case) outside skills/<name>/SKILL.md."""
    stray: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in STRAY_SCAN_SKIP_DIRS)
        stray.extend(_stray_in_dir(Path(dirpath), filenames, root))
    return stray


def validate_all_skills(root: Path) -> tuple[list[str], int]:
    """Validate all skills under root/skills/ and reject stray SKILL.md files. Returns (errors, count)."""
    errors: list[str] = [
        f"{rel}: stray skill file outside skills/<name>/SKILL.md (rename fixtures so tools cannot discover them)"
        for rel in find_stray_skill_files(root)
    ]
    skills = sorted((root / "skills").glob("*/SKILL.md"))
    if not skills:
        errors.append("no skills found under skills/*/SKILL.md")
        return errors, 0

    names: set[str] = set()
    for skill in skills:
        text = skill.read_text()
        skill_errors = validate_skill(text, skill, names)
        try:
            name_data = parse_frontmatter(text, skill)
        except Exception:
            name_data = {}
        name = str(name_data.get("name", ""))
        if name:
            names.add(name)
        errors.extend(skill_errors)

    return errors, len(skills)
